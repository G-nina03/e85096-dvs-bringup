"""Sample the OV5647 preview over COM5 and return OpenFace overlay coordinates."""

import argparse
import base64
from collections import deque
from contextlib import redirect_stdout
import hashlib
import io
import json
import math
import re
from statistics import median
import struct
import tempfile
import time
import zlib
from pathlib import Path

import cv2
import numpy as np
import serial
import torch
from reproduce_image import load_models


HELPER = "sh /tmp/ondevice-ssh/face-com5.sh"
FRAME = re.compile(rb"FACE_FRAME ([0-9]+) ([A-Za-z0-9+/=]+)")
PIPE_HEADER = struct.Struct("!BI")
FRAME_SEQUENCE = struct.Struct("!II")
PIPE_READY = b"E850_FACE_PIPE_2\n"
FUSION_READY = b"E850_FUSION_PIPE_1\n"
STOP_FILE = Path(__file__).resolve().parents[1] / "logs" / "stop-openface-live"
PAIR_REQUEST = STOP_FILE.with_name("request-fusion-snapshot")
PAIR_FILE = STOP_FILE.parents[1] / "board-ssh" / "live-fusion-pair.npz"
PAIR_CHUNK = 16384
VIDEO_REQUEST = STOP_FILE.with_name('request-hdmi-video')
VIDEO_STATUS = STOP_FILE.with_name('hdmi-video-status.json')


def exchange(port, command):
    marker = b"FACE_COMMAND_DONE"
    port.write(command.encode("ascii") + rb"; printf '\nFACE_COMMAND_DONE\n'" + b"\r")
    deadline = time.monotonic() + 15
    events = []
    buffer = bytearray()
    while time.monotonic() < deadline:
        buffer.extend(port.read(port.in_waiting or 1))
        while (newline := buffer.find(b"\n")) >= 0:
            line = bytes(buffer[:newline]).strip()
            del buffer[:newline + 1]
            if line == marker:
                return events
            if line.startswith((b"FACE_FRAME ", b"FACE_OVERLAY_OK")):
                events.append(line)
        if len(buffer) > 16000:
            raise RuntimeError("COM5 returned an oversized response")
    raise TimeoutError("COM5 did not return the OpenFace response")


def read_exact(port, size, budget=8):
    deadline = time.monotonic() + budget
    data = bytearray()
    while len(data) < size and time.monotonic() < deadline:
        data.extend(port.read(size - len(data)))
    if len(data) != size:
        raise TimeoutError("Incomplete response from the OpenFace stream")
    return data


def open_pipe(port, fusion=False):
    command, ready = ("fusion-pipe", FUSION_READY) if fusion else ("pipe", PIPE_READY)
    port.write(f"{HELPER} {command}\r".encode("ascii"))
    deadline = time.monotonic() + 10
    data = bytearray()
    while time.monotonic() < deadline:
        byte = port.read(1)
        data.extend(byte)
        if data.endswith(ready):
            return
        if len(data) > 2048:
            del data[:-128]
    raise RuntimeError("The Debian board did not open the OpenFace stream")


def pipe_request(port, action, overlay=b""):
    started = time.monotonic()
    port.write(PIPE_HEADER.pack(action, len(overlay)) + overlay)
    kind, length = PIPE_HEADER.unpack(read_exact(port, PIPE_HEADER.size))
    after_header = time.monotonic()
    if kind != 1 or length > 96008 or 0 < length < FRAME_SEQUENCE.size:
        raise ValueError("Invalid frame header from the Debian board")
    data = read_exact(port, length)
    if not data:
        return None
    sequence, encode_us = FRAME_SEQUENCE.unpack_from(data)
    return sequence, bytes(data[FRAME_SEQUENCE.size:]), (
        after_header - started, time.monotonic() - after_header, encode_us / 1_000_000
    )


def display_status(port):
    port.write(PIPE_HEADER.pack(4, 0))
    kind, length = PIPE_HEADER.unpack(read_exact(port, PIPE_HEADER.size))
    if kind != 2 or length > 512:
        raise ValueError("Invalid HDMI status packet")
    return read_exact(port, length).decode("ascii", errors="replace")


def fusion_request(port, action, limit, data=b""):
    port.write(PIPE_HEADER.pack(action, len(data)) + data)
    kind, length = PIPE_HEADER.unpack(read_exact(port, PIPE_HEADER.size))
    if kind != action or length > limit:
        raise ValueError(f"Unexpected fusion response: expected {action}, received {kind}, length {length}")
    return read_exact(port, length)


def fetch_pair(port, output):
    metadata = fusion_request(port, 6, 36)
    size, digest = struct.unpack("!I32s", metadata)
    if not 0 < size <= 4 * 1024 * 1024:
        print("Snapshot unavailable. Previous local pair retained.", flush=True)
        return
    pair = bytearray()
    deadline = time.monotonic() + 25
    while len(pair) < size:
        if time.monotonic() > deadline or STOP_FILE.exists():
            print("Cancelled snapshot. Previous local pair retained.", flush=True)
            return
        for _ in range(3):
            response = fusion_request(port, 7, PAIR_CHUNK + 4, struct.pack("!I", len(pair)))
            block = response[4:]
            if (len(block) == min(PAIR_CHUNK, size - len(pair))
                    and zlib.crc32(block) == struct.unpack_from("!I", response)[0]):
                pair.extend(block)
                break
        else:
            print("Snapshot chunk checksum failed. Previous local pair retained.", flush=True)
            return
    if hashlib.sha256(pair).digest() != digest:
        print("Snapshot SHA256 mismatch. Previous local pair retained.", flush=True)
        return
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".npz.part", delete=False) as file:
            temp = Path(file.name)
            file.write(pair)
        temp.replace(output)
    except OSError as error:
        print(f"Failed to save paired snapshot: {error}", flush=True)
        return
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    print(f"Fusion snapshot: {output.name}, {size} bytes, SHA256 {digest.hex()}", flush=True)


class SeatSelector:
    """Use image geometry only. Keep one recent box for at most 0.8 seconds."""
    def __init__(self, root):
        self.previous = None
        self.seat = None
        try:
            config = json.loads((root / "board-ssh/fusion-calibration.json").read_text(encoding="utf-8-sig"))
            roi = json.loads((root / "sensor-roi/current-roi.json").read_text(encoding="utf-8-sig"))
            x, y = map(float, config["face_eye_center_rgb"])
            distance = float(config["face_eye_distance_rgb"])
            if (config["rgb_size"] == [640, 480] and config["rgb_horizontal_flip"] is True
                    and config["rgb_profile"] and config["rgb_profile"] == roi["profile"]
                    and 0 <= x < 640 and 0 <= y < 480 and 4 <= distance < 320):
                self.seat = (x, y, distance)
        except (OSError, ValueError, TypeError, KeyError):
            pass

    def select(self, detections, width, height, now):
        candidates = []
        for row in detections:
            x1, y1, x2, y2, confidence = map(float, row[:5])
            if not all(map(math.isfinite, (x1, y1, x2, y2, confidence))) or confidence < .5:
                continue
            w, h = min(width, x2) - max(0, x1), min(height, y2) - max(0, y1)
            if min(w, h) < 1:
                continue
            # Approximate the eye line and interocular distance from the box.
            x, y, scale = (x1 + x2) / 2, y1 + .4 * (y2 - y1), .44 * w
            if self.seat and (width, height) == (640, 480):
                sx, sy, distance = self.seat
                score = -math.hypot(x - sx, y - sy) / distance - 2 * abs(math.log(scale / distance))
            else:
                score = math.log(w * h) - math.hypot(x / width - .5, y / height - .5)
            if self.previous and 0 <= now - self.previous[0] <= .8:
                _, px, py, ps = self.previous
                score += 1.5 * math.exp(-math.hypot(x - px, y - py) / ps - abs(math.log(scale / ps)))
            candidates.append((score + .2 * confidence, row, (now, x, y, scale)))
        if not candidates:
            return None
        _, row, self.previous = max(candidates, key=lambda item: item[0])
        return row


def infer(frame, sequence, detector, aligner, predictor, *, timings, selector=None):
    started = time.monotonic()
    # Keep detection cost bounded. STAR receives a crop from the detailed image.
    h,w=frame.shape[:2]
    detection_frame = cv2.resize(frame,(320,240),interpolation=cv2.INTER_AREA) if (w,h)!=(320,240) else frame
    detections, _ = detector.detect_faces(detection_frame)
    if len(detections) and (w,h)!=(320,240):
        detections[:,:4] *= np.array([w/320,h/240,w/320,h/240])
    detected_at = time.monotonic()
    if selector is None:
        best = detections[0] if len(detections) and detections[0, 4] >= .5 else None
    else:
        best = selector.select(detections, w, h, detected_at)
    if best is None:
        return {"sequence": sequence, "landmarks": []}
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = best[:4].astype(int)
    x1, x2 = max(0, x1), min(w, x2)
    y1, y2 = max(0, y1), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return {"sequence": sequence, "landmarks": []}
    with redirect_stdout(io.StringIO()):
        (points,) = aligner.detect_landmarks(frame, best[None, :])
    landmarks_at = time.monotonic()
    _, gaze, aus = predictor.predict(frame[y1:y2, x1:x2])
    timings.append((detected_at - started, landmarks_at - detected_at, time.monotonic() - landmarks_at))
    points = np.asarray(points).reshape(-1, 2)
    angles = gaze.detach().cpu().numpy().reshape(-1)
    activations = aus.detach().cpu().numpy().reshape(-1)
    if points.shape != (98, 2) or angles.size != 2 or activations.size != 8:
        return {"sequence": sequence, "landmarks": []}
    if not all(np.isfinite(values).all() for values in (points, angles, activations)):
        return {"sequence": sequence, "landmarks": []}
    return {
        "sequence": sequence,
        "bbox": [int(x1), int(y1), int(x2), int(y2)],
        "landmarks": np.rint(points).astype(int).tolist(),
        "gaze": [round(float(value), 4) for value in angles],
        "aus": [round(float(value), 4) for value in activations],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--transport", choices=("pipe", "shell"), default="pipe")
    parser.add_argument("--threads", type=int, default=2, choices=(1, 2, 4))
    parser.add_argument("--star-backend", choices=("onnx", "torch"), default="onnx")
    parser.add_argument("--display-status", action="store_true")
    parser.add_argument("--fusion-pipe", action="store_true",
                        help="Use the optional live DVS diagnostics and paired snapshot pipe")
    settings = parser.parse_args()
    if settings.fusion_pipe and settings.transport != "pipe":
        parser.error("--fusion-pipe requires --transport pipe")
    if not 0 <= settings.seconds <= 600:
        parser.error("--seconds must be from 0 to 600 (0 runs until stopped)")
    output = Path(__file__).resolve().parent / "results" / "live-com5"
    models = load_models(output, memory_input=True, threads=settings.threads, star_backend=settings.star_backend)
    print(f"OpenFace live: STAR {settings.star_backend} on PC CPU, threads={settings.threads}", flush=True)
    selector = SeatSelector(STOP_FILE.parents[1])
    print(f"Face box selection: calibrated seat={selector.seat is not None}", flush=True)
    sampled = faces = 0
    durations = deque(maxlen=900)
    transfers = deque(maxlen=900)
    model_timings = deque(maxlen=150)
    face_intervals = deque(maxlen=900)
    previous_face_at = None
    sequence = None
    with serial.Serial("COM5", 115200, timeout=1.0, write_timeout=2.0) as port:
        if settings.fusion_pipe:
            try:
                port.set_buffer_size(rx_size=1048576)
            except (AttributeError, OSError):
                print("COM5 uses its default receive buffer.", flush=True)
        port.write(b"\r")
        time.sleep(0.4)
        if b"/ #" not in port.read_all():
            raise RuntimeError("Expected the existing BusyBox board's / # prompt")
        use_pipe = settings.transport == "pipe"
        pending = b""
        if use_pipe:
            open_pipe(port, settings.fusion_pipe)
        session_start = time.monotonic()
        deadline = session_start + settings.seconds if settings.seconds else float("inf")
        next_status = session_start + 5
        next_fusion = session_start
        video_active = False
        try:
            with torch.inference_mode():
                while time.monotonic() < deadline and not STOP_FILE.exists():
                    if settings.fusion_pipe:
                        if VIDEO_REQUEST.is_file():
                            options = VIDEO_REQUEST.read_bytes()
                            VIDEO_REQUEST.unlink()
                            response = fusion_request(port,8,512,options)
                            print('HDMI video requested: '+response.decode('ascii'),flush=True)
                            video_active = True
                        if video_active:
                            response = fusion_request(port,9,4096)
                            video = json.loads(response)
                            VIDEO_STATUS.write_bytes(response)
                            if video.get('state') in ('complete','error'):
                                print('HDMI video result: '+response.decode('ascii'),flush=True)
                                video_active = False
                        if PAIR_REQUEST.is_file():
                            PAIR_REQUEST.unlink(missing_ok=True)
                            if pending:
                                pipe_request(port, 2, pending)
                                pending = b""
                            fetch_pair(port, PAIR_FILE)
                            continue
                        if settings.display_status and time.monotonic() >= next_fusion:
                            next_fusion = max(next_fusion + .5, time.monotonic() + .25)
                            diagnostic = fusion_request(port, 5, 4096).decode("ascii", errors="replace")
                            print(f"Fusion: {diagnostic}", flush=True)
                    request = time.monotonic()
                    if use_pipe:
                        packet = pipe_request(port, 1, pending)
                        pending = b""
                    else:
                        events = exchange(port, f"{HELPER} snapshot")
                        match = FRAME.fullmatch(events[-1]) if events else None
                        packet = (int(match[1]), base64.b64decode(match[2], validate=True), None) if match else None
                    if packet is None or packet[0] == sequence:
                        time.sleep(0.002)
                        continue
                    sequence, pixels, transfer = packet
                    if transfer is not None:
                        transfers.append(transfer)
                    frame = cv2.imdecode(np.frombuffer(pixels, "u1"), cv2.IMREAD_COLOR)
                    if frame is None or frame.shape != (480, 640, 3):
                        continue
                    started = time.monotonic()
                    result = infer(frame, sequence, *models, timings=model_timings, selector=selector)
                    inferred = time.monotonic()
                    payload = json.dumps(result, separators=(",", ":"), allow_nan=False)
                    pending = zlib.compress(payload.encode("ascii"))
                    if not use_pipe:
                        encoded = base64.b64encode(pending).decode("ascii")
                        if len(encoded) > 740:
                            raise ValueError("Compressed OpenFace overlay exceeds the COM5 command buffer")
                        if b"FACE_OVERLAY_OK" not in exchange(port, f"{HELPER} overlay '{encoded}'"):
                            raise RuntimeError("The Debian board did not acknowledge the overlay")
                        pending = b""
                    sent = time.monotonic()
                    durations.append((started - request, inferred - started, sent - inferred, sent - request))
                    sampled += 1
                    detected = bool(result["landmarks"])
                    faces += detected
                    if detected and previous_face_at is not None:
                        face_intervals.append(sent - previous_face_at)
                    previous_face_at = sent if detected else None
                    if settings.seconds or sampled % 10 == 0 or sampled == 1:
                        recent = median(row[3] for row in durations)
                        print(f"Frame {sequence}: face={int(detected)}, interval {sent - request:.2f}s, "
                              f"median {recent:.2f}s, samples={sampled}", flush=True)
                    if use_pipe and settings.display_status and sent >= next_status:
                        next_status = sent + 5
                        status = display_status(port)
                        if status:
                            print(f"Debian: {status}", flush=True)
                        if model_timings:
                            stages = [1000 * median(values) for values in zip(*model_timings)]
                            print("CPU stages: RetinaFace %.1f ms, STAR %.1f ms, multitask %.1f ms"
                                  % tuple(stages), flush=True)
        except KeyboardInterrupt:
            pass
        finally:
            if use_pipe:
                try:
                    if pending:
                        pipe_request(port, 2, pending)
                    port.write(PIPE_HEADER.pack(3, 0))
                    time.sleep(0.3)
                except (OSError, TimeoutError, ValueError):
                    pass
    elapsed = time.monotonic() - session_start
    print(f"OpenFace live: sampled={sampled}, overlays_with_face={faces}, seconds={elapsed:.2f}", flush=True)
    if sampled == 0:
        raise SystemExit("No live frames reached OpenFace")
    medians = [median(values) for values in zip(*durations)]
    print("Median times: frame %.3fs, inference %.3fs, overlay %.3fs, total %.3fs" % tuple(medians),
          flush=True)
    if transfers:
        stats = [median(values) for values in zip(*transfers)]
        print("Stream frame: response header %.3fs, payload %.3fs, synchronous encode %.3fs" % tuple(stats),
              flush=True)
    if model_timings:
        stages = [1000 * median(values) for values in zip(*model_timings)]
        print("CPU stages median: RetinaFace %.1f ms, STAR %.1f ms, multitask %.1f ms"
              % tuple(stages), flush=True)
    if face_intervals:
        print(f"PC consecutive face updates: median={median(face_intervals):.3f}s "
              f"p95={np.percentile(face_intervals, 95):.3f}s count={len(face_intervals)}", flush=True)


if __name__ == "__main__":
    main()
