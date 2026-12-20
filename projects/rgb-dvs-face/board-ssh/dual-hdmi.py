"""Render OV5647 and the decoded DVS preview on the Debian board's framebuffer."""

import atexit
from collections import deque
import ctypes
import fcntl
import json
import mmap
import os
import queue
import runpy
import select
import signal
import struct
import subprocess
import sys
import threading
import time
import types
import zlib
from pathlib import Path
# BEGIN PROJECT JPEG
"""Small bounded TurboJPEG wrapper, embedded in both project stream programs."""
import ctypes


class ProjectJPEG:
    def __init__(self,path):
        c=ctypes
        self.lib=c.CDLL(str(path))
        lib=self.lib
        lib.tjInitCompress.restype=lib.tjInitDecompress.restype=c.c_void_p
        lib.tjCompress2.argtypes=[c.c_void_p,c.c_char_p,c.c_int,c.c_int,c.c_int,c.c_int,
                                 c.POINTER(c.c_void_p),c.POINTER(c.c_ulong),c.c_int,c.c_int,c.c_int]
        lib.tjDecompressHeader3.argtypes=[c.c_void_p,c.c_char_p,c.c_ulong]+[c.POINTER(c.c_int)]*4
        lib.tjDecompress2.argtypes=[c.c_void_p,c.c_char_p,c.c_ulong,c.c_void_p,c.c_int,c.c_int,c.c_int,c.c_int,c.c_int]
        lib.tjFree.argtypes=[c.c_void_p]
        lib.tjDestroy.argtypes=[c.c_void_p]
        lib.tjGetErrorStr2.argtypes=[c.c_void_p]
        lib.tjGetErrorStr2.restype=c.c_char_p
        self.encoder=lib.tjInitCompress()
        self.decoder=lib.tjInitDecompress()
        if not self.encoder or not self.decoder:
            raise RuntimeError('JPEG context allocation failed')

    def fail(self,handle):
        raise ValueError('JPEG: '+self.lib.tjGetErrorStr2(handle).decode(errors='replace'))

    def encode(self,pixels,width,height,quality=85):
        if (len(pixels)!=width*height*3 or not (0<width<=960 and 0<height<=720)
                or not isinstance(quality,int) or not 1<=quality<=100):
            raise ValueError('Invalid JPEG input geometry')
        pointer=ctypes.c_void_p()
        size=ctypes.c_ulong()
        try:
            # TJPF_BGR=1, TJSAMP_420=2, TJFLAG_FASTDCT=2048.
            result=self.lib.tjCompress2(self.encoder,pixels,width,width*3,height,1,
                                       ctypes.byref(pointer),ctypes.byref(size),2,quality,2048)
            if result:
                self.fail(self.encoder)
            if not 0<size.value<=width*height*3+1024:
                raise ValueError('Oversized JPEG output')
            return ctypes.string_at(pointer,size.value)
        finally:
            if pointer.value:
                self.lib.tjFree(pointer)

    def decode(self,jpeg,width,height):
        if not (0<width<=960 and 0<height<=720) or len(jpeg)>width*height*3+1024:
            raise ValueError('Invalid JPEG packet size')
        actual_w,actual_h,subsampling,colorspace=(ctypes.c_int() for _ in range(4))
        if self.lib.tjDecompressHeader3(self.decoder,jpeg,len(jpeg),ctypes.byref(actual_w),
                                       ctypes.byref(actual_h),ctypes.byref(subsampling),ctypes.byref(colorspace)):
            self.fail(self.decoder)
        if (actual_w.value,actual_h.value)!=(width,height):
            raise ValueError('JPEG dimensions do not match negotiated video')
        output=ctypes.create_string_buffer(width*height*3)
        if self.lib.tjDecompress2(self.decoder,jpeg,len(jpeg),output,width,width*3,height,1,2048|256):
            self.fail(self.decoder)
        return output.raw

    def close(self):
        self.lib.tjDestroy(self.encoder)
        self.lib.tjDestroy(self.decoder)

# END PROJECT JPEG

OV_WIDTH, OV_HEIGHT = 640, 480
OV_PROFILE = '1080p30-roi320-120-1280-960-rgb640x480'
OV_BYTES = OV_WIDTH * OV_HEIGHT * 3
HEADER = struct.Struct("!II")
FACE_PACKET = struct.Struct("!BI")
FACE_FRAME = struct.Struct("!II")
CAPTURE = "/usr/local/bin/ov5647-cap.py"
DISPLAY_FPS = 60  # Match the configured 1080p60 output, rather than busy-looping.
TRACK_HISTORY_SECONDS = 1.6


def max_soc_temp_milli():
    readings = [int(path.read_text().strip()) for path in
                Path('/sys/class/thermal').glob('thermal_zone*/temp')]
    if not readings or min(readings) <= 0:
        raise RuntimeError('DVS thermal sensors unavailable')
    return max(readings)


def publish_display_frame(directory, frame):
    """Publish exactly the RGB frame kept in the compositor's tracking history."""
    temporary = directory / "frames" / "ov-display.next"
    temporary.write_bytes(frame)
    # The compositor runs as root; the encoder is the project's ina user.
    os.chown(temporary, -1, (directory / "frames").stat().st_gid)
    os.chmod(temporary, 0o640)
    temporary.replace(directory / "frames" / "ov-display.bgr")


def relay(directory):
    incoming = sys.stdin.buffer
    frames = directory / "frames"
    codec = None
    last_profile = None
    lock = (frames/'ov-relay.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX)
    try:
        while header := incoming.read(HEADER.size):
            if (directory / "stopped").exists():
                return
            sequence, size = HEADER.unpack(header)
            if not 0 < size <= 960*720*3+4096:
                raise ValueError("invalid OV5647 packet size")
            compressed = incoming.read(size)
            if len(compressed) != size:
                raise EOFError("incomplete OV5647 packet")
            if compressed.startswith(b'OVR3'):
                width,height,x,y,rw,rh=struct.unpack('!HH4H',compressed[4:16])
                if (width,height)!=(rw//2,rh//2) or rw<320 or rh<240 or rw%32 or rh%2 or x%2 or y%2 or x+rw>1920 or y+rh>1080:
                    raise ValueError('Invalid sensor ROI metadata')
                if codec is None:
                    codec=ProjectJPEG('/home/ina/.e850-star/libturbojpeg.so.0')
                pixels=codec.decode(compressed[16:],width,height)
                pixels,box=fit_preview(pixels,width,height)
                profile='sensor-roi-v1:'+','.join(map(str,(x,y,rw,rh)))
                if profile != last_profile:
                    metadata=dict(profile=profile,sensor_roi=[x,y,rw,rh],source_size=[width,height],
                                  rgb_size=[OV_WIDTH,OV_HEIGHT],content_box=box)
                    temp=frames/'ov-profile.next'
                    temp.write_text(json.dumps(metadata))
                    temp.replace(frames/'ov-profile.json')
                    (frames/'face.json').unlink(missing_ok=True)
                    last_profile=profile
            elif compressed.startswith(b'OVJ2'):
                width,height=struct.unpack('!HH',compressed[4:8])
                if (width,height)!=(OV_WIDTH,OV_HEIGHT):
                    raise ValueError('OV JPEG dimensions differ from display profile')
                if codec is None:
                    codec=ProjectJPEG('/home/ina/.e850-star/libturbojpeg.so.0')
                pixels=codec.decode(compressed[8:],width,height)
            else:
                decoder = zlib.decompressobj()
                pixels = decoder.decompress(compressed, OV_BYTES + 1)
                if len(pixels) != OV_BYTES or not decoder.eof:
                    raise ValueError("invalid OV5647 frame")
            temp = frames / "ov.next"
            temp.write_bytes(struct.pack("!I", sequence) + pixels)
            temp.replace(frames / "ov.bgr")
            if (frames/'onboard').exists() and compressed.startswith(b'OVR3'):
                temp=frames/'onboard-jpeg.next'
                temp.write_bytes(struct.pack('!I',sequence)+compressed[16:])
                temp.replace(frames/f'onboard-jpeg-{sequence%128}.bin')
    finally:
        if codec is not None:
            codec.close()
        (frames / "ov.next").unlink(missing_ok=True)
        (frames / "ov.bgr").unlink(missing_ok=True)
        lock.close()


def fit_preview(pixels,width,height):
    """Bound processing size, retain aspect ratio, enlarge only after transport."""
    import numpy as np
    image=np.frombuffer(pixels,np.uint8).reshape(height,width,3)
    factor=min(OV_WIDTH/width,OV_HEIGHT/height)
    w,h=round(width*factor),round(height*factor)
    x,y=(OV_WIDTH-w)//2,(OV_HEIGHT-h)//2
    if (w,h)==(width,height) and (w,h)==(OV_WIDTH,OV_HEIGHT):
        return pixels,[0,0,w,h]
    rows=np.arange(h)*height//h
    cols=np.arange(w)*width//w
    out=np.zeros((OV_HEIGHT,OV_WIDTH,3),np.uint8)
    out[y:y+h,x:x+w]=image[rows[:,None],cols]
    return out.tobytes(),[x,y,w,h]


def read_preview(directory):
    source = directory / "frames" / "ov-display.bgr"
    if not source.exists():
        source = directory / "frames" / "ov.bgr"
    try:
        with source.open("rb") as file:
            if time.time() - os.fstat(file.fileno()).st_mtime > 2:
                return None
            frame = file.read(OV_BYTES + 5)
    except FileNotFoundError:
        return None
    if len(frame) != OV_BYTES + 4:
        return
    sequence, = struct.unpack_from("!I", frame)
    return sequence, frame[4:]


def preview_jpeg(directory, codec=None, frame=None):
    if frame is None:
        frame = read_preview(directory)
    if frame is None:
        return None
    sequence, pixels = frame
    own_codec = codec is None
    if own_codec:
        codec = ProjectJPEG('/home/ina/.e850-star/libturbojpeg.so.0')
    try:
        for quality in (75, 55, 35, 20):
            jpeg = codec.encode(pixels, OV_WIDTH, OV_HEIGHT, quality)
            if 0 < len(jpeg) <= 96000:
                return sequence, jpeg
        return None
    finally:
        if own_codec:
            codec.close()


class PreviewEncoder:
    """Encode the newest OV frame on demand without an ffmpeg child process."""

    def __init__(self, directory):
        self.directory = directory
        self.codec = ProjectJPEG('/home/ina/.e850-star/libturbojpeg.so.0')
        self.sequence = None
        self.latest = None

    def get(self):
        frame = read_preview(self.directory)
        if frame is None:
            self.latest = None
            return None
        if frame[0] != self.sequence:
            self.sequence = frame[0]
            self.latest = preview_jpeg(self.directory, self.codec, frame)
        return self.latest

    def close(self):
        self.codec.close()


def snapshot(directory):
    import base64

    result = preview_jpeg(directory)
    if result is not None:
        sequence, jpeg = result
        print(f"FACE_FRAME {sequence} {base64.b64encode(jpeg).decode('ascii')}")


def write_overlay(directory):
    save_overlay(directory, sys.stdin.buffer.read(8193))
    print("FACE_OVERLAY_OK")


def save_overlay(directory, data):
    if len(data) > 8192:
        raise ValueError("OpenFace overlay exceeds its maximum size")
    decoder = zlib.decompressobj()
    data = decoder.decompress(data, 8193)
    if len(data) > 8192 or not decoder.eof:
        raise ValueError("Invalid compressed OpenFace overlay")
    message = json.loads(data)
    if not isinstance(message.get("sequence"), int):
        raise ValueError("OpenFace overlay does not include a frame number")
    temp = directory / "frames" / "face.next"
    temp.write_bytes(data)
    temp.replace(directory / "frames" / "face.json")


def face_pipe(directory):
    incoming = sys.stdin.buffer
    outgoing = sys.stdout.buffer
    encoder = PreviewEncoder(directory)
    outgoing.write(b"E850_FACE_PIPE_2\n")
    outgoing.flush()
    try:
        serve_face_pipe(directory, incoming, outgoing, encoder)
    finally:
        encoder.close()


def serve_face_pipe(directory, incoming, outgoing, encoder):
    while not (directory / "stopped").exists():
        if not select.select([incoming], [], [], 12)[0]:
            return
        header = incoming.read(FACE_PACKET.size)
        if not header:
            return
        action, length = FACE_PACKET.unpack(header)
        if length > 8192:
            raise ValueError("Invalid OpenFace packet length")
        data = incoming.read(length)
        if len(data) != length:
            return
        if action == 3:
            return
        if action == 4 and not data:
            with (directory / "display.log").open("rb") as log:
                log.seek(max(0, os.fstat(log.fileno()).st_size - 8192))
                lines = log.read(8192).splitlines()
            status = next((row for row in reversed(lines) if row.startswith(b"HDMI draws ")), b"")
            outgoing.write(FACE_PACKET.pack(2, len(status)) + status)
            outgoing.flush()
            continue
        if action not in (1, 2):
            raise ValueError("Unknown OpenFace packet")
        if data:
            save_overlay(directory, data)
        response_start = time.monotonic()
        frame = encoder.get() if action == 1 else None
        elapsed_us = round((time.monotonic() - response_start) * 1_000_000)
        response = FACE_FRAME.pack(frame[0], elapsed_us) + frame[1] if frame is not None else b""
        outgoing.write(FACE_PACKET.pack(1, len(response)) + response)
        outgoing.flush()


# Official STAR conf/alignment.py, WFLW edge_info (98-point model).
# Keep the two nose chains open, close eyebrows/eyes/lips, leave pupils unlinked.
# https://github.com/ZhenglinZhou/STAR/blob/master/conf/alignment.py
WFLW_CONTOURS = (
    (0, 32, False),                         # face outline
    (33, 41, True), (42, 50, True),         # eyebrows
    (51, 54, False), (55, 59, False),       # nose bridge and base
    (60, 67, True), (68, 75, True),         # eyes
    (76, 87, True), (88, 95, True),         # outer and inner lips
)


class LandmarkTracker:
    """Track local image patches and re-anchor them whenever OpenFace reports."""

    def __init__(self, overlay_path):
        import numpy as np

        self.np = np
        self.path = overlay_path
        self.history = deque(maxlen=128)
        self.notice = None
        self.anchor_sequence = None
        self.anchor_at = 0.0
        self.points = None
        self.bbox = None
        self.gaze = None
        patch_y, patch_x = np.meshgrid(np.arange(-2, 3), np.arange(-2, 3))
        self.patch_offsets = (patch_y * OV_WIDTH + patch_x).ravel()
        shift_y, shift_x = np.meshgrid(np.arange(-5, 6), np.arange(-5, 6))
        self.shifts = np.column_stack((shift_x.ravel(), shift_y.ravel()))
        self.shift_offsets = self.shifts[:, 1] * OV_WIDTH + self.shifts[:, 0]
        self.penalty = 5 * np.abs(self.shifts).sum(axis=1)
        edges = []
        for first, last, closed in WFLW_CONTOURS:
            edges.extend((point, point + 1) for point in range(first, last))
            if closed:
                edges.append((last, first))
        self.edges = np.asarray(edges)

    def track(self, previous, current, points, bbox):
        np = self.np
        x, y = np.rint(points).astype(int).T
        x = x.clip(7, current.shape[1] - 8)
        y = y.clip(7, current.shape[0] - 8)
        indices = (y * OV_WIDTH + x)[:, None] + self.patch_offsets
        before = previous.ravel()[indices].astype(np.int16)
        differences = current.ravel()[
            indices[:, None, :] + self.shift_offsets[None, :, None]
        ].astype(np.int16)
        differences -= before[:, None, :]
        differences -= differences.sum(axis=2, keepdims=True, dtype=np.int16) // 25
        np.abs(differences, out=differences)
        cost = differences.sum(axis=2, dtype=np.int16)
        choice = (cost + self.penalty).argmin(axis=1)
        motion = self.shifts[choice].astype(np.float32)
        error = cost[np.arange(len(points)), choice]
        mean = before.sum(axis=1, keepdims=True, dtype=np.int16) // 25
        textured = np.abs(before - mean).sum(axis=1, dtype=np.int16) >= 75
        valid = textured & (error <= 350)
        if valid.sum() < 8:
            return points, bbox, 0, 0.0
        center = np.median(motion[valid], axis=0)
        valid &= np.abs(motion - center).max(axis=1) <= 3
        if valid.sum() < 8:
            return points, bbox, 0, 0.0
        motion[~valid] = center
        displacement = float(np.abs(motion).mean())
        moved = (points + motion).clip((0, 0), (OV_WIDTH - 1, OV_HEIGHT - 1))
        bounds = bbox + np.tile(center, 2)
        return moved, bounds, int(valid.sum()), displacement

    def read_anchor(self, sequence):
        np = self.np
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                mtime = os.fstat(stream.fileno()).st_mtime_ns
                if self.notice == mtime:
                    return None
                self.notice = mtime
                if time.time_ns() - mtime > 1_600_000_000:
                    return None
                result = json.loads(stream.read(8193))
            source = int(result["sequence"])
            if not 0 <= source <= sequence:
                return None
            if not result["landmarks"]:
                self.points = None
                return None
            points = np.asarray(result["landmarks"], dtype=np.float32)
            bbox = np.asarray(result["bbox"], dtype=np.float32)
            gaze = np.asarray(result["gaze"], dtype=np.float32)
            if points.shape != (98, 2) or bbox.shape != (4,) or gaze.shape != (2,):
                return None
            if not all(np.isfinite(item).all() for item in (points, bbox, gaze)):
                return None
            return source, points, bbox, gaze
        except (FileNotFoundError, ValueError, KeyError, TypeError, OverflowError):
            return None

    def update(self, sequence, frame):
        np = self.np
        if self.history and sequence <= self.history[-1][0]:
            self.history.clear()
            self.points = None
        # Integer grayscale with coefficients summing to 256.
        gray = ((frame[:, :, 0].astype(np.uint16) * 29
                 + frame[:, :, 1].astype(np.uint16) * 150
                 + frame[:, :, 2].astype(np.uint16) * 77) >> 8).astype(np.uint8)
        previous = self.history[-1] if self.history else None
        now = time.monotonic()
        self.history.append((sequence, gray, now))
        while self.history and now - self.history[0][2] > TRACK_HISTORY_SECONDS:
            self.history.popleft()
        reliable, displacement = 0, 0.0
        anchor = self.read_anchor(sequence)
        if anchor is not None:
            source, points, bbox, gaze = anchor
            last = None
            matched = False
            for index, image, captured_at in self.history:
                if index == source:
                    last = image
                    matched = True
                elif last is not None:
                    points, bbox, _, _ = self.track(last, image, points, bbox)
                    last = image
            if matched:
                self.anchor_sequence = source
                self.anchor_at = now
                self.points, self.bbox, self.gaze = points, bbox, gaze
                return True, 0, 0.0
        if self.points is not None and now - self.anchor_at <= TRACK_HISTORY_SECONDS:
            if previous is not None and now - previous[2] <= 0.1:
                self.points, self.bbox, reliable, displacement = self.track(
                    previous[1], gray, self.points, self.bbox
                )
        else:
            self.points = None
        return False, reliable, displacement


def draw_overlay(image, tracker):
    import numpy as np

    if tracker.points is None:
        return False

    def line(start, end, color):
        delta = end - start
        size = int(np.abs(delta).max()) + 1
        x = np.rint(np.linspace(start[0], end[0], size)).astype(int).clip(0, OV_WIDTH - 1)
        y = np.rint(np.linspace(start[1], end[1], size)).astype(int).clip(0, OV_HEIGHT - 1)
        image[y, x] = color

    landmarks = np.rint(tracker.points).astype(int).clip((0, 0), (OV_WIDTH - 1, OV_HEIGHT - 1))
    starts, ends = landmarks[tracker.edges].transpose(1, 0, 2)
    deltas = ends - starts
    lengths = np.maximum(np.abs(deltas).max(axis=1), 1)
    ratios = np.minimum(np.arange(lengths.max() + 1) / lengths[:, None], 1)
    contour = np.rint(starts[:, None] + deltas[:, None] * ratios[:, :, None]).astype(int)
    # A one-pixel source line can disappear when 640x480 is reduced to the
    # 480x360 OpenFace panel. A 3x3 stroke keeps the same official edge graph
    # visible after resampling, without smoothing or inventing new landmarks.
    xs, ys = contour[:, :, 0], contour[:, :, 1]
    for dy in (-1, 0, 1):
        yy = (ys + dy).clip(0, OV_HEIGHT - 1)
        for dx in (-1, 0, 1):
            image[yy, (xs + dx).clip(0, OV_WIDTH - 1)] = 0x58ff7d
    for x, y in landmarks[96:98]:
        image[max(0,y-1):min(OV_HEIGHT,y+2), max(0,x-1):min(OV_WIDTH,x+2)] = 0x58ff7d
    x1, y1, x2, y2 = np.rint(tracker.bbox).astype(int).clip(
        (0, 0, 0, 0), (OV_WIDTH - 1, OV_HEIGHT - 1, OV_WIDTH - 1, OV_HEIGHT - 1)
    )
    image[y1:y2 + 1, [x1, x2]] = 0x2bdcff
    image[[y1, y2], x1:x2 + 1] = 0x2bdcff
    yaw, pitch = tracker.gaze
    origin = tracker.points[96:98].mean(axis=0)
    end = origin + (-35 * np.cos(pitch) * np.sin(yaw), -35 * np.sin(pitch))
    line(origin, end, 0xffff80)
    return True


# BEGIN EVENT FUSION
"""Event-count/landmark fusion. Embedded into dual-hdmi.py for verified deployment.

Homography is a face-plane approximation. This detects localized event bursts,
not emotions, abnormality, eye velocity, or a verified blink classification.
"""
import ctypes
import json
import time
from pathlib import Path

import numpy as np


class EventBin(ctypes.Structure):
    _fields_ = [('cur', ctypes.c_uint64), ('t0', ctypes.c_int64),
                ('tu', ctypes.c_int64), ('out', ctypes.c_int64),
                ('start', ctypes.c_uint32), ('last', ctypes.c_uint32),
                ('flags', ctypes.c_uint32), ('step', ctypes.c_uint32),
                ('gap', ctypes.c_uint32), ('pad', ctypes.c_uint32)]


def project_points(points, matrix):
    homogeneous = np.column_stack((points, np.ones(len(points)))) @ matrix.T
    if not np.isfinite(homogeneous).all() or np.any(np.abs(homogeneous[:, 2]) < 1e-6):
        raise ValueError('invalid homography projection')
    return homogeneous[:, :2] / homogeneous[:, 2:]


_FAST_DVS = None
_DVS_FEATURE_POOL = None

def polygon_mask(polygon):
    if _FAST_DVS is not None:return _FAST_DVS.polygon(polygon)
    # Count cells are native 6x6 DVS pixels, in the displayed (flipped) view.
    mask = np.zeros((120, 160), bool)
    # Scan only the bounding rows/columns. The eyes use ~90 of 19,200 cells.
    lo = np.floor(polygon.min(axis=0)/6).clip((0,0),(160,120)).astype(int)
    hi = np.ceil(polygon.max(axis=0)/6).clip((0,0),(160,120)).astype(int)
    x = np.arange(lo[0],hi[0])*6+3
    y = (np.arange(lo[1],hi[1])*6+3)[:,None]
    patch = mask[lo[1]:hi[1],lo[0]:hi[0]]
    for a, b in zip(polygon, np.roll(polygon, -1, axis=0)):
        dy = b[1] - a[1]
        if abs(dy) > 1e-9:
            patch ^= ((a[1] > y) != (b[1] > y)) & (x < (b[0] - a[0]) * (y - a[1]) / dy + a[0])
    return mask


class BurstDetector:
    """Warm up an adaptive baseline, reject global activity, and hold alerts."""
    # Live quiet rates were ~1-3 events/pixel/s. A 5-unit noise floor
    # previously hid both eyes and mouth. Ratios are not velocities.
    RATIO_FLOOR = 1.0

    def __init__(self,regions=3):
        self.mean = np.zeros(regions)
        self.quiet = np.zeros((200,regions))
        self.threshold = np.full(regions, np.inf)
        self.samples = 0
        self.hits = np.zeros(regions, int)
        self.until = np.zeros(regions)
        self.ratios = np.zeros(regions)
        self.peak = np.zeros(regions)
        self.valid = False

    def suppress(self):
        # Require new evidence after any gap. Do not resume an old held alert.
        self.valid = False
        self.hits.fill(0)
        self.until.fill(0)
        self.ratios.fill(0)
        self.peak.fill(0)

    def step(self, rates, counts, reference_rate, now, safe):
        rates, counts = np.asarray(rates), np.asarray(counts)
        if (not safe or not np.isfinite(reference_rate) or reference_rate < 0
                or not np.isfinite(rates).all() or (rates < 0).any()
                or not np.isfinite(counts).all() or (counts < 0).any()):
            self.suppress()
            return np.zeros_like(self.mean,dtype=bool), False
        # The reference excludes eyes/mouth. Reject broad illumination/body motion.
        global_activity = reference_rate > 4 and reference_rate > float(rates.max()) * .65
        if global_activity:
            self.suppress()
            return np.zeros_like(self.mean,dtype=bool), True
        self.valid = self.samples >= 50
        if self.valid and self.samples % 10 == 0:
            # Use a lower quantile rather than tracking the motion itself.
            # At 20 ms/bin, the window holds up to 4 s of valid observations.
            quiet = self.quiet[:min(self.samples,len(self.quiet))]
            a, b = int(len(quiet)*.15), int(len(quiet)*.30)
            ranked = np.partition(quiet,(a,b),axis=0)
            self.mean[:] = np.maximum(ranked[b], self.RATIO_FLOOR)
            spread = np.maximum(.35, 2*(ranked[b]-ranked[a]))
            self.threshold = np.maximum(self.mean*2.5, self.mean+4*spread)
        high = (rates > self.threshold) & (rates > reference_rate*1.8) & (counts >= 30)
        if self.valid:
            np.divide(rates, self.mean, out=self.ratios)
            # Include both bins of the confirmation pair in the visible peak.
            self.peak[(self.until <= now) & ((self.hits == 0) | ~high)] = 0
            self.hits = np.where(high, self.hits + 1, 0)
            self.until[self.hits >= 2] = now + .22
            np.maximum(self.peak, self.ratios, out=self.peak)
            self.peak[(self.until <= now) & ~high] = 0
        active = self.until > now
        self.quiet[self.samples % len(self.quiet)] = np.where(high, self.mean, rates)
        self.samples += 1
        return active, global_activity


class EventFusion:
    def __init__(self, lib, directory, flipped, rgb_size=(320,240), rgb_profile=None):
        self.directory = Path(directory)
        self.config = Path('/home/ina/.e850-dual/fusion-calibration.json')
        self.lib = lib
        self.rgb_size = tuple(rgb_size)
        self.rgb_profile = rgb_profile
        self.source_metadata = {}
        self.state = EventBin(cur=2**64-1, step=20000, gap=3000000)
        self.acc = np.zeros((2, 120, 160), np.uint32)
        lib.dvs_act_bin.argtypes = [ctypes.POINTER(EventBin), ctypes.c_void_p]
        lib.dvs_act_bin.restype = ctypes.c_int
        lib.dvs_surface.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        lib.dvs_surface.restype = ctypes.c_int
        self.flipped = flipped
        self.matrix = None
        self.calibration = None
        self.config_stamp = None
        self.checked = 0
        self.status = 'CALIBRATION REQUIRED'
        self.rois = None
        self.detector = BurstDetector()
        self.active = np.zeros(3, bool)
        self.rates = np.zeros(3)
        self.display_ratios = np.zeros(3)
        self.peak_ratios = np.zeros(3)
        self.bursts_by_region = np.zeros(3, np.int64)
        self.count_after = np.zeros(3)
        self.clock_age_ms = None
        self.bins = self.events = self.alerts = 0
        self.last_event_at = 0
        self.stats_at = time.monotonic()
        self.next_status = 0
        self.history = []
        self.last_center = None
        self.current_center = None
        self.motion_until = 0
        self.global_activity = False

    def suppress(self, status=None, drop_geometry=False):
        self.active.fill(False)
        self.display_ratios.fill(0)
        self.rates.fill(0)
        self.global_activity = False
        self.detector.suppress()
        if status:
            self.status = status
        if drop_geometry:
            self.rois = None
            self.history.clear()
            self.last_center = None

    def reload(self, now):
        if now - self.checked < 1:
            return
        self.checked = now
        try:
            stamp = self.config.stat().st_mtime_ns
            if stamp == self.config_stamp:
                return
            self.config_stamp = stamp
            self.matrix = None
            self.rois = None
            data = json.loads(self.config.read_text())
            matrix = np.asarray(data['homography'], float)
            origin = np.asarray(data['face_eye_center_rgb'], float)
            distance = float(data['face_eye_distance_rgb'])
            errors = np.asarray(data['validation_errors_px'], float)
            rms = float(data['fit_rms_px'])
            if (data['version'] != 1 or data['rgb_size'] != list(self.rgb_size)
                    or data.get('rgb_profile') != self.rgb_profile
                    or data['dvs_size'] != [960, 720]
                    or data['dvs_vertical_flip'] != self.flipped
                    or data['rgb_horizontal_flip'] is not True
                    or matrix.shape != (3, 3) or not np.isfinite(matrix).all()
                    or abs(np.linalg.det(matrix)) < 1e-9
                    or origin.shape != (2,) or not np.isfinite(origin).all()
                    or not np.isfinite(distance) or distance <= 1
                    or errors.shape != (2,) or not np.all((errors >= 0) & (errors <= 18))
                    or not 0 <= rms <= 12):
                raise ValueError('calibration validation/orientation failed')
            self.calibration = data
            self.matrix = matrix
            self.detector = BurstDetector()
            self.peak_ratios.fill(0)
            self.suppress('WAITING FOR FACE', drop_geometry=True)
            print('FUSION calibration loaded: held-out errors ' + str(data['validation_errors_px']), flush=True)
        except FileNotFoundError:
            self.matrix = None
            self.config_stamp = None
            self.peak_ratios.fill(0)
            self.suppress('CALIBRATION REQUIRED', drop_geometry=True)
        except (ValueError, KeyError, TypeError) as error:
            self.matrix = None
            self.peak_ratios.fill(0)
            self.suppress('CALIBRATION INVALID', drop_geometry=True)
            print('FUSION calibration rejected: ' + str(error), flush=True)

    def landmarks(self, tracker, now):
        self.current_center = None
        if self.matrix is None:
            self.suppress(drop_geometry=True)
            return
        if (tracker.points is None or tracker.points.shape != (98, 2)
                or not np.isfinite(tracker.points).all() or now - tracker.anchor_at > .7):
            self.suppress('WAITING FOR FACE', drop_geometry=True)
            return
        points = tracker.points.copy()
        center = points[60:76].mean(axis=0)
        self.current_center = center
        eye_distance = float(np.linalg.norm(points[60:68].mean(axis=0) - points[68:76].mean(axis=0)))
        scale = self.rgb_size[0]/320
        if self.last_center is not None and np.linalg.norm(center - self.last_center) > 1.8*scale:
            self.motion_until = now + .2
        self.last_center = center
        expected = float(self.calibration['face_eye_distance_rgb'])
        origin = np.asarray(self.calibration['face_eye_center_rgb'])
        # Conservative head-depth/translation gate for an uncalibrated stereo pair.
        safe = (.88 <= eye_distance / max(expected, 1) <= 1.12
                and np.linalg.norm(center - origin) <= max(12*scale, expected * .35))
        if not safe:
            self.suppress('KEEP CALIBRATED POSE', drop_geometry=True)
            return
        if now < self.motion_until:
            self.suppress('HEAD MOTION - SUPPRESSED')
        regions = []
        for first, end, padding in ((60, 68, 3), (68, 76, 3), (76, 96, 4)):
            padding *= scale
            p = points[first:end]
            lo, hi = p.min(axis=0) - padding, p.max(axis=0) + padding
            regions.append(np.array([lo, [hi[0], lo[1]], hi, [lo[0], hi[1]]]))
        face = points[:33]
        lo, hi = face.min(axis=0), face.max(axis=0)
        face_rect = np.array([lo, [hi[0], lo[1]], hi, [lo[0], hi[1]]])
        try:
            polygons = [project_points(p, self.matrix) for p in regions]
            face_poly = project_points(face_rect, self.matrix)
            masks = [polygon_mask(p) for p in polygons]
            reference = polygon_mask(face_poly)
            for mask in masks:
                reference &= ~mask
            # Cache area once per RGB frame. Invalid geometry never enters the
            # event history and therefore cannot corrupt the rolling baseline.
            sizes = np.array([np.count_nonzero(m) for m in masks] + [np.count_nonzero(reference)])
            if ((sizes[:3] < 4).any() or sizes[3] < 10 or
                    not all((p >= (0, 0)).all() and (p <= (959, 719)).all() for p in polygons)):
                raise ValueError('ROI outside DVS or undersized masks')
            areas = sizes * (36 * .02)
            indices = [np.nonzero(m) for m in (*masks, reference)]
            self.rois = (now, regions, polygons, masks, reference, safe, areas, indices)
            self.history.append(self.rois)
            self.history = [item for item in self.history if now-item[0] < .35]
        except ValueError:
            self.suppress('KEEP CALIBRATED POSE', drop_geometry=True)

    def bin_time(self):
        info = (ctypes.c_uint32 * 4)()
        self.lib.dvs_surface(0, 0, None, info)
        newest = int(info[0])
        offset = int(info[1]) | int(info[2]) << 32
        if offset & (1 << 63):
            offset -= 1 << 64
        elapsed = ((newest - int(self.state.last)) & 0xffffffff) + int(self.state.tu) - (int(self.state.out) + int(self.state.step))
        return (newest + offset - elapsed) / 1e6

    def poll(self, now):
        self.reload(now)
        if self.matrix is None or self.rois is None:
            self.suppress(drop_geometry=True)
        elif now - self.rois[0] > .2:
            self.suppress('WAITING FOR FACE', drop_geometry=True)
        for _ in range(16):  # Drain, but do not starve the display/capture threads.
            result = self.lib.dvs_act_bin(ctypes.byref(self.state), self.acc.ctypes.data)
            if result == 0:
                break
            if result != 1:
                self.detector = BurstDetector()
                self.suppress('BASELINE WARMUP' if self.matrix is not None else None, drop_geometry=True)
                print('FUSION sensor bin reset', flush=True)
                continue
            observer = getattr(self, 'bin_observer', None)
            if observer is not None:
                observer(self.state, self.acc, now, self.flipped)
            counts = self.acc.sum(axis=0, dtype=np.uint64)
            self.bins += 1
            self.events += int(counts.sum())
            self.last_event_at = now
            self.clock_age_ms = (now - self.bin_time()) * 1000
            # Receiver/compositor timestamps are not RGB exposure timestamps.
            # This bound rejects gross clock errors, not a claim of HW synchrony.
            clock_ok = -20 <= self.clock_age_ms <= 180
            if self.rois is None:
                continue
            event_at = now - max(0, self.clock_age_ms / 1000)
            geometry = min(self.history, key=lambda item: abs(item[0]-event_at), default=None)
            if not clock_ok:
                self.suppress('EVENT CLOCK STALE')
                continue
            if geometry is None or abs(geometry[0] - event_at) > .15 or now-geometry[0] > .2:
                self.suppress('WAITING FOR FACE')
                continue
            if event_at < self.motion_until:
                self.suppress('HEAD MOTION - SUPPRESSED')
                continue
            _, _, _, masks, reference, safe, areas, indices = geometry
            if self.flipped:
                counts = counts[::-1]
            totals = np.asarray([int(counts[index].sum()) for index in indices[:3]])
            self.rates = totals / areas[:3]
            reference_rate = float(counts[indices[3]].sum()) / areas[3]
            self.active, self.global_activity = self.detector.step(self.rates, totals, reference_rate, now, safe)
            # Count confirmations, not prolonged display holds or brief gaps
            # during a single burst. Require 250 ms without confirmation.
            confirmed = self.detector.hits >= 2
            starts = confirmed & (event_at >= self.count_after)
            self.count_after[confirmed] = event_at + .25
            self.bursts_by_region += starts
            self.alerts += int(starts.sum())
            self.display_ratios[:] = np.where(self.active, self.detector.peak, self.detector.ratios)
            np.maximum(self.peak_ratios, self.detector.ratios, out=self.peak_ratios)
            self.status = ('GLOBAL ACTIVITY - SUPPRESSED' if self.global_activity else
                           'BASELINE WARMUP' if not self.detector.valid else 'LOCAL EVENT BURSTS')
        if now - self.last_event_at > .2:
            self.suppress('NO RECENT DVS EVENTS' if self.rois is not None else None)
        if now >= self.next_status:
            self.next_status = now + .5
            payload = dict(status=self.status, bins=self.bins, events=self.events,
                           bursts=self.alerts, rate_per_pixel_s=self.rates.tolist(),
                           bursts_by_region=self.bursts_by_region.tolist(),
                           display_ratios=self.display_ratios.tolist(),
                           peak_ratios=self.peak_ratios.tolist(),
                           baseline_rate_per_pixel_s=self.detector.mean.tolist(),
                           threshold_per_pixel_s=self.detector.threshold.tolist() if self.detector.valid else None,
                           ratio_floor_per_pixel_s=self.detector.RATIO_FLOOR,
                           active=self.active.tolist(), clock_age_ms=self.clock_age_ms,
                           rgb_exposure_synchronized=False, updated_monotonic=now)
            self.publish('fusion-status.json', json.dumps(payload, allow_nan=False).encode())
            self.peak_ratios.fill(0)
        if now-self.stats_at >= 5:
            elapsed = now-self.stats_at
            print(f'FUSION {self.status}; bins {self.bins}; {self.events} events; '
                  f'bursts {self.alerts}; rates {np.round(self.rates, 1).tolist()}; '
                  f'event age {self.clock_age_ms} ms', flush=True)
            self.stats_at = now

    def publish(self, name, content):
        import os
        frames = self.directory / 'frames'
        temp = frames / (name + '.next')
        temp.write_bytes(content)
        os.chown(temp, -1, frames.stat().st_gid)
        os.chmod(temp, 0o640)
        temp.replace(frames / name)

    def snapshot(self, bgr, tracker, now, screen=None):
        request = self.directory / 'frames' / 'fusion-snapshot.request'
        if bgr is None or not request.exists():
            return
        import io
        info = (ctypes.c_uint32 * 4)()
        self.lib.dvs_surface(0, 0, None, info)
        surface = np.zeros((360, 480), np.uint8)
        count = self.lib.dvs_surface(info[0], 120000, surface.ctypes.data, info)
        if count < 0:
            return
        if self.flipped:
            surface = surface[::-1].copy()
        # Capture the same native polarity colors as HDMI, before ROI overlays.
        # This is event visualization, not measured natural scene color.
        width, height, stride = (ctypes.c_int() for _ in range(3))
        self.lib.dvs_frame.restype = ctypes.c_void_p
        self.lib.dvs_frame.argtypes = [ctypes.POINTER(ctypes.c_int)] * 3
        pointer = self.lib.dvs_frame(ctypes.byref(width), ctypes.byref(height), ctypes.byref(stride))
        if not pointer or (width.value, height.value) != (960, 720) or stride.value < 3840:
            raise RuntimeError('DVS color snapshot geometry is invalid')
        buffer = (ctypes.c_uint8 * (height.value*stride.value)).from_address(pointer)
        color = np.ndarray((height.value, width.value), dtype='<u4', buffer=buffer,
                           strides=(stride.value, 4)).copy()
        if self.flipped:
            color = color[::-1]
        rgb_color = np.stack(((color >> 16) & 255, (color >> 8) & 255, color & 255), axis=-1).astype(np.uint8)
        # Read back only the project layout on an explicit, one-shot request.
        # A half-resolution sample bounds transfer size over the COM5 stream.
        extra = {}
        if hasattr(self,'event_trace'):
            extra['event_trace_20ms'] = np.asarray(self.event_trace,dtype=np.float32).reshape(-1,23)
            extra['event_trace_columns'] = np.asarray(
                ['board_monotonic_s','left_eye_rate','right_eye_rate','mouth_rate',
                 'left_eye_active','right_eye_active','mouth_active',
                 'common_event_vx_px_s','common_event_vy_px_s','global_activity',
                 'blob_count','blob_label_mask','left_eye_x','left_eye_y',
                 'right_eye_x','right_eye_y','mouth_x','mouth_y','nose_x','nose_y',
                 'ov_anchor_age_s','pilot_eye_activity','pilot_mouth_activity'])
        if screen is not None and screen.shape == (1080,1920):
            extra['hdmi_xrgb_half'] = screen[::2,::2].copy()
        stream = io.BytesIO()
        np.savez_compressed(stream, rgb=bgr, dvs=surface, dvs_color=rgb_color,
                            rgb_profile=self.rgb_profile or '',
                            sensor_roi=np.asarray(self.source_metadata.get('sensor_roi',[]),dtype=np.int32),
                            points=tracker.points if tracker.points is not None else np.empty((0, 2)),
                            captured_monotonic=now, dvs_events=count, dvs_vertical_flip=self.flipped,
                            dvs_color_semantics='native ON/OFF polarity colors, not natural RGB',
                            fusion_status=self.status, activity_ratios=self.display_ratios.copy(),
                            rgb_exposure_synchronized=False, **extra)
        self.publish('fusion-snapshot.npz', stream.getvalue())
        request.unlink(missing_ok=True)
        print(f'FUSION calibration snapshot: native 960x720 color + {count} events in 120 ms surface', flush=True)


# Tiny built-in font avoids installing any graphics/text dependencies on the board.
_FONT = {
 'A':'010101111101101','B':'110101110101110','C':'011100100100011',
 'D':'110101101101110','E':'111100110100111','F':'111100110100100',
 'G':'011100101101011','H':'101101111101101','I':'111010010010111',
 'J':'001001001101010','K':'101101110101101','L':'100100100100111',
 'M':'101111111101101','N':'101111111111101','O':'010101101101010',
 'P':'110101110100100','Q':'010101101111011','R':'110101110101101',
 'S':'011100010001110','T':'111010010010010','U':'101101101101111',
 'V':'101101101101010','W':'101101111111101','X':'101101010101101',
 'Y':'101101010010010','Z':'111001010100111','-':'000000111000000',
 '0':'111101101101111','1':'010110010010111','2':'110001010100111',
 '3':'110001010001110','4':'101101111001001','5':'111100110001110',
 '6':'011100110101010','7':'111001010010010','8':'010101010101010',
 '9':'010101011001110',':':'000010000010000','.':'000000000000010',
 '/':'001001010100100',' ':'000000000000000'}


from functools import lru_cache

@lru_cache(maxsize=256)
def fusion_text_mask(text,scale):
    mask=np.zeros((5*scale,max(0,len(text)*4*scale-scale)),dtype=bool)
    for i,letter in enumerate(text):
        glyph=np.array(list(_FONT.get(letter,_FONT[' '])))=='1'
        mask[:,i*4*scale:(i*4+3)*scale]=np.repeat(np.repeat(glyph.reshape(5,3),scale,0),scale,1)
    mask.flags.writeable=False
    return mask


def fusion_text(image, text, x, y, color=0xffa0e8ff, scale=3):
    text=text.upper()
    mask=fusion_text_mask(text,scale)
    h,w=mask.shape
    if not w or y<0 or y+h>image.shape[0]:return
    if x>=0 and x+w<=image.shape[1]:
        image[y:y+h,x:x+w][mask]=color
        return
    # Preserve the original rule: only draw complete glyphs at clipped edges.
    for i,letter in enumerate(text):
        left=x+i*4*scale
        if 0<=left and left+3*scale<=image.shape[1]:
            image[y:y+h,left:left+3*scale][mask[:,i*4*scale:(i*4+3)*scale]]=color


def fusion_boxes(image, polygons, active, source_size):
    scale = np.array([image.shape[1]/source_size[0], image.shape[0]/source_size[1]])
    for number, polygon in enumerate(polygons):
        color = 0xffff5030 if active[number] else 0xffffce50
        p = polygon * scale
        for a, b in zip(p, np.roll(p, -1, axis=0)):
            length = min(2000, max(2, int(np.max(np.abs(b-a)))+1))
            edge = np.rint(np.linspace(a, b, length)).astype(int)
            x, y = edge.T
            valid = (x >= 0) & (y >= 0) & (x < image.shape[1]-1) & (y < image.shape[0]-1)
            x, y = x[valid], y[valid]
            image[y, x] = color
            image[y+1, x] = color
        name = ('EYE-A', 'EYE-B', 'MOUTH')[number]
        fusion_text(image, name + (' BURST' if active[number] else ''),
                    max(0, int(p[:, 0].min())), max(0, int(p[:, 1].min())-18), color)

"""Pure numerical native kernels. No camera handles, state or global installation."""
class FastDvsKernels:
    def __init__(self,path):
        self.path=str(path)
        self.lib=ctypes.CDLL(str(path))
        c=ctypes
        self.lib.dvs_sum.argtypes=[c.c_void_p,c.c_void_p]
        self.lib.dvs_polygon.argtypes=[c.c_void_p,c.c_int,c.c_void_p]
        self.lib.dvs_moment.argtypes=[c.c_void_p]+[c.c_double]*4+[c.c_void_p]
        self.lib.dvs_moments3.argtypes=[c.c_void_p]*4
        for name in ('dvs_sum','dvs_polygon','dvs_moment','dvs_moments3'):getattr(self.lib,name).restype=None

    def sum(self,raw):
        raw=np.ascontiguousarray(raw,dtype=np.uint32)
        if raw.shape!=(2,120,160):raise ValueError('DVS input geometry')
        out=np.empty((120,160),np.uint64)
        self.lib.dvs_sum(raw.ctypes.data,out.ctypes.data)
        return out

    def polygon(self,points):
        points=np.ascontiguousarray(points,dtype=np.float64)
        if points.ndim!=2 or points.shape[1]!=2 or not 3<=len(points)<=128 or not np.isfinite(points).all():raise ValueError('DVS polygon')
        out=np.empty((120,160),np.bool_)
        self.lib.dvs_polygon(points.ctypes.data,len(points),out.ctypes.data)
        return out

    def moment(self,counts,center,half):
        grid=np.ascontiguousarray(counts,dtype=np.uint64)
        if grid.shape!=(120,160):raise ValueError('DVS count geometry')
        params=np.asarray([*center,*(half*1.35)],float)
        if not np.isfinite(params).all() or np.any(params[2:]<0):raise ValueError('DVS region geometry')
        out=np.empty(4,np.float64)
        self.lib.dvs_moment(grid.ctypes.data,*params,out.ctypes.data)
        return out

    def moments(self,counts,centers,halfs):
        grid=np.ascontiguousarray(counts,dtype=np.uint64)
        centers=np.ascontiguousarray(centers,dtype=np.float64)
        halfs=np.ascontiguousarray(halfs,dtype=np.float64)
        if grid.shape!=(120,160) or centers.shape!=(3,2) or halfs.shape!=(3,2):raise ValueError('DVS moment geometry')
        if not np.isfinite(centers).all() or not np.isfinite(halfs).all() or np.any(halfs<0):raise ValueError('DVS moment values')
        out=np.empty((3,4),np.float64)
        self.lib.dvs_moments3(grid.ctypes.data,centers.ctypes.data,halfs.ctypes.data,out.ctypes.data)
        return out


def enable_fast_dvs(path):
    global _FAST_DVS
    _FAST_DVS=FastDvsKernels(path)
    return _FAST_DVS

"""Global DVS activity clusters with optional OV landmark labels.

Events are ingested on every 20 ms bin, even if no OV face is available.
An OV anchor names a matching cluster; subsequent motion is DVS-only until
the next anchor. These are activity clusters, not verified anatomical parts.
"""


class DvsBlobTracker:
    LABELS = ('left_eye','right_eye','mouth','nose')

    def __init__(self, shape=(120,160)):
        self.shape = shape
        self.background = np.ones(shape,np.float32)
        self.bins = 0
        self.next_id = 1
        self.tracks = {}
        self.anchor_regions = {}
        self.anchor_at = 0.0
        self.last_label_centers = {}
        self.global_activity = False
        self.total_clusters = 0

    @staticmethod
    def _inside(point,polygon):
        x,y = point
        inside = False
        for a,b in zip(polygon,np.roll(polygon,-1,axis=0)):
            if (a[1]>y)!=(b[1]>y):
                crossing=(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]
                if x<crossing:
                    inside=not inside
        return inside

    @staticmethod
    def _components(active,excess,polarity):
        yy,xx=np.nonzero(active)
        count=len(yy)
        if count==0:
            return []
        indexes=np.full(active.shape,-1,np.int32)
        indexes[yy,xx]=np.arange(count)
        parent=np.arange(count)

        def root(i):
            while parent[i]!=i:
                parent[i]=parent[parent[i]]
                i=parent[i]
            return i

        for i,(y,x) in enumerate(zip(yy,xx)):
            for dy,dx in ((0,-1),(-1,-1),(-1,0),(-1,1)):
                v,w=y+dy,x+dx
                if 0<=v<active.shape[0] and 0<=w<active.shape[1]:
                    j=indexes[v,w]
                    if j>=0:
                        parent[root(i)]=root(int(j))
        groups={}
        for i,(y,x) in enumerate(zip(yy,xx)):
            key=root(i)
            item=groups.setdefault(key,[0.,0.,0.,0,0,0,0,0,0])
            weight=float(excess[y,x])
            item[0]+=weight;item[1]+=weight*(x+.5);item[2]+=weight*(y+.5)
            item[3]+=1
            item[4]=min(item[4],x) if item[3]>1 else x
            item[5]=max(item[5],x)
            item[6]=min(item[6],y) if item[3]>1 else y
            item[7]=max(item[7],y)
            item[8]+=int(polarity[0,y,x])-int(polarity[1,y,x])
        out=[]
        for mass,sx,sy,area,x0,x1,y0,y1,balance in groups.values():
            if area>=3 and mass>=30:
                out.append(dict(center=np.array([sx/mass,sy/mass]),
                                box=(x0,y0,x1+1,y1+1),area=int(area),
                                mass=mass,polarity_balance=int(balance)))
        return sorted(out,key=lambda item:item['mass'],reverse=True)[:64]

    def anchor(self, regions, now):
        """Name existing tracks using OV polygons in native DVS coordinates."""
        self.anchor_regions={name:np.asarray(poly,float)/6 for name,poly in regions.items()}
        self.anchor_at=now
        for track in self.tracks.values():
            track['label']=None
        used=set()
        for name,poly in self.anchor_regions.items():
            candidates=[t for t in self.tracks.values()
                        if t['id'] not in used and now-t['seen']<=.12
                        and self._inside(t['center'],poly)]
            if candidates:
                selected=max(candidates,key=lambda t:t['mass'])
                selected['label']=name
                self.last_label_centers[name]=selected['center'].copy()
                used.add(selected['id'])
            else:
                self.last_label_centers[name]=poly.mean(axis=0)

    def _assign_seed(self,track,now):
        if now-self.anchor_at>1.5:
            return
        occupied={item['label'] for item in self.tracks.values()
                  if item['id']!=track['id'] and item['label'] is not None}
        candidates=[]
        for name,poly in self.anchor_regions.items():
            if name in occupied:
                continue
            center=self.last_label_centers[name]
            distance=float(np.linalg.norm(track['center']-center))
            if self._inside(track['center'],poly) or distance<=4:
                candidates.append((distance,name))
        if candidates:
            track['label']=min(candidates)[1]

    def step(self,polarity,now):
        event=np.asarray(polarity)
        if event.shape!=(2,*self.shape) or not np.issubdtype(event.dtype,np.integer):
            raise ValueError('expected two 120x160 event polarities')
        counts=event[0].astype(np.float32)
        counts+=event[1]
        if not np.isfinite(counts).all():
            raise ValueError('nonfinite DVS counts')
        if self.bins==0:
            self.background[:]=counts+1
        excess=np.maximum(counts-self.background,0)
        active=(counts>=self.background*2.5+8)&(excess>=8)
        active_count=int(np.count_nonzero(active))
        self.global_activity=active_count>300
        # A transient should not immediately become the background.
        factor=np.where(active,.005,.05)
        self.background+=factor*(counts-self.background)
        self.bins+=1
        for ident in tuple(self.tracks):
            if now-self.tracks[ident]['seen']>.3:
                del self.tracks[ident]
        if self.bins<25 or self.global_activity:
            return []
        if active_count>150:
            # Bound Python component work during broad but sub-global change.
            locations=np.flatnonzero(active)
            strongest=np.argpartition(excess.flat[locations],-150)[-150:]
            reduced=np.zeros_like(active)
            reduced.flat[locations[strongest]]=True
            active=reduced
        components=self._components(active,excess,event)
        self.total_clusters+=len(components)
        pairs=[]
        for ident,track in self.tracks.items():
            dt=max(0,min(.12,now-track['seen']))
            predicted=track['center']+track['velocity']*dt
            for index,part in enumerate(components):
                delta=predicted-part['center']
                distance2=float(delta[0]*delta[0]+delta[1]*delta[1])
                radius2=max(25,4*max(track['area'],part['area']))
                if distance2<=radius2:
                    pairs.append((distance2,ident,index))
        used_tracks=set();used_parts=set()
        for _,ident,index in sorted(pairs):
            if ident in used_tracks or index in used_parts:
                continue
            track=self.tracks[ident];part=components[index]
            dt=max(.02,min(.12,now-track['seen']))
            measured=(part['center']-track['center'])/dt
            track['velocity']=.65*track['velocity']+.35*measured
            track['center']=.3*track['center']+.7*part['center']
            track['box']=part['box'];track['area']=part['area']
            track['mass']=part['mass'];track['polarity_balance']=part['polarity_balance']
            track['seen']=now
            if track['label']:
                self.last_label_centers[track['label']]=track['center'].copy()
            used_tracks.add(ident);used_parts.add(index)
        for index,part in enumerate(components):
            if index in used_parts or len(self.tracks)>=32:
                continue
            ident=self.next_id;self.next_id+=1
            track=dict(id=ident,center=part['center'],velocity=np.zeros(2),
                       box=part['box'],area=part['area'],mass=part['mass'],
                       polarity_balance=part['polarity_balance'],seen=now,label=None)
            self.tracks[ident]=track
            self._assign_seed(track,now)
        return components

    def labeled(self,now):
        return {t['label']:t for t in self.tracks.values()
                if t['label'] is not None and now-t['seen']<=.12}

"""Provisional DVS-only activity labels inside OV-identified facial regions.

The labels mean event activity in an eye or mouth region. They do not infer
blinks, gaze, intent, or abnormality. OV updates correct region geometry;
the decision itself uses only DVS rates between those updates.
"""
from collections import deque

import numpy as np


def classify_activity(rates, baseline):
    rates = np.asarray(rates, float)
    baseline = np.asarray(baseline, float)
    ratio = rates / np.maximum(baseline, 1)
    eye_gain = np.minimum(ratio[..., 0], ratio[..., 1])
    mouth_gain = ratio[..., 2]
    eye = (eye_gain >= 1.45) & (eye_gain >= mouth_gain * 1.25)
    mouth = ((mouth_gain >= 1.55) &
             (mouth_gain >= ratio[..., :2].mean(axis=-1) * 1.15))
    return eye, mouth


class DvsActivityPilot:
    def __init__(self):
        self.recent = deque(maxlen=10)  # ~200 ms of 20 ms event bins
        self.eye = False
        self.mouth = False

    def reset(self):
        self.recent.clear()
        self.eye = self.mouth = False

    def step(self, rates, baseline, valid):
        if not valid or not np.isfinite(rates).all():
            self.reset()
            return self.eye, self.mouth
        self.recent.append(np.asarray(rates, float).copy())
        if len(self.recent) < self.recent.maxlen:
            self.eye = self.mouth = False
            return self.eye, self.mouth
        median = np.median(np.asarray(self.recent), axis=0)
        eye, mouth = classify_activity(median, baseline)
        self.eye, self.mouth = bool(eye), bool(mouth)
        return self.eye, self.mouth


class FacePartStates:
    """Open/closed observations from RGB landmarks, not DVS energy alone."""
    def __init__(self):
        self.history = deque(maxlen=60)
        self.states = ['UNKNOWN'] * 3
        self.apertures = np.zeros(3)
        self.updated_at = None

    def anchor(self, points, now):
        points = np.asarray(points, float)
        if points.shape != (98, 2) or not np.isfinite(points).all():
            self.reset()
            return
        ratios = []
        for first in (60, 68):
            eye = points[first:first+8]
            width = np.linalg.norm(eye[0]-eye[4])
            if width < 5:
                self.reset()
                return
            gap = sum(np.linalg.norm(eye[a]-eye[b]) for a,b in ((1,7),(2,6),(3,5)))/3
            ratios.append(float(gap/width))
        mouth = points[88:96]
        width = np.linalg.norm(mouth[0]-mouth[4])
        if width < 5:
            self.reset()
            return
        ratios.append(float(sum(np.linalg.norm(mouth[a]-mouth[b])
                                for a,b in ((1,7),(2,6),(3,5)))/3/width))
        self.apertures[:] = ratios
        self.history.append(np.asarray(ratios[:2]))
        reference = np.maximum(np.percentile(np.asarray(self.history),85,axis=0),.18)
        for i in range(2):
            if ratios[i] < max(.10, reference[i]*.60):
                self.states[i] = 'CLOSED'
            elif ratios[i] > max(.14, reference[i]*.75):
                self.states[i] = 'OPEN'
        if ratios[2] > .12:
            self.states[2] = 'OPEN'
        elif ratios[2] < .07:
            self.states[2] = 'CLOSED'
        self.updated_at = now

    def reset(self):
        self.history.clear()
        self.states[:] = ['UNKNOWN'] * 3
        self.apertures.fill(0)
        self.updated_at = None


class FineEventMotion:
    """Short local event changes with a quiet baseline and Poisson noise floor.

    This reports a change near an eyelid/lip; it never assigns open/closed.
    Three 20ms bins are averaged. Two successive excesses confirm a change.
    """
    def __init__(self):
        self.reset()

    def reset(self):
        self.warmup = []
        self.recent = deque(maxlen=3)
        self.mean = np.zeros(3)
        self.ratios = np.zeros(3)
        self.active = np.zeros(3, bool)
        self.hits = np.zeros(3, int)
        self.hold = np.zeros(3, int)

    def step(self, counts, safe):
        counts = np.asarray(counts, float)
        if not safe or counts.shape != (3,) or not np.isfinite(counts).all() or (counts<0).any():
            self.recent.clear()
            self.active.fill(False)
            self.hits.fill(0)
            self.hold.fill(0)
            return self.active
        self.recent.append(counts.copy())
        if len(self.warmup)<50:
            self.warmup.append(counts.copy())
            self.mean[:] = np.maximum(np.median(self.warmup,axis=0),1)
            self.active.fill(False)
            return self.active
        measured = np.mean(self.recent,axis=0)
        self.ratios[:] = measured/self.mean
        excess = np.maximum(self.mean*.15, np.maximum(4,2.5*np.sqrt(self.mean/3)))
        high = measured > self.mean+excess
        self.hits[:] = np.where(high,self.hits+1,0)
        self.hold[:] = np.maximum(self.hold-1,0)
        self.hold[self.hits>=2] = 6
        self.active[:] = self.hold>0
        # Do not adapt the baseline upward into sustained facial activity.
        quiet = ~high & ~self.active
        self.mean[quiet] = .998*self.mean[quiet]+.002*measured[quiet]
        return self.active

"""Depth-aware OV to DVS registration and continuous event-region tracking.

The output is an event-activity motion estimate. It is not an anatomical
velocity, blink classifier, gaze estimate, or abnormality diagnosis.
"""
from collections import deque


class StereoMapper:
    def __init__(self, data):
        self.rgb_k = np.asarray(data['rgb_K'], float)
        self.event_k = np.asarray(data['event_K'], float)
        self.rgb_d = np.asarray(data['rgb_distortion'], float)
        self.event_d = np.asarray(data['event_distortion'], float)
        self.rotation = np.asarray(data['rgb_to_event_R'], float)
        self.translation = np.asarray(data['rgb_to_event_T_mm'], float)
        if (self.rgb_k.shape != (3, 3) or self.event_k.shape != (3, 3)
                or self.rgb_d.shape != (5,) or self.event_d.shape != (5,)
                or self.rotation.shape != (3, 3) or self.translation.shape != (3,)
                or not all(np.isfinite(q).all() for q in
                           (self.rgb_k, self.event_k, self.rgb_d, self.event_d,
                            self.rotation, self.translation))
                or min(self.rgb_k[0,0], self.rgb_k[1,1],
                       self.event_k[0,0], self.event_k[1,1]) <= 0
                or abs(np.linalg.det(self.rotation)-1) > .05):
            raise ValueError('invalid stereo camera matrices')

    @staticmethod
    def distort(q, d):
        x, y = q[..., 0], q[..., 1]
        r2 = x*x+y*y
        radial = 1+d[0]*r2+d[1]*r2*r2+d[4]*r2*r2*r2
        return np.stack((x*radial+2*d[2]*x*y+d[3]*(r2+2*x*x),
                         y*radial+d[2]*(r2+2*y*y)+2*d[3]*x*y), axis=-1)

    def project(self, points, depth_mm):
        p = np.asarray(points, float).reshape(-1,2)
        if not np.isfinite(p).all() or not 200 <= depth_mm <= 2000:
            raise ValueError('invalid face geometry or depth')
        measured = (p-self.rgb_k[:2,2]) / np.diag(self.rgb_k)[:2]
        q = measured.copy()
        for _ in range(12):
            error = self.distort(q, self.rgb_d)-measured
            q -= error
        ray = np.column_stack((q, np.ones(len(q))))*depth_mm
        xyz = ray@self.rotation.T+self.translation
        if np.any(xyz[:,2] <= 0):
            raise ValueError('stereo points behind DVS')
        event = self.distort(xyz[:,:2]/xyz[:,2:3], self.event_d)
        result = event * np.diag(self.event_k)[:2]+self.event_k[:2,2]
        if not np.isfinite(result).all():
            raise ValueError('invalid stereo projection')
        return result*2  # calibration uses 480x360, compositor uses 960x720


class EventRegionTracker:
    """One DVS stream feeds three independent local event activity trackers."""
    def __init__(self):
        self.centers = np.zeros((3,2), float)  # 6-pixel DVS cell coordinates
        self.anchor_centers = np.zeros((3,2), float)
        self.half_sizes = np.ones((3,2), float)
        self.displacement = np.zeros((3,2), float)
        self.velocity = np.zeros((3,2), float)
        self.event_strength = np.zeros(3, float)
        self.last_measurement = np.zeros(3, float)
        self.last_centroid = np.full((3,2),np.nan)
        self.common_velocity = np.zeros(2, float)
        self.relative_velocity = np.zeros((3,2), float)
        self.common_valid = False
        self.anchor_at = 0.0
        self.ready = False

    def anchor(self, polygons, now):
        for i, polygon in enumerate(polygons[:3]):
            lo, hi = np.min(polygon,axis=0)/6, np.max(polygon,axis=0)/6
            self.anchor_centers[i] = (lo+hi)/2
            self.half_sizes[i] = np.maximum((hi-lo)/2, 2)
        # An OV update corrects drift, while a small accumulated DVS shift is
        # retained to avoid a visible jump between the unsynchronized streams.
        if self.ready and now-self.anchor_at < 1.2:
            delta = np.clip(self.centers-self.anchor_centers, -2, 2)
            self.centers[:] = self.anchor_centers + delta*.25
        else:
            self.centers[:] = self.anchor_centers
            self.velocity.fill(0)
        self.last_centroid.fill(np.nan)
        self.last_measurement.fill(0)
        self.anchor_at = now
        self.ready = True

    def step(self, counts, now, global_motion=False):
        if not self.ready:
            return
        native_moments=None
        if _FAST_DVS is not None and not global_motion:
            counts=np.ascontiguousarray(counts)
            if _DVS_FEATURE_POOL is not None:
                jobs=[_DVS_FEATURE_POOL.submit(_FAST_DVS.moment,counts,self.centers[i].copy(),self.half_sizes[i].copy()) for i in range(3)]
                native_moments=[job.result() for job in jobs]
            else:native_moments=_FAST_DVS.moments(counts,self.centers,self.half_sizes)
        for i in range(3):
            cx, cy = self.centers[i]
            wx, wy = self.half_sizes[i]*1.35
            x0 = max(0, int(cx-wx)); x1 = min(160, int(cx+wx+1))
            y0 = max(0, int(cy-wy)); y1 = min(120, int(cy+wy+1))
            patch = counts[y0:y1,x0:x1]
            if patch.size == 0 or global_motion:
                self.velocity[i] *= .8
                self.last_centroid[i] = np.nan
                continue
            # Remove broad background activity so a face edge is more likely
            # to dominate. No event is interpreted as a static face feature.
            if native_moments is not None:
                total,positive,mx,my = native_moments[i]
                measured=np.array([mx,my])
            else:
                floor = float(np.median(patch))
                weight = np.maximum(patch.astype(float)-floor, 0)
                total = float(weight.sum())
                positive=np.count_nonzero(weight)
                if total>0:
                    yy, xx = np.indices(weight.shape)
                    measured=np.array([float((weight*(xx+x0+.5)).sum()/total),
                                       float((weight*(yy+y0+.5)).sum()/total)])
            self.event_strength[i] = total
            if total < 40 or positive < 3:
                self.velocity[i] *= .8
                if now-self.last_measurement[i] > .12:
                    self.last_centroid[i] = np.nan
                continue
            previous = self.centers[i].copy()
            recent = now-self.last_measurement[i] <= .12
            shift = measured-self.last_centroid[i] if recent else np.zeros(2)
            # A jump to another facial edge is not a continuous track.
            if not np.isfinite(shift).all() or np.linalg.norm(shift)>max(1.8,self.half_sizes[i].max()*.8):
                shift = np.zeros(2)
            self.last_centroid[i] = measured
            proposal = previous + np.clip(shift,-1.2,1.2)*.7
            # Event blobs can switch from one eyelid edge to the other. Never
            # let that carry a region arbitrarily far from its OV identity.
            limit = np.maximum(3, self.half_sizes[i]*.75)
            self.centers[i] = self.anchor_centers[i] + np.clip(
                proposal-self.anchor_centers[i], -limit, limit)
            dt = max(.02, min(.2, now-max(self.last_measurement[i],now-.02)))
            instant = (self.centers[i]-previous)*6/dt
            self.velocity[i] = .75*self.velocity[i]+.25*instant
            self.last_measurement[i] = now
        self.displacement[:] = (self.centers-self.anchor_centers)*6
        # When all three regions have recent events, their median movement is
        # a rough common head-motion component. One changing eye is an outlier.
        recent = (now-self.last_measurement <= .06) & (self.event_strength >= 40)
        self.common_valid = bool(np.all(recent))
        if self.common_valid:
            self.common_velocity[:] = np.median(self.velocity,axis=0)
            self.relative_velocity[:] = self.velocity-self.common_velocity
        else:
            self.common_velocity.fill(0)
            self.relative_velocity[:] = self.velocity


class StereoEventFusion(EventFusion):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stereo_config = Path('/home/ina/.e850-dual/fusion-stereo.json')
        self.stereo_stamp = None
        self.stereo_profile = None
        self.stereo_file_seen = False
        self.mapper = None
        self.region_tracker = EventRegionTracker()
        self.blobs = DvsBlobTracker()
        self.activity_pilot = DvsActivityPilot()
        self.part_states = FacePartStates()
        self.fine_motion = FineEventMotion()
        self.fine_indices = None
        self.fine_sizes = None
        self.blob_acc = np.zeros((2,120,160),np.uint32)
        self.blob_pending = 0
        self.global_blob_tracking = True
        self.max_bins_per_poll = 16
        self.event_trace = deque(maxlen=3000)  # 60 seconds at 20 ms/bin
        self.depth_mm = None
        self.tracked_bins = 0
        self.rgb_anchor_regions = None
        self.event_anchor_polygons = None
        self.face_reference_mask = None
        self.last_ov_anchor_at = None
        self.last_roi_shift = np.zeros((3,2),float)

    def suppress(self, status=None, drop_geometry=False):
        super().suppress(status,drop_geometry)
        if drop_geometry and hasattr(self,'region_tracker'):
            self.activity_pilot.reset()
            self.part_states.reset()
            self.fine_motion.reset()
            self.fine_indices = None
            self.region_tracker.ready = False
            self.region_tracker.displacement.fill(0)
            self.region_tracker.velocity.fill(0)
            self.region_tracker.relative_velocity.fill(0)
            self.region_tracker.common_velocity.fill(0)
            self.region_tracker.common_valid = False

    def reload(self, now):
        try:
            stamp = self.stereo_config.stat().st_mtime_ns
        except FileNotFoundError:
            self.stereo_file_seen = False
            self.mapper = None
            return super().reload(now)
        self.stereo_file_seen = True
        profile = (self.rgb_profile,self.flipped,self.rgb_size)
        if self.stereo_stamp == stamp and self.stereo_profile == profile:
            return
        try:
            data = json.loads(self.stereo_config.read_text())
            if (data.get('version') != 1 or not data.get('validation_passed')
                    or data.get('rgb_size') != list(self.rgb_size)
                    or data.get('dvs_size') != [480,360]
                    or data.get('rgb_profile') != self.rgb_profile
                    or data.get('dvs_vertical_flip') != self.flipped
                    or data.get('held_out_depth_span_mm', 0) < 50
                    or max(row['rms_px'] for row in data['held_out']) > 5):
                raise ValueError('stereo profile, orientation or held-out validation mismatch')
            mapper = StereoMapper(data)
            self.mapper = mapper
            self.calibration = data
            self.matrix = np.eye(3)  # compatibility flag for the compositor
            self.stereo_stamp = stamp
            self.stereo_profile = profile
            self.region_tracker = EventRegionTracker()
            self.blobs = DvsBlobTracker()
            self.activity_pilot.reset()
            self.blob_acc.fill(0)
            self.blob_pending = 0
            self.event_trace.clear()
            self.last_ov_anchor_at = None
            self.last_roi_shift.fill(0)
            self.detector = BurstDetector()
            self.rois = None
            self.history.clear()
            self.status = 'WAITING FOR FACE'
            print('FUSION stereo calibration loaded; held-out DVS half-res RMS '
                  +str([round(x['rms_px'],2) for x in data['held_out']]),flush=True)
        except (ValueError, KeyError, TypeError) as error:
            self.mapper = None
            self.matrix = None
            self.stereo_stamp = stamp
            self.stereo_profile = profile
            self.suppress('CALIBRATION INVALID',drop_geometry=True)
            print('FUSION stereo calibration rejected: '+str(error),flush=True)

    def landmarks(self, tracker, now):
        if self.mapper is None:
            if self.stereo_file_seen:
                self.suppress('CALIBRATION INVALID',drop_geometry=True)
                return
            return super().landmarks(tracker, now)
        if (tracker.points is None or tracker.points.shape != (98,2)
                or not np.isfinite(tracker.points).all()
                or now-tracker.anchor_at > .9):
            if not self.region_tracker.ready or now-self.region_tracker.anchor_at > 1.5:
                self.suppress('WAITING FOR FACE',drop_geometry=True)
            return
        if (self.last_ov_anchor_at == tracker.anchor_at
                and self.region_tracker.ready):
            return
        points = tracker.points.copy()
        self.part_states.anchor(points, tracker.anchor_at)
        eye_a = points[60:68].mean(axis=0)
        eye_b = points[68:76].mean(axis=0)
        eye_distance = float(np.linalg.norm(eye_a-eye_b))
        if eye_distance < 10:
            return
        # The 63 mm inter-pupillary prior is approximate. It chooses a point
        # along an epipolar line; DVS events continue tracking between anchors.
        self.depth_mm = float(self.mapper.rgb_k[0,0]*63/eye_distance)
        if not 400 <= self.depth_mm <= 850:
            self.suppress('OUTSIDE CALIBRATED DEPTH',drop_geometry=True)
            self.region_tracker.ready = False
            return
        self.current_center = (eye_a+eye_b)/2
        regions = []
        for first,end,padding in ((60,68,4),(68,76,4),(76,96,5)):
            p = points[first:end]
            lo,hi = p.min(axis=0)-padding,p.max(axis=0)+padding
            regions.append(np.array([lo,[hi[0],lo[1]],hi,[lo[0],hi[1]]]))
        face = points[:33]
        lo,hi = face.min(axis=0),face.max(axis=0)
        face_rect = np.array([lo,[hi[0],lo[1]],hi,[lo[0],hi[1]]])
        try:
            nose = points[51:60]
            nlo,nhi = nose.min(axis=0)-5,nose.max(axis=0)+5
            nose_rect=np.array([nlo,[nhi[0],nlo[1]],nhi,[nlo[0],nhi[1]]])
            nose_poly=self.mapper.project(nose_rect,self.depth_mm)
            nose_mask=polygon_mask(nose_poly)
            polygons = [self.mapper.project(p,self.depth_mm) for p in regions]
            tight = []
            for first,end in ((60,68),(68,76),(88,96)):
                p = points[first:end]
                a,b = p.min(0)-1,p.max(0)+1
                box = np.array([a,[b[0],a[1]],b,[a[0],b[1]]])
                tight.append(polygon_mask(self.mapper.project(box,self.depth_mm)))
            fine_sizes = np.array([mask.sum() for mask in tight])
            if np.any(fine_sizes<2):
                self.fine_indices = None
            else:
                self.fine_indices = [np.nonzero(mask) for mask in tight]
                self.fine_sizes = fine_sizes
            face_poly = self.mapper.project(face_rect,self.depth_mm)
            masks = [polygon_mask(p) for p in polygons]
            reference = polygon_mask(face_poly)
            for mask in masks:
                reference &= ~mask
            if getattr(self,'low_latency',False):reference &= ~nose_mask
            sizes = np.array([np.count_nonzero(m) for m in (*masks,reference)])
            if (np.any(sizes[:3]<4) or sizes[3]<10
                    or not np.all((np.asarray(polygons)>=-12)
                                  & (np.asarray(polygons)<=[972,732]))):
                raise ValueError('face outside shared camera view')
            areas = sizes*(36*.02)
            indices = [np.nonzero(m) for m in (*masks,reference)]
            self.rois = (now,regions,polygons,masks,reference,True,areas,indices)
            self.rgb_anchor_regions = [p.copy() for p in regions]
            self.event_anchor_polygons = [p.copy() for p in polygons]
            self.face_reference_mask = polygon_mask(face_poly)
            if getattr(self,'low_latency',False):
                self.face_reference_mask &= ~nose_mask
                self.nose_indices=np.nonzero(nose_mask)
                self.nose_area=max(1,int(nose_mask.sum()))*36*.02
                self.nose_region_rgb=nose_rect.copy()
                if not hasattr(self,'nose_detector'):
                    self.nose_detector=BurstDetector(1);self.nose_urgent_until=0.
            self.region_tracker.anchor(polygons,now)
            self.last_roi_shift.fill(0)
            self.blobs.anchor(dict(zip(DvsBlobTracker.LABELS,
                                       [polygons[0],polygons[1],polygons[2],nose_poly])),now)
            self.last_ov_anchor_at = tracker.anchor_at
            self.status = 'DVS TRACKING'
        except ValueError:
            self.suppress('OUTSIDE SHARED VIEW',drop_geometry=True)
            self.region_tracker.ready = False

    def poll(self, now):
        self.reload(now)
        if self.mapper is None:
            if not self.stereo_file_seen:
                return super().poll(now)
            # Keep draining live DVS even before RGB metadata/calibration is
            # ready. Region analysis remains suppressed until geometry exists.
        if self.rois is not None and now-self.region_tracker.anchor_at > 1.5:
            self.suppress('WAITING FOR FACE',drop_geometry=True)
            self.region_tracker.ready = False
        for _ in range(self.max_bins_per_poll):
            result = self.lib.dvs_act_bin(ctypes.byref(self.state),self.acc.ctypes.data)
            if result == 0:
                break
            if result != 1:
                self.region_tracker.ready = False
                self.blob_acc.fill(0)
                self.blob_pending = 0
                self.suppress('DVS RESET',drop_geometry=True)
                continue
            observer = getattr(self, 'bin_observer', None)
            if observer is not None:
                observer(self.state, self.acc, now, self.flipped)
            counts = self.lib.dvs_prepared_counts() if hasattr(self.lib,'dvs_prepared_counts') else self.acc.sum(axis=0,dtype=np.uint64)
            self.bins += 1
            self.events += int(counts.sum())
            self.last_event_at = now
            self.clock_age_ms = (now-self.bin_time())*1000
            if self.flipped:
                counts = counts[::-1]
            if self.global_blob_tracking:
                self.blob_acc += self.acc[:,::-1,:] if self.flipped else self.acc
                self.blob_pending += 1
                if self.blob_pending == 2:
                    self.blobs.step(self.blob_acc,now)
                    self.blob_acc.fill(0)
                    self.blob_pending = 0
            if self.rois is None or not self.region_tracker.ready:
                self.activity_pilot.reset()
                self._trace_bin(now,False)
                continue
            # The reconstructed clock is diagnostic only: healthy live bins
            # have reached -200 ms while their receiver arrival is current.
            # The DVS stream itself supplies fresh 20 ms bins, and no RGB
            # exposure synchronization is claimed here.
            _,_,_,masks,reference,_,areas,indices = self.rois
            totals = np.array([int(counts[index].sum()) for index in indices[:3]])
            self.rates = totals/areas[:3]
            reference_rate = float(counts[indices[3]].sum())/areas[3]
            self.active,self.global_activity = self.detector.step(
                self.rates,totals,reference_rate,now,True)
            if getattr(self,'low_latency',False):
                if not hasattr(self,'urgent_until'):self.urgent_until=np.zeros(3)
                strong=(self.rates>self.detector.threshold*2)&(totals>=120)
                if self.detector.valid and not self.global_activity:self.urgent_until[strong]=now+.08
                else:self.urgent_until.fill(0)
                if hasattr(self,'nose_detector'):
                    nose_total=int(counts[self.nose_indices].sum())
                    nose_rate=np.array([nose_total/self.nose_area])
                    self.nose_detector.step(nose_rate,np.array([nose_total]),reference_rate,now,not self.global_activity)
                    if self.nose_detector.valid and not self.global_activity:
                        if nose_total>=120 and nose_rate[0]>self.nose_detector.threshold[0]*2:self.nose_urgent_until=now+.08
                    else:self.nose_urgent_until=0.
            self.activity_pilot.step(
                self.rates,self.detector.mean,
                self.detector.valid and not self.global_activity)
            if self.fine_indices is not None:
                # Normalize mask area: an opening mouth must not look active
                # merely because its ROI now contains more sensor cells.
                fine_counts = [float(counts[index].sum())*12/size
                               for index,size in zip(self.fine_indices,self.fine_sizes)]
                self.fine_motion.step(fine_counts, not self.global_activity)
            self.region_tracker.step(counts,now,self.global_activity)
            self.tracked_bins += 1
            self._follow_events(now)
            confirmed = self.detector.hits >= 2
            starts = confirmed & (now >= self.count_after)
            self.count_after[confirmed] = now+.25
            self.bursts_by_region += starts
            self.alerts += int(starts.sum())
            self.display_ratios[:] = np.where(self.active,self.detector.peak,self.detector.ratios)
            np.maximum(self.peak_ratios,self.detector.ratios,out=self.peak_ratios)
            self.status = ('GLOBAL ACTIVITY - SUPPRESSED' if self.global_activity
                           else 'BASELINE WARMUP' if not self.detector.valid
                           else 'DVS TRACKING')
            self._trace_bin(now,True)
        if now-self.last_event_at > .2:
            self.suppress('NO RECENT DVS EVENTS')
        if now >= self.next_status:
            self.next_status = now+.5
            payload = dict(status=self.status,bins=self.bins,events=self.events,
                           tracked_bins=self.tracked_bins,bursts=self.alerts,
                           active=self.active.tolist(),display_ratios=self.display_ratios.tolist(),
                           event_displacement_px=self.region_tracker.displacement.tolist(),
                           event_velocity_px_s=self.region_tracker.velocity.tolist(),
                           common_event_velocity_px_s=self.region_tracker.common_velocity.tolist(),
                           relative_event_velocity_px_s=self.region_tracker.relative_velocity.tolist(),
                           common_event_velocity_valid=self.region_tracker.common_valid,
                           global_blob_count=len(self.blobs.tracks),
                           named_blob_tracks={name:dict(
                               center_dvs_px=(item['center']*6).round(1).tolist(),
                               velocity_dvs_px_s=(item['velocity']*6).round(1).tolist(),
                               activity=float(item['mass']))
                               for name,item in self.blobs.labeled(now).items()},
                           pilot_eye_region_activity=self.activity_pilot.eye,
                           pilot_mouth_region_activity=self.activity_pilot.mouth,
                           pilot_activity_is_diagnosis=False,
                           fine_region_change=self.fine_motion.active.tolist(),
                           fine_region_ratios=self.fine_motion.ratios.tolist(),
                           part_open_closed=self.part_states.states,
                           part_aperture_ratios=self.part_states.apertures.tolist(),
                           part_state_source='RGB landmark aperture; DVS indicates local change only',
                           depth_estimate_mm=self.depth_mm,clock_age_ms=self.clock_age_ms,
                           clock_age_source=getattr(self,'clock_age_source','decoder-derived clock, diagnostic only'),
                           rgb_exposure_synchronized=False,updated_monotonic=now)
            self.publish('fusion-status.json',json.dumps(payload,allow_nan=False).encode())
            self.peak_ratios.fill(0)
        if now-self.stats_at >= 5:
            elapsed=now-self.stats_at
            print(f'FUSION stereo {self.status}; {self.tracked_bins} tracked bins; '
                  f'events {self.events}; bursts {self.alerts}; '
                  f'depth {self.depth_mm}; event velocity '
                  f'{np.round(self.region_tracker.velocity,1).tolist()}',flush=True)
            self.stats_at=now

    def _trace_bin(self,now,valid):
        names=self.blobs.labeled(now)
        mask=0
        centers=[]
        for i,name in enumerate(DvsBlobTracker.LABELS):
            if name in names:
                mask|=1<<i
                centers.extend(names[name]['center']*6)
            else:
                centers.extend((0.,0.))
        rates=self.rates if valid else np.zeros(3)
        active=self.active.astype(int) if valid else np.zeros(3,int)
        common=self.region_tracker.common_velocity if valid else np.zeros(2)
        age=now-self.last_ov_anchor_at if self.last_ov_anchor_at is not None else -1
        self.event_trace.append((now,*rates,*active,*common,
                                 int(self.blobs.global_activity),len(self.blobs.tracks),
                                 mask,*centers,age,
                                 int(self.activity_pilot.eye),
                                 int(self.activity_pilot.mouth)))

    def _follow_events(self, now):
        """Move the next bin's ROIs using DVS measurements, without OV inference."""
        if self.event_anchor_polygons is None or self.rois is None:
            return
        shift = self.region_tracker.displacement.copy()
        # ROIs are 6-pixel DVS cells. Rebuilding four full masks for every
        # 20 ms bin starves the HDMI loop. A sub-half-cell motion keeps the
        # existing mask; the event tracker still follows every bin.
        if np.max(np.abs(shift-self.last_roi_shift)) < 3:
            return
        polygons = [p+shift[i] for i,p in enumerate(self.event_anchor_polygons)]
        masks = [polygon_mask(p) for p in polygons]
        reference = self.face_reference_mask.copy()
        for mask in masks:
            reference &= ~mask
        sizes = np.array([np.count_nonzero(m) for m in (*masks,reference)])
        if (np.any(sizes[:3]<4) or sizes[3]<10):
            return
        # RGB and DVS projections have different focal lengths. This small
        # translation is display only; the next OV anchor replaces it.
        rgb = [p+shift[i]*.45 for i,p in enumerate(self.rgb_anchor_regions)]
        areas = sizes*(36*.02)
        indices = [np.nonzero(m) for m in (*masks,reference)]
        self.rois = (now,rgb,polygons,masks,reference,True,areas,indices)
        self.last_roi_shift[:] = shift

"""Single-owner DVS analysis worker with immutable display publications.

Only this worker calls the fusion engine and evidence recorder. The RGB/HDMI
thread submits its latest frame/anchor and reads the latest published view;
it never waits for a batch of event analysis. Queues hold at most one item.
"""
import threading
import types
import time
from collections import deque


def fusion_display_view(engine, published_at):
    def vector(value):
        return None if value is None else np.asarray(value).copy()
    rois = engine.rois
    if rois is not None:
        rois = (rois[0], [np.asarray(p).copy() for p in rois[1]], *rois[2:])
    tracker = engine.region_tracker
    return types.SimpleNamespace(
        status=engine.status, rois=rois, active=engine.active.copy(),
        display_ratios=engine.display_ratios.copy(), calibration=engine.calibration,
        current_center=vector(engine.current_center),
        region_tracker=types.SimpleNamespace(ready=tracker.ready, velocity=tracker.velocity.copy()),
        fine_motion=types.SimpleNamespace(active=engine.fine_motion.active.copy(),
                                          ratios=engine.fine_motion.ratios.copy()),
        part_states=types.SimpleNamespace(states=tuple(engine.part_states.states)),
        published_monotonic=published_at, bins=engine.bins, events=engine.events)


class FusionWorker:
    def __init__(self, engine, evidence, poll_interval=.004):
        self.engine, self.evidence = engine, evidence
        # Named local regions are the deadline-critical path. A whole-frame
        # connected-component search is optional and remains in legacy mode.
        engine.global_blob_tracking = False
        engine.max_bins_per_poll = 4
        self.poll_interval = poll_interval
        self.stopping = threading.Event()
        self.thread = None
        self.error = None
        self._frame = None
        self._config = None
        self._snapshot = None
        self._snapshot_pending = False
        self._seen_config = None
        self.view = fusion_display_view(engine, time.monotonic())
        self.poll_times = deque(maxlen=2000)
        self.batch_sizes = deque(maxlen=2000)

    def configure(self, metadata, flipped):
        self._config = (dict(metadata), bool(flipped))

    def submit_frame(self, sequence, bgr, points, anchor_at):
        # BGR is the compositor's immutable copy of this frame. Old references
        # remain alive while the worker encodes them; no shared buffer is reused.
        self._frame = (sequence, bgr, None if points is None else points.copy(), anchor_at)

    def request_snapshot(self, bgr, points, screen):
        if bgr is None or self._snapshot_pending:
            return
        if not (self.engine.directory/'frames/fusion-snapshot.request').exists():
            return
        self._snapshot_pending = True
        self._snapshot = (bgr, None if points is None else points.copy(), screen.copy())

    def start(self):
        self.thread = threading.Thread(target=self._run, name='dvs-fusion', daemon=True)
        self.thread.start()

    def close(self):
        self.stopping.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join()

    def _run(self):
        engine = self.engine
        stats_at = time.monotonic()
        previous_frame = None
        previous_anchor = None
        last_publication = 0.0
        try:
            while not self.stopping.is_set():
                started = time.monotonic()
                config = self._config
                if config is not None and config is not self._seen_config:
                    metadata, flipped = config
                    engine.rgb_profile = metadata['profile']
                    engine.source_metadata = metadata
                    engine.flipped = flipped
                    engine.config_stamp = None
                    engine.checked = 0
                    engine.matrix = None
                    engine.suppress('CALIBRATION REQUIRED', drop_geometry=True)
                    self._seen_config = config
                    previous_anchor = None
                frame = self._frame
                if frame is not None and frame is not previous_frame:
                    sequence, bgr, points, anchor_at = frame
                    if points is not None and anchor_at != previous_anchor:
                        engine.landmarks(types.SimpleNamespace(points=points, anchor_at=anchor_at), started)
                        previous_anchor = anchor_at
                    previous_frame = frame
                face_ready = (frame is not None and frame[2] is not None
                              and started-frame[3] < 1.5)
                self.evidence.poll(started, face_ready)
                before = engine.bins
                engine.poll(started)
                ended = time.monotonic()
                batch = engine.bins-before
                if batch:
                    self.poll_times.append((ended-started)*1000)
                    self.batch_sizes.append(batch)
                if frame is not None and self.evidence.started is not None:
                    self.evidence.on_frame(frame[0], frame[1], ended, frame[2], frame[3])
                if batch or ended-last_publication >= .02:
                    self.view = fusion_display_view(engine, time.monotonic())
                    last_publication = ended
                snapshot = self._snapshot
                if snapshot is not None:
                    self._snapshot = None
                    bgr, points, screen = snapshot
                    engine.snapshot(bgr, types.SimpleNamespace(points=points), time.monotonic(), screen)
                    self._snapshot_pending = False
                if ended-stats_at >= 5:
                    if self.poll_times:
                        print('DVS WORKER batches=%d bins=%d poll_p50=%.2fms poll_p95=%.2fms batch_p50=%.1f batch_max=%d' % (
                            len(self.poll_times),sum(self.batch_sizes),np.median(self.poll_times),
                            np.percentile(self.poll_times,95),np.median(self.batch_sizes),max(self.batch_sizes)),flush=True)
                    stats_at = ended
                self.stopping.wait(max(0,self.poll_interval-(time.monotonic()-started)))
        except Exception as error:
            self.error = error
            import traceback
            traceback.print_exc()
        finally:
            self.evidence.finish()

"""DVS receiver and analysis process connected by a bounded shared-memory ring.

The native library remains in the capture process. Only decoded bin arrays
cross the ring; no native pointers or camera handles cross processes.
"""
import ctypes
import fcntl
import json
import mmap
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
import types


class DvsBinRing:
    HEADER = struct.Struct('<QQQQ')  # write, read, overwritten bins, resets
    STAMP = struct.Struct('<d')
    CAPACITY = 64
    DATA_BYTES = 2*120*160*4
    STATE_BYTES = ctypes.sizeof(EventBin)
    SLOT_BYTES = STAMP.size+STATE_BYTES+DATA_BYTES
    SIZE = 64+CAPACITY*SLOT_BYTES

    def __init__(self,path,create=False):
        self.path=Path(path)
        self.fd=os.open(path,os.O_RDWR | (os.O_CREAT|os.O_EXCL if create else 0),0o600)
        if create:os.ftruncate(self.fd,self.SIZE)
        if os.fstat(self.fd).st_size!=self.SIZE:raise ValueError('Invalid DVS bin ring size')
        self.memory=mmap.mmap(self.fd,self.SIZE)
        self.observed_at=0.
        self.last_reset=0
        self.last_dropped=0

    def push(self,state,counts,observed_at):
        fcntl.flock(self.fd,fcntl.LOCK_EX)
        try:
            write,read,dropped,resets=self.HEADER.unpack_from(self.memory)
            if write-read>=self.CAPACITY:
                read+=1;dropped+=1
            offset=64+(write%self.CAPACITY)*self.SLOT_BYTES
            self.STAMP.pack_into(self.memory,offset,observed_at)
            offset+=self.STAMP.size
            self.memory[offset:offset+self.STATE_BYTES]=bytes(state)
            offset+=self.STATE_BYTES
            self.memory[offset:offset+self.DATA_BYTES]=counts.tobytes()
            self.HEADER.pack_into(self.memory,0,write+1,read,dropped,resets)
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)

    def reset(self):
        fcntl.flock(self.fd,fcntl.LOCK_EX)
        try:
            write,_,dropped,resets=self.HEADER.unpack_from(self.memory)
            self.HEADER.pack_into(self.memory,0,write,write,dropped,resets+1)
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)

    def pop(self,state_pointer,address):
        fcntl.flock(self.fd,fcntl.LOCK_EX)
        try:
            write,read,dropped,resets=self.HEADER.unpack_from(self.memory)
            if dropped!=self.last_dropped or resets!=self.last_reset:
                self.last_dropped,self.last_reset=dropped,resets
                return 2
            if read==write:return 0
            offset=64+(read%self.CAPACITY)*self.SLOT_BYTES
            self.observed_at=self.STAMP.unpack_from(self.memory,offset)[0]
            offset+=self.STAMP.size
            ctypes.memmove(state_pointer,self.memory[offset:offset+self.STATE_BYTES],self.STATE_BYTES)
            offset+=self.STATE_BYTES
            ctypes.memmove(address,self.memory[offset:offset+self.DATA_BYTES],self.DATA_BYTES)
            self.HEADER.pack_into(self.memory,0,write,read+1,dropped,resets)
            return 1
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)

    def counters(self):
        fcntl.flock(self.fd,fcntl.LOCK_SH)
        try:return self.HEADER.unpack_from(self.memory)
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)

    def close(self):self.memory.close();os.close(self.fd)


def process_atomic(frames,name,data):
    temporary=frames/(name+'.next')
    temporary.write_bytes(data)
    os.chown(temporary,-1,frames.stat().st_gid)
    os.chmod(temporary,0o640)
    temporary.replace(frames/name)


def process_ui_payload(engine,observed):
    rois=engine.rois
    cal=engine.calibration or {}
    urgent=getattr(engine,'urgent_until',np.zeros(3))>time.monotonic()
    if engine.rois is None or engine.status not in ('DVS TRACKING','LOCAL EVENT BURSTS') or not 0<=time.monotonic()-observed<=.12:urgent=np.zeros(3,bool)
    nose=None
    if hasattr(engine,'nose_detector') and engine.rois is not None and engine.status=='DVS TRACKING' and 0<=time.monotonic()-observed<=.12 and time.monotonic()-engine.last_ov_anchor_at<=.9:
        nose=dict(polygon=engine.nose_region_rgb.tolist(),active=bool(engine.nose_detector.until[0]>time.monotonic() or engine.nose_urgent_until>time.monotonic()),candidate=bool(engine.nose_urgent_until>time.monotonic()),ratio=float(engine.nose_detector.ratios[0]))
    return dict(status=engine.status,urgent_candidate=urgent.tolist(),confirmed_active=engine.active.tolist(),nose=nose,
        rois=None if rois is None else [float(rois[0]),[p.tolist() for p in rois[1]],None,None,None,bool(rois[5])],
        active=(engine.active|urgent).tolist(),display_ratios=engine.display_ratios.tolist(),
        calibration={key:cal[key] for key in ('face_eye_center_rgb','face_eye_distance_rgb') if key in cal},
        current_center=None if engine.current_center is None else np.asarray(engine.current_center).tolist(),
        tracker_ready=engine.region_tracker.ready,velocity=engine.region_tracker.velocity.tolist(),
        fine_active=engine.fine_motion.active.tolist(),fine_ratios=engine.fine_motion.ratios.tolist(),
        part_states=list(engine.part_states.states),published_monotonic=time.monotonic(),
        observed_monotonic=observed,bins=engine.bins,events=engine.events)


def process_ui_view(data):
    rois=data['rois']
    if rois is not None:rois=(rois[0],[np.asarray(p) for p in rois[1]],*rois[2:])
    return types.SimpleNamespace(status=data['status'],rois=rois,active=np.asarray(data['active']),nose=data.get('nose'),urgent_candidate=data.get('urgent_candidate'),
        display_ratios=np.asarray(data['display_ratios']),calibration=data['calibration'],
        current_center=None if data['current_center'] is None else np.asarray(data['current_center']),
        region_tracker=types.SimpleNamespace(ready=data['tracker_ready'],velocity=np.asarray(data['velocity'])),
        fine_motion=types.SimpleNamespace(active=np.asarray(data['fine_active']),ratios=np.asarray(data['fine_ratios'])),
        part_states=types.SimpleNamespace(states=tuple(data['part_states'])),
        published_monotonic=data['published_monotonic'],observed_monotonic=data['observed_monotonic'],
        bins=data['bins'],events=data['events'])


def run_fusion_analysis(directory):
    frames=directory/'frames'
    if (frames/'onboard').exists():
        os.sched_setaffinity(0,{6})
        print('DVS ANALYSIS CPU [6]',flush=True)
    if (frames/'cpu-isolated').exists():
        os.sched_setaffinity(0,{min(os.sched_getaffinity(0))})
        print('DVS ANALYSIS CPU '+str(sorted(os.sched_getaffinity(0))),flush=True)
    ring=DvsBinRing(frames/'dvs-bins.map')
    source=ring
    if (frames/'dvs-fast').exists():
        kernels=enable_fast_dvs(os.environ.get('E850_DVS_FAST_LIBRARY','/home/ina/.e850-star/libdvs-fast.so'))
        source=ParallelDvsSource(ring,kernels,workers=2)
        source.start()
        global _DVS_FEATURE_POOL
        _DVS_FEATURE_POOL=None
        print('DVS FAST: 2 native CPU processes, ordered commit, queue capacity 4',flush=True)
    class Method:
        def __init__(self,fn):self.fn=fn
        def __call__(self,*args):return self.fn(*args)
    proxy=types.SimpleNamespace(dvs_act_bin=Method(source.pop),dvs_surface=Method(lambda *a:0))
    if source is not ring:proxy.dvs_prepared_counts=lambda:source.prepared
    engine=StereoEventFusion(proxy,directory,True,(640,480),OV_PROFILE)
    engine.low_latency=source is not ring
    calibration=frames/'analysis-calibration.json'
    if calibration.exists():engine.stereo_config=calibration
    engine.global_blob_tracking=False;engine.max_bins_per_poll=1 if source is not ring else 2
    engine.bin_time=lambda:source.observed_at
    engine.clock_age_source='native bin observation to analysis poll, host monotonic clock'
    stamps={};stats_at=time.monotonic();last_ui=0.;work=[];last_anchor=None
    try:
        while not (frames/'analysis-stop').exists():
            started=time.monotonic()
            for name in ('analysis-config.json','analysis-anchor.json'):
                path=frames/name
                try:
                    stamp=path.stat().st_mtime_ns
                    if stamps.get(name)==stamp:continue
                    value=json.loads(path.read_text());stamps[name]=stamp
                except FileNotFoundError:continue
                if name=='analysis-config.json':
                    engine.rgb_profile=value['metadata']['profile']
                    engine.source_metadata=value['metadata'];engine.flipped=value['flipped']
                    engine.suppress('CALIBRATION REQUIRED',drop_geometry=True)
                    engine.reload(started)
                    last_anchor=None
                elif value['anchor_at']!=last_anchor:
                    engine.landmarks(types.SimpleNamespace(points=np.asarray(value['points']),
                        anchor_at=value['anchor_at']),started)
                    last_anchor=value['anchor_at']
            before=engine.bins;engine.poll(started);ended=time.monotonic()
            if engine.bins!=before or ended-last_ui>.1:
                process_atomic(frames,'analysis-ui.json',json.dumps(process_ui_payload(engine,source.observed_at)).encode())
                last_ui=ended
            if engine.bins!=before:
                work.append((ended-started)*1000)
            if (frames/'analysis-trace.request').exists():
                import io
                output=io.BytesIO();np.savez(output,trace=np.asarray(engine.event_trace,dtype=np.float32).reshape(-1,23))
                process_atomic(frames,'analysis-trace.npz',output.getvalue())
                (frames/'analysis-trace.request').unlink(missing_ok=True)
            if ended-stats_at>=5:
                if work:
                    print('DVS PROCESS bins=%d poll_p50=%.2fms poll_p95=%.2fms queued=%d overwritten=%d' % (
                        engine.bins,np.median(work),np.percentile(work,95),ring.counters()[0]-ring.counters()[1],ring.counters()[2]),flush=True)
                if source is not ring:
                    print('DVS PARALLEL prepared=%d committed=%d pending=%d high_water=%d workers=%d'%(source.submitted,source.committed,source.submitted-source.committed,source.high_water,len(source.worker_ids)),flush=True)
                work=[];stats_at=ended
            time.sleep(max(0,.002-(time.monotonic()-started)))
    finally:
        if source is not ring:
            source.close();_DVS_FEATURE_POOL=None
        ring.close()


class FusionProcess:
    def __init__(self,engine,evidence,program=None):
        self.engine,self.evidence=engine,evidence
        self.frames=engine.directory/'frames'
        self.ring=DvsBinRing(self.frames/'dvs-bins.map',create=True)
        self.stopping=threading.Event();self.process=None;self.thread=None
        self._frame=None;self._snapshot=None;self._seen_anchor=None
        self._view=fusion_display_view(engine,time.monotonic());self._view_stamp=None
        self._error=None;self._closed=False
        self.program=program or '/home/ina/.e850-dual/dual-hdmi.py'

    @property
    def error(self):
        if self._error is not None:return self._error
        if self.process is not None and not self._closed and self.process.poll() is not None:
            return RuntimeError(f'DVS analysis process exited {self.process.returncode}')
        return None

    @property
    def view(self):
        path=self.frames/'analysis-ui.json'
        try:
            stamp=path.stat().st_mtime_ns
            if stamp!=self._view_stamp:
                self._view=process_ui_view(json.loads(path.read_text()));self._view_stamp=stamp
        except FileNotFoundError:pass
        return self._view

    def configure(self,metadata,flipped):
        self.engine.flipped=flipped
        process_atomic(self.frames,'analysis-config.json',json.dumps(dict(metadata=metadata,flipped=flipped)).encode())
        self._seen_anchor=None

    def submit_frame(self,sequence,bgr,points,anchor_at):
        self._frame=(sequence,bgr,None if points is None else points.copy(),anchor_at)
        if points is not None and anchor_at!=self._seen_anchor:
            process_atomic(self.frames,'analysis-anchor.json',json.dumps(dict(points=points.tolist(),anchor_at=anchor_at)).encode())
            self._seen_anchor=anchor_at

    def request_snapshot(self,bgr,points,screen):
        if bgr is None or self._snapshot is not None or not (self.frames/'fusion-snapshot.request').exists():return
        snapshot=(bgr,None if points is None else points.copy(),screen.copy())
        (self.frames/'analysis-trace.request').touch()
        self._snapshot=snapshot

    def start(self):
        (self.frames/'analysis-stop').unlink(missing_ok=True)
        log=open(self.engine.directory/'display.log','ab',buffering=0)
        try:
            self.process=subprocess.Popen([sys.executable,'-B',str(self.program),
                'analysis',str(self.engine.directory)],stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1'))
        finally:log.close()
        self.thread=threading.Thread(target=self._receive,name='dvs-native-receiver',daemon=True)
        self.thread.start()

    def _receive(self):
        state=EventBin(cur=2**64-1,step=20000,gap=3000000)
        counts=np.zeros((2,120,160),np.uint32);stats=time.monotonic()
        try:
            while not self.stopping.is_set():
                now=time.monotonic();frame=self._frame
                self.evidence.poll(now,frame is not None and frame[2] is not None and now-frame[3]<1.5)
                result=self.engine.lib.dvs_act_bin(ctypes.byref(state),counts.ctypes.data)
                if result==1:
                    self.ring.push(state,counts,time.monotonic())
                    self.evidence.on_bin(state,counts,now,self.engine.flipped)
                elif result!=0:self.ring.reset()
                if frame is not None and self.evidence.started is not None:
                    self.evidence.on_frame(frame[0],frame[1],now,frame[2],frame[3])
                snapshot=self._snapshot
                if snapshot is not None and not (self.frames/'analysis-trace.request').exists():
                    with np.load(self.frames/'analysis-trace.npz') as data:
                        self.engine.event_trace=deque(data['trace'].copy(),maxlen=3000)
                    view=self.view
                    for key in ('status','display_ratios'):setattr(self.engine,key,getattr(view,key))
                    config=json.loads((self.frames/'analysis-config.json').read_text())
                    self.engine.rgb_profile=config['metadata']['profile'];self.engine.source_metadata=config['metadata']
                    self.engine.flipped=config['flipped']
                    self.engine.snapshot(snapshot[0],types.SimpleNamespace(points=snapshot[1]),time.monotonic(),snapshot[2])
                    self._snapshot=None
                if now-stats>=5:
                    write,read,dropped,resets=self.ring.counters()
                    print(f'DVS RECEIVER bins={write} queued={write-read} overwritten={dropped} resets={resets}',flush=True)
                    stats=now
                if result==0:self.stopping.wait(.002)
        except Exception as error:
            self._error=error
            import traceback;traceback.print_exc()
        finally:self.evidence.finish()

    def close(self):
        if self._closed:return
        self._closed=True;self.stopping.set()
        if self.thread:self.thread.join()
        (self.frames/'analysis-stop').touch()
        if self.process:
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:self.process.kill();self.process.wait()
        self.ring.close()
        (self.frames/'dvs-bins.map').unlink(missing_ok=True)

"""Two frame-preparation CPU processes, fixed shared slots and ordered commit.

Only a four-frame lookahead is allowed. Pixels never cross pickle/pipe queues.
The ordered owner keeps temporal tracking state and consumes each raw bin once.
"""
import multiprocessing

class PreparedDvsRing:
    HEADER=64
    STAMP=struct.Struct('<QQQ')  # absolute sequence + 1, overwrite generation, reset generation
    SLOT=STAMP.size+120*160*8
    SIZE=HEADER+DvsBinRing.CAPACITY*SLOT
    def __init__(self,path,create=False):
        self.fd=os.open(path,os.O_RDWR|(os.O_CREAT|os.O_EXCL if create else 0),0o600)
        if create:os.ftruncate(self.fd,self.SIZE)
        if os.fstat(self.fd).st_size!=self.SIZE:raise ValueError('Prepared DVS ring size')
        self.memory=mmap.mmap(self.fd,self.SIZE)
    def close(self):self.memory.close();os.close(self.fd)


def run_dvs_preparer(input_path,output_path,stop_path,kernel_path,lane,workers,delay_first):
    if (Path(input_path).parent/'onboard').exists():
        os.sched_setaffinity(0,{2+lane})
    raw=DvsBinRing(input_path);ready=PreparedDvsRing(output_path)
    kernel=FastDvsKernels(kernel_path);next_sequence=lane;generation=None;produced=0
    try:
        while not Path(stop_path).exists():
            packet=None
            fcntl.flock(raw.fd,fcntl.LOCK_SH)
            try:
                write,read,dropped,resets=raw.HEADER.unpack_from(raw.memory)
                if generation!=(dropped,resets) or next_sequence<read:
                    next_sequence=read+(lane-read)%workers;generation=(dropped,resets)
                if next_sequence<min(write,read+4):
                    offset=64+(next_sequence%raw.CAPACITY)*raw.SLOT_BYTES+raw.STAMP.size+raw.STATE_BYTES
                    packet=np.frombuffer(raw.memory,'<u4',2*120*160,offset).reshape(2,120,160).copy()
            finally:fcntl.flock(raw.fd,fcntl.LOCK_UN)
            if packet is None:time.sleep(.001);continue
            if delay_first and packet[0,0,0]==1:time.sleep(delay_first)
            counts=kernel.sum(packet)
            offset=ready.HEADER+(next_sequence%raw.CAPACITY)*ready.SLOT
            fcntl.flock(ready.fd,fcntl.LOCK_EX)
            try:
                start=offset+ready.STAMP.size
                ready.memory[start:start+counts.nbytes]=counts.tobytes()
                ready.STAMP.pack_into(ready.memory,offset,next_sequence+1,dropped,resets)
                produced+=1;struct.pack_into('<Q',ready.memory,lane*8,produced)
            finally:fcntl.flock(ready.fd,fcntl.LOCK_UN)
            next_sequence+=workers
    finally:ready.close();raw.close()


class ParallelDvsSource:
    def __init__(self,ring,kernels,workers=2,delay_first=0.):
        if workers!=2:raise ValueError('This pipeline uses exactly two CPU preparers')
        self.input=ring;self.path=ring.path;self.kernel_path=kernels.path
        self.output_path=Path(str(ring.path)+'.prepared')
        self.stop_path=Path(str(ring.path)+'.prepare-stop');self.stop_path.unlink(missing_ok=True)
        self.ready=PreparedDvsRing(self.output_path,True)
        self.workers=[];self.worker_ids=set();self.delay_first=delay_first
        self.observed_at=0.;self.prepared=None;self.committed=0;self.high_water=0
        self.last_generation=(0,0)

    @property
    def submitted(self):
        fcntl.flock(self.ready.fd,fcntl.LOCK_SH)
        try:return sum(struct.unpack_from('<QQ',self.ready.memory))
        finally:fcntl.flock(self.ready.fd,fcntl.LOCK_UN)

    def start(self):
        context=multiprocessing.get_context('fork')
        for lane in range(2):
            process=context.Process(target=run_dvs_preparer,args=(self.path,self.output_path,self.stop_path,self.kernel_path,lane,2,self.delay_first),name='dvs-frame-'+str(lane))
            process.start();self.workers.append(process);self.worker_ids.add(process.pid)

    def is_ready(self,sequence):
        fcntl.flock(self.ready.fd,fcntl.LOCK_SH)
        try:return self.ready.STAMP.unpack_from(self.ready.memory,self.ready.HEADER+(sequence%self.input.CAPACITY)*self.ready.SLOT)[0]==sequence+1
        finally:fcntl.flock(self.ready.fd,fcntl.LOCK_UN)

    def pop(self,state_pointer,address):
        for worker in self.workers:
            if worker.exitcode is not None:raise RuntimeError('DVS frame preparer exited: '+str(worker.exitcode))
        raw=self.input
        fcntl.flock(raw.fd,fcntl.LOCK_EX)
        try:
            write,read,dropped,resets=raw.HEADER.unpack_from(raw.memory)
            if self.last_generation!=(dropped,resets):
                self.last_generation=(dropped,resets);self.prepared=None;return 2
            if write==read:return 0
            self.high_water=max(self.high_water,min(4,write-read))
            offset=self.ready.HEADER+(read%raw.CAPACITY)*self.ready.SLOT
            fcntl.flock(self.ready.fd,fcntl.LOCK_SH)
            try:
                if self.ready.STAMP.unpack_from(self.ready.memory,offset)!=(read+1,dropped,resets):return 0
                self.prepared=np.frombuffer(self.ready.memory,'<u8',120*160,offset+self.ready.STAMP.size).reshape(120,160).copy()
            finally:fcntl.flock(self.ready.fd,fcntl.LOCK_UN)
            offset=64+(read%raw.CAPACITY)*raw.SLOT_BYTES
            self.observed_at=raw.STAMP.unpack_from(raw.memory,offset)[0];offset+=raw.STAMP.size
            ctypes.memmove(state_pointer,raw.memory[offset:offset+raw.STATE_BYTES],raw.STATE_BYTES)
            offset+=raw.STATE_BYTES
            ctypes.memmove(address,raw.memory[offset:offset+raw.DATA_BYTES],raw.DATA_BYTES)
            raw.HEADER.pack_into(raw.memory,0,write,read+1,dropped,resets)
            self.committed+=1;return 1
        finally:fcntl.flock(raw.fd,fcntl.LOCK_UN)

    def close(self):
        self.stop_path.touch()
        for worker in self.workers:
            worker.join(timeout=3)
            if worker.is_alive():worker.terminate();worker.join(timeout=2)
            if worker.is_alive():worker.kill();worker.join(timeout=2)
        self.ready.close();self.output_path.unlink(missing_ok=True)

# END EVENT FUSION


# BEGIN HDMI LAYOUT
"""Three 4:3 previews and one 4:3 activity view. No runtime graphics libraries."""
import time
import base64
import zlib
import numpy as np


_HUD_LABELS = {
    'raw': '01   OV5647  원본', 'of': '02   OpenFace  얼굴 추적',
    'dvs': '03   DVS  이벤트', 'result': '04   부위별 움직임',
    'legend': '상태: OV  변화량: DVS', 'burst': '국소 움직임 감지',
    'left': '화면 왼쪽 눈', 'right': '화면 오른쪽 눈', 'mouth': '입',
    'eye_open': '눈 뜸', 'eye_closed': '눈 감음',
    'mouth_open': '입 열림', 'mouth_closed': '입 닫힘',
    'part_unknown': '상태 확인 중',
    'LOCAL EVENT BURSTS': '측정 중',
    'DVS TRACKING': 'DVS 움직임 추적 중',
    'OUTSIDE SHARED VIEW': '두 카메라 공통 시야 밖',
    'OUTSIDE CALIBRATED DEPTH': '보정된 거리 범위 밖',
    'DVS RESET': 'DVS 신호 재연결 중',
    'BASELINE WARMUP': '기준값 측정 중',
    'CALIBRATION REQUIRED': '카메라 시점 보정 필요',
    'CALIBRATION INVALID': '보정값 확인 필요',
    'WAITING FOR FACE': '얼굴 대기 중',
    'KEEP CALIBRATED POSE': '두 눈을 노란 원에 맞춰 주세요',
    'HEAD MOTION - SUPPRESSED': '머리 움직임으로 측정 보류',
    'GLOBAL ACTIVITY - SUPPRESSED': '전체 화면 변화로 측정 보류',
    'EVENT CLOCK STALE': 'DVS 시간 확인 필요',
    'NO RECENT DVS EVENTS': 'DVS 수신 대기 중',
    'OV LOST': 'OV5647 수신 대기 중',
    'other': '측정 대기 중',
}
# Packed alpha masks for the captions above and the decimal counter. Regenerate
# with check-hdmi-layout.py --build-labels on Windows, never on the board.
_HUD_BITMAP = (
    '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'
    'fwjqDJCCAz28frb2/wEoVuhT'
)


class HdmiLayout:
    """The caller supplies mirrored OV pixels and the already flipped DVS view.

    All coordinates are expressed in the displayed, mirrored RGB image. Scale
    the entire 16:9 group uniformly and letterbox other monitor aspect ratios.
    """
    _INK = 0xff0b1927
    _WHITE = 0xfff6faff
    _TEAL = 0xff49f8df
    _WARN = 0xffffbe52
    _HOT = 0xffff7245

    def __init__(self, screen, native=None):
        unit = min(screen.shape[1] // 16, screen.shape[0] // 9)
        if unit < 1:
            raise ValueError('Invalid HDMI surface')
        w, h = 4*unit, 3*unit
        self.scale = unit / 120
        self._tags = {}
        self._glyphs = {}
        data = zlib.decompress(base64.b64decode(_HUD_BITMAP))
        # Width: 16 bits, height: 8 bits, quantized antialiasing: 4 bits/pixel.
        start = 0
        for key in [*_HUD_LABELS, *'0123456789.배+']:
            width = int.from_bytes(data[start:start+2], 'little')
            height = data[start+2]
            start += 3
            n = (width * height + 1) // 2
            packed = np.frombuffer(data, np.uint8, n, start)
            start += n
            coverage = np.column_stack((packed >> 4, packed & 15)).ravel()
            a = coverage[:height*width].reshape(height,width)
            nw, nh = self.px(width), self.px(height)
            self._glyphs[key] = a[np.arange(nh)[:,None]*height//nh,
                                  np.arange(nw)*width//nw]
        screen.fill(0xff03080e)
        y, x = (screen.shape[0]-3*h)//2, (screen.shape[1]-4*w)//2
        area = screen[y:y+3*h, x:x+4*w]
        self.previews = [area[i*h:(i+1)*h, :w] for i in range(3)]
        self.main = area[:, w:]
        # Cached separable resampling. Only write to framebuffer memory.
        self._raw = np.empty((480,640), np.uint32)
        self._small = np.empty((480,w), np.uint32)
        self._large = np.empty((480,3*w), np.uint32)
        self._sx = np.arange(w)*640//w
        self._sy = np.arange(h)*480//h
        self._lx = np.arange(3*w)*640//(3*w)
        self._ly = np.arange(3*h)*480//(3*h)
        self._dx = np.arange(w)*960//w
        self._dy = np.arange(h)*720//h
        self._back = np.full(self.main.shape, self._INK, np.uint32)
        self._rects = []
        self._blank = None
        self._last = None
        self.native=native
        if native is not None:
            import ctypes
            native.resize_xrgb.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_ssize_t,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_size_t,ctypes.c_uint32]
            native.resize_xrgb.restype=None

    def _resize(self, src, dst, alpha=0):
        self.native.resize_xrgb(src.ctypes.data,src.shape[1],src.shape[0],src.strides[0],dst.ctypes.data,dst.shape[1],dst.shape[0],dst.strides[0],alpha)

    def px(self, value):
        return max(1, round(value*self.scale))

    def _tag(self, key, accent, value=''):
        spec = (key, accent, value)
        if spec in self._tags:
            return self._tags[spec]
        glyph = self._glyphs[key]
        number = np.hstack([self._glyphs[c] for c in value]) if value else None
        pad = self.px(13)
        tw = glyph.shape[1] + pad*2
        if value:
            tw += number.shape[1] + pad
        th = glyph.shape[0] + self.px(16)
        result = np.full((th,tw), self._INK, np.uint32)
        result[:, :self.px(4)] = accent

        def stamp(mask, x, color):
            scale = np.arange(16, dtype=np.uint32)
            ramp = np.full(16, 0xff000000, np.uint32)
            for shift in (0,8,16):
                a, b = self._INK>>shift & 255, color>>shift & 255
                ramp |= ((a*(15-scale) + b*scale + 7)//15) << shift
            y = (th-mask.shape[0])//2
            result[y:y+mask.shape[0],x:x+mask.shape[1]] = ramp[mask]

        stamp(glyph, pad, self._WHITE)
        if value:
            stamp(number, glyph.shape[1]+pad*2, accent)
        if len(self._tags) >= 96:
            del self._tags[next(iter(self._tags))]
        self._tags[spec] = result
        return result

    def _caption(self, target, tag, x, y, remember=False):
        h,w = tag.shape
        if w > target.shape[1] or h > target.shape[0]:
            return
        x = min(max(0,x),target.shape[1]-w)
        y = min(max(0,y),target.shape[0]-h)
        target[y:y+h,x:x+w] = tag
        if remember:
            self._rects.append((x,y,x+w,y+h))

    def _mark(self, rect, i, active, value, part_state=None):
        # Brackets stay on the feature. Move text outwards from the face.
        H,W = self.main.shape
        a,b,c,d = rect
        ink = self._HOT if active else self._TEAL
        label = self._tag(('left','right','mouth')[i],ink,value)
        h,w = label.shape
        margin = self.px(20)
        gap = self.px(42)
        outward = -1 if i==0 or (i==2 and a>W-c) else 1
        side = a if outward < 0 else c
        x = side-w-gap if outward < 0 else side+gap
        # A face by the edge gets an offset label above/below the feature.
        edge = x < margin or x+w+margin > W
        x = min(max(x,margin), W-w-margin)
        mid = (b+d)//2
        y = mid-h//2 + (1 if i==2 else -1)*self.px(28)
        if edge:
            y = d+margin if i==2 else b-h-margin
        y = min(max(y,self.px(82)),H-h-margin)
        p = self.px(3 if active else 2)
        arm = max(1,min((c-a)//3,(d-b)//3,self.px(15)))
        # Bound all leader strokes. Never index across a screen boundary.
        lo = min(a,x)
        hi = max(c,x+w)
        top = min(b,y)
        bottom = max(d,y+h)
        self._rects.append((lo,top,hi,bottom))
        for xx in (a,c-arm):
            for yy in (b,d-p):
                self.main[yy:yy+p,xx:xx+arm] = ink
        for xx in (a,c-p):
            for yy in (b,d-arm):
                self.main[yy:yy+arm,xx:xx+p] = ink
        # L-shaped leader with a short elbow, avoiding the center of the face.
        if edge:
            mx = (a+c)//2
            self.main[min(mid,y+h//2):max(mid,y+h//2),mx:mx+p] = ink
        else:
            end = x+w if outward < 0 else x
            elbow = (side+end)//2
            ly = y+h//2
            self.main[mid:mid+p,min(side,elbow):max(side,elbow)] = ink
            self.main[min(mid,ly):max(mid,ly)+p,elbow:elbow+p] = ink
            self.main[ly:ly+p,min(elbow,end):max(elbow,end)] = ink
        self._caption(self.main,label,x,y)
        if part_state is not None:
            state_key = ('mouth_' if i==2 else 'eye_') + part_state.lower()
            if state_key not in _HUD_LABELS:
                state_key = 'part_unknown'
            state_tag = self._tag(state_key,self._TEAL)
            self._caption(self.main,state_tag,x,y+h+self.px(3),True)

    def _pose_target(self, fusion):
        cal = getattr(fusion, 'calibration', None)
        if not isinstance(cal, dict):
            return None
        try:
            x,y = map(float,cal['face_eye_center_rgb'])
            distance = float(cal['face_eye_distance_rgb'])
        except (KeyError, TypeError, ValueError):
            return None
        if not (0<=x<640 and 0<=y<480 and 0<distance<640):
            return None
        current = getattr(fusion,'current_center',None)
        dot = None
        if current is not None:
            u,v = map(float,current)
            if 0<=u<640 and 0<=v<480:
                dot = (u,v)
        return x,y,distance,dot

    def _guide(self, target):
        x,y,distance,current = target
        H,W = self.main.shape
        scale = W/640
        cx,cy = round(x*scale),round(y*scale)
        half = round(distance*scale/2)
        radius = max(self.px(9),round(.22*half))
        pen = self.px(2)
        # The nominal eye line is horizontal in the calibrated frontal pose.
        # Clip every stroke to its own dirty rectangle for non-fresh redraws.
        a,c = max(0,cx-half-2*radius),min(W,cx+half+2*radius+1)
        b,d = max(0,cy-2*radius),min(H,cy+2*radius+1)
        self._rects.append((a,b,c,d))
        for xx in range(a,c,self.px(12)):
            end = min(c,xx+self.px(6))
            self.main[b:b+pen,xx:end] = self._WARN
            self.main[d-pen:d,xx:end] = self._WARN
        for yy in range(b,d,self.px(12)):
            end = min(d,yy+self.px(6))
            self.main[yy:end,a:a+pen] = self._WARN
            self.main[yy:end,c-pen:c] = self._WARN

        def circle(u,v,r,inner,color):
            left,right = max(0,u-r),min(W,u+r+1)
            top,bottom = max(0,v-r),min(H,v+r+1)
            if left>=right or top>=bottom:
                return
            dy,dx = np.ogrid[top-v:bottom-v,left-u:right-u]
            squared = dy*dy+dx*dx
            self.main[top:bottom,left:right][(squared<=r*r)&(squared>=inner*inner)] = color
            self._rects.append((left,top,right,bottom))

        for u in (cx-half,cx+half):
            circle(u,cy,radius,max(1,radius-self.px(3)),self._WARN)
        if current is not None:
            u,v = (round(q*scale) for q in current)
            circle(u,v,self.px(7),0,self._INK)
            circle(u,v,self.px(5),0,self._TEAL)

    def _hud(self, fusion, now, blank, repaint):
        rois = fusion.rois
        status = 'OV LOST' if blank else fusion.status
        if status == 'LOCAL EVENT BURSTS' and (
                rois is None or not (0 <= now-rois[0] <= .2) or not rois[5]):
            status = 'WAITING FOR FACE'
        valid = status in ('LOCAL EVENT BURSTS','DVS TRACKING')
        active = tuple(map(bool,fusion.active)) if valid else (False,)*3
        ratios = getattr(fusion,'display_ratios', (0,)*3)
        fine = getattr(fusion,'fine_motion',None)
        if valid and fine is not None:
            active = tuple(a or bool(b) for a,b in zip(active,fine.active))
            ratios = [fine.ratios[i] if fine.active[i] else ratios[i] for i in range(3)]
        part = getattr(fusion,'part_states',None)
        part_states = tuple(part.states) if part is not None and valid else (None,)*3
        values = tuple(('99.9+배' if v>99.9 else f'{v:.1f}배')
                       if 0<=v<float('inf') else '' for v in ratios) if valid else ()
        target = self._pose_target(fusion) if status=='KEEP CALIBRATED POSE' else None
        tracker = getattr(fusion,'region_tracker',None)
        motion = ()
        if valid and tracker is not None and tracker.ready:
            motion = tuple(tuple(np.rint(v/10).astype(int)) for v in tracker.velocity)
        nose=getattr(fusion,'nose',None) if valid else None
        nose_state=None if nose is None or not nose['active'] else (tuple(np.rint(nose['polygon']).ravel()),round(nose['ratio'],1),nose['candidate'])
        state = (status,active,values,target,motion,part_states,nose_state)
        if not repaint:
            if self._last == state:
                return
            # Keep DVS responsive between RGB frames and remove expired boxes.
            for x,y,X,Y in self._rects:
                self.main[y:Y,x:X] = self._back[y:Y,x:X]
        self._last = state
        self._rects.clear()
        if target is not None:
            self._guide(target)
        if valid:
            for i, pts in enumerate(rois[1]):
                q = np.asarray(pts)
                if i >= 3 or q.shape!=(4,2) or not np.isfinite(q).all():
                    continue
                p = np.rint(q * (self.main.shape[1]/640)).astype(int)
                a,b = p.min(0).clip(0)
                c,d = p.max(0).clip(0,(self.main.shape[1],self.main.shape[0]))
                if c-a >= self.px(10) and d-b >= self.px(8):
                    self._mark((int(a),int(b),int(c),int(d)),i,active[i],values[i],part_states[i])
                    if motion:
                        vx,vy = tracker.velocity[i]
                        if max(abs(vx),abs(vy)) >= 15:
                            direction = ('RIGHT' if vx>0 else 'LEFT') if abs(vx)>=abs(vy) else ('DOWN' if vy>0 else 'UP')
                            label = f'EV {direction} {round(np.hypot(vx,vy))} PX/S'
                            tx = min(max(0,int(a)),max(0,self.main.shape[1]-len(label)*8))
                            ty = min(self.main.shape[0]-12,max(80,int(d)+4))
                            fusion_text(self.main,label,tx,ty,scale=2)
                            self._rects.append((tx,ty,min(self.main.shape[1],tx+len(label)*8),min(self.main.shape[0],ty+10)))
        if nose_state is not None:
            q=np.asarray(nose['polygon'])*(self.main.shape[1]/640)
            a,b=np.rint(q.min(0)).astype(int);c,d=np.rint(q.max(0)).astype(int)
            a,b=max(0,a),max(0,b);c,d=min(self.main.shape[1],c),min(self.main.shape[0],d)
            if c>a and d>b:
                pen=self.px(2)
                self.main[b:b+pen,a:c]=self._HOT;self.main[d-pen:d,a:c]=self._HOT
                self.main[b:d,a:a+pen]=self._HOT;self.main[b:d,c-pen:c]=self._HOT
                self._rects.append((a,b,c,d))
                label=('FAST NOSE ' if nose['candidate'] else 'NOSE ')+f"{nose['ratio']:.1f}X"
                tx=min(a,max(0,self.main.shape[1]-len(label)*8));ty=max(0,b-12)
                fusion_text(self.main,label,tx,ty,color=self._HOT,scale=2)
                self._rects.append((tx,ty,min(self.main.shape[1],tx+len(label)*8),min(self.main.shape[0],ty+10)))
        accent = self._HOT if any(active) else self._TEAL if valid else self._WARN
        key = 'burst' if any(active) else status if status in _HUD_LABELS else 'other'
        badge = self._tag(key,accent)
        pad = self.px(22)
        heading = self._tag('result',self._TEAL)
        self._caption(self.main,heading,pad,pad,True)
        if valid:
            self._caption(self.main,self._tag('legend',0xff86b3d1),
                          pad+heading.shape[1]+self.px(4),pad,True)
        self._caption(self.main,badge,self.main.shape[1]-pad-badge.shape[1],pad,True)

    def draw_priority(self,fusion,now):
        if self._blank is not False:return False
        urgent=getattr(fusion,'urgent_candidate',None)
        nose=getattr(fusion,'nose',None)
        if not ((urgent is not None and any(urgent)) or (nose is not None and nose.get('candidate'))):return False
        if not 0<=now-getattr(fusion,'observed_monotonic',0)<=.12:return False
        previous=self._last
        self._hud(fusion,now,False,False)
        return self._last!=previous

    def draw(self, raw, annotated, view, fusion, now, fresh, stale):
        timing_start=time.monotonic()
        blank = bool(stale or raw is None)
        repaint = self._blank != blank or (fresh and not blank)
        if repaint:
            self._blank = blank
            if blank:
                self.previews[0].fill(self._INK)
                self.previews[1].fill(self._INK)
                self._back.fill(self._INK)
            elif self.native is not None:
                self._resize(raw,self._back,0xff000000)
                self._resize(raw,self.previews[0],0xff000000)
                self._resize(annotated,self.previews[1],0xff000000)
            else:
                # Add opacity before upscaling, keeping the inputs immutable.
                np.bitwise_or(raw,0xff000000,out=self._raw)
                np.take(self._raw,self._lx,axis=1,out=self._large,mode='clip')
                np.take(self._large,self._ly,axis=0,out=self._back,mode='clip')
                np.take(self._raw,self._sx,axis=1,out=self._small,mode='clip')
                self.previews[0][:] = self._small[self._sy]
                np.take(annotated,self._sx,axis=1,out=self._small,mode='clip')
                np.bitwise_or(self._small[self._sy],0xff000000,out=self.previews[1])
            self.main[:] = self._back
            for i,key in enumerate(('raw','of')):
                self._caption(self.previews[i],self._tag(key,(0xff86bfff,self._TEAL)[i]),
                              self.px(10),self.px(10))
        timing_rgb=time.monotonic()
        if self.native is not None:
            # Signed source stride handles vertically flipped DVS without a copy.
            self._resize(view,self.previews[2])
        elif self.previews[2].shape == (360,480) and view.shape == (720,960):
            self.previews[2][:] = view[::2,::2]
        else:
            self.previews[2][:] = view[self._dy[:,None], self._dx]
        self._caption(self.previews[2],self._tag('dvs',0xffe7c56f),self.px(10),self.px(10))
        timing_dvs=time.monotonic()
        self._hud(fusion, now, blank, repaint)
        self.last_cost=(timing_rgb-timing_start,timing_dvs-timing_rgb,time.monotonic()-timing_dvs)

# END HDMI LAYOUT


class EvidenceCapture:
    """One bounded, opt-in OV frame and spatial DVS-bin recording per session.

    The NPZ stores 20 ms polarity/count grids. An opt-in, separate gzip file
    can contain the recorder library's individual DVS event stream.
    DVS drain and OV compositor-read times use the Debian monotonic clock;
    neither is an exposure timestamp or proof of camera synchronization.
    """

    def __init__(self, directory, library=None):
        self.frames_dir = Path(directory) / 'frames'
        self.library = library
        self.request = self.frames_dir / 'evidence.request'
        self.started = None
        self.pending = None
        self.done = False
        self.duration = 0.0
        self.wait_for_face = False
        self.bins = []
        self.bin_times = []
        self.bin_state = []
        self.bin_flipped = []
        self.frames = []
        self.frame_times = []
        self.frame_sequences = []
        self.frame_landmarks = []
        self.frame_anchor_times = []
        self.last_frame_time = -1.0
        self.flipped = False
        self.codec = None
        self.recording_name = None
        self.raw_duration = 0.0
        self.raw_path = None
        self.raw_active = False
        self.raw_size = 0
        self.raw_error = None
        self.payload_bytes = 0
        self.truncated_by_size = False

    def poll(self, now, face_ready=False):
        if self.started is not None:
            if self.raw_active and now - self.started >= self.raw_duration:
                self.stop_raw()
            if now - self.started >= self.duration:
                self.finish()
            return
        if self.done:
            return
        if self.pending is None and self.request.exists():
            try:
                if self.request.stat().st_size > 128:
                    raise ValueError('request exceeds 128 bytes')
                options = json.loads(self.request.read_text())
                duration = float(options['duration_s'])
                if not 1 <= duration <= 8 or not np.isfinite(duration):
                    raise ValueError('duration_s must be between 1 and 8')
                if not isinstance(options.get('wait_for_face', False), bool):
                    raise ValueError('wait_for_face must be Boolean')
                raw_duration = float(options.get('raw_events_s', 0))
                if (not np.isfinite(raw_duration) or raw_duration < 0
                        or raw_duration > min(2, duration)
                        or raw_duration and self.library is None):
                    raise ValueError('raw_events_s must be 0 to 2 and within duration')
                self.pending = (duration, options.get('wait_for_face', False), raw_duration)
            except Exception as error:
                self.done = True
                print(f'EVIDENCE invalid request: {error}', flush=True)
            finally:
                self.request.unlink(missing_ok=True)
        if self.pending is None or (self.pending[1] and not face_ready):
            return
        try:
            self.codec = ProjectJPEG('/home/ina/.e850-star/libturbojpeg.so.0')
            self.duration, self.wait_for_face, self.raw_duration = self.pending
            self.pending = None
            self.recording_name = f'evidence-{time.time_ns()}'
            if self.raw_duration:
                recorder = self.library.dvs_record
                recorder.argtypes = [ctypes.c_char_p]
                recorder.restype = ctypes.c_int
                self.raw_path = self.frames_dir / (self.recording_name + '.events.gz')
                result = recorder(str(self.raw_path).encode())
                if result != 0:
                    raise RuntimeError(f'dvs_record start returned {result}')
                self.raw_active = True
            self.started = now
            print(f'EVIDENCE recording {self.duration:.1f} s of OV frames and DVS bins', flush=True)
        except Exception as error:
            self.done = True
            if self.codec is not None:
                self.codec.close()
                self.codec = None
            print(f'EVIDENCE start failed: {error}', flush=True)

    def stop_raw(self):
        if not self.raw_active:
            return
        self.raw_active = False
        try:
            result = self.library.dvs_record(None)
            if result < 0:
                raise RuntimeError(f'dvs_record stop returned {result}')
            if self.raw_path.is_file():
                os.chown(self.raw_path, -1, self.frames_dir.stat().st_gid)
                os.chmod(self.raw_path, 0o640)
                self.raw_size = self.raw_path.stat().st_size
                print(f'EVIDENCE DVS event stream: {self.raw_path} ({self.raw_size} bytes)', flush=True)
        except Exception as error:
            self.raw_error = str(error)
            print(f'EVIDENCE DVS event stream failed: {error}', flush=True)

    def on_bin(self, state, counts, received_at, flipped):
        if (self.started is None or self.truncated_by_size or
                received_at - self.started >= self.duration or len(self.bins) >= 400):
            return
        view = counts[:, ::-1, :] if flipped else counts
        try:
            payload = zlib.compress(view.tobytes(order='C'), 1)
        except Exception as error:
            print(f'EVIDENCE DVS encoding failed: {error}', flush=True)
            self.finish()
            return
        if self.payload_bytes + len(payload) > 8 * 1024 * 1024:
            self.truncated_by_size = True
            return
        self.bins.append(payload)
        self.payload_bytes += len(payload)
        self.bin_times.append(received_at)
        self.bin_flipped.append(bool(flipped))
        self.bin_state.append((state.cur, state.t0, state.tu, state.out,
                               state.start, state.last, state.flags, state.step, state.gap))
        self.flipped = bool(flipped)

    def on_frame(self, sequence, bgr, received_at, points=None, anchor_at=None):
        if (self.started is None or self.truncated_by_size or received_at - self.started >= self.duration
                or received_at - self.last_frame_time < .4 or len(self.frames) >= 20):
            return
        try:
            payload = self.codec.encode(bgr.tobytes(), OV_WIDTH, OV_HEIGHT, 80)
        except Exception as error:
            print(f'EVIDENCE OV encoding failed: {error}', flush=True)
            self.finish()
            return
        if self.payload_bytes + len(payload) > 8 * 1024 * 1024:
            self.truncated_by_size = True
            return
        self.frames.append(payload)
        self.payload_bytes += len(payload)
        self.frame_times.append(received_at)
        self.frame_sequences.append(sequence)
        valid = (points is not None and np.shape(points) == (98, 2)
                 and np.isfinite(points).all())
        self.frame_landmarks.append(np.asarray(points, np.float32).copy() if valid
                                    else np.full((98, 2), np.nan, np.float32))
        self.frame_anchor_times.append(float(anchor_at) if valid and anchor_at is not None
                                       else np.nan)
        self.last_frame_time = received_at

    def finish(self):
        if self.started is None:
            return
        started, duration = self.started, self.duration
        self.started = None
        self.done = True
        self.stop_raw()
        if self.codec is not None:
            self.codec.close()
            self.codec = None
        if not self.bins and not self.frames and not self.raw_size:
            print('EVIDENCE no sensor data received during recording', flush=True)
            return
        name = self.recording_name
        temporary = self.frames_dir / (name + '.next')
        destination = self.frames_dir / (name + '.npz')
        metadata = dict(schema=3, duration_requested_s=duration,
                        board_monotonic_start_s=started,
                        waited_for_face=self.wait_for_face,
                        truncated_by_size=self.truncated_by_size,
                        raw_event_recording_s=self.raw_duration,
                        raw_event_file=self.raw_path.name if self.raw_size else None,
                        raw_event_file_bytes=self.raw_size,
                        raw_event_error=self.raw_error,
                        dvs_grid='2 polarities x 120 rows x 160 columns, 6x6 sensor pixels per cell',
                        dvs_bin_encoding='zlib level 1; uint32 little endian; shape (2,120,160)',
                        dvs_bin_state_columns='t0,tu,out,start,last,flags,step,gap',
                        ov_frame_encoding='JPEG from BGR source, quality 80',
                        dvs_vertical_flip=self.flipped,
                        clocks='Debian DVS batch drain and OV compositor read; camera exposures are not synchronized',
                        individual_dvs_events=False)
        try:
            def packed(items):
                offsets = np.zeros(len(items) + 1, np.uint32)
                offsets[1:] = np.cumsum([len(item) for item in items], dtype=np.uint32)
                return np.frombuffer(b''.join(items), np.uint8), offsets

            dvs_bytes, dvs_offsets = packed(self.bins)
            ov_bytes, ov_offsets = packed(self.frames)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            fd = os.open(temporary, flags, 0o640)
            with os.fdopen(fd, 'wb') as output:
                # Each bin and frame was compressed as it arrived. Finalizing
                # the archive only copies the already bounded payloads.
                np.savez(
                    output, metadata_json=np.asarray(json.dumps(metadata)),
                    dvs_zlib_bytes=dvs_bytes, dvs_zlib_offsets=dvs_offsets,
                    dvs_dequeue_monotonic_s=np.asarray(self.bin_times, np.float64),
                    dvs_bin_vertical_flip=np.asarray(self.bin_flipped, np.bool_),
                    dvs_bin_cursor=np.asarray([row[0] for row in self.bin_state], np.uint64),
                    dvs_bin_state=np.asarray([row[1:] for row in self.bin_state], np.int64).reshape(-1, 8),
                    ov_jpeg_bytes=ov_bytes, ov_jpeg_offsets=ov_offsets,
                    ov_compositor_monotonic_s=np.asarray(self.frame_times, np.float64),
                    ov_sequence=np.asarray(self.frame_sequences, np.uint32),
                    ov_landmarks=np.stack(self.frame_landmarks) if self.frame_landmarks else np.empty((0, 98, 2), np.float32),
                    ov_landmark_anchor_monotonic_s=np.asarray(self.frame_anchor_times, np.float64))
                output.flush()
                os.fsync(output.fileno())
            os.chown(temporary, -1, self.frames_dir.stat().st_gid)
            temporary.replace(destination)
            print(f'EVIDENCE saved {destination}: {len(self.bins)} DVS bins, '
                  f'{len(self.frames)} OV frames', flush=True)
        except Exception as error:
            temporary.unlink(missing_ok=True)
            print(f'EVIDENCE save failed: {error}', flush=True)


# BEGIN RGB PROCESS
"""Latest-only RGB worker. Pixels and metadata are published under one short lock."""
class RgbProcess:
    HEADER = 16384
    SIZE = HEADER + OV_BYTES + 2*OV_WIDTH*OV_HEIGHT*4

    def __init__(self, directory, program=None):
        self.directory=Path(directory)
        self.path=self.directory/'frames/rgb-shared'
        self.fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
        os.ftruncate(self.fd,self.SIZE)
        self.memory=mmap.mmap(self.fd,self.SIZE)
        self.sequence=None
        self.child=subprocess.Popen([sys.executable,'-B',str(program or '/home/ina/.e850-dual/dual-hdmi.py'),
                                     'rgb',str(directory)])

    def read(self):
        import numpy as np
        if self.child.poll() is not None:
            raise RuntimeError('RGB worker exited: '+str(self.child.returncode))
        fcntl.flock(self.fd,fcntl.LOCK_SH)
        try:
            size=struct.unpack_from('<I',self.memory)[0]
            if not size:return None
            meta=json.loads(self.memory[4:4+size])
            identity=(meta['profile'],meta['sequence'])
            if identity==self.sequence:return None
            self.sequence=identity
            a=self.HEADER;b=a+OV_BYTES;c=b+OV_WIDTH*OV_HEIGHT*4
            bgr=np.frombuffer(self.memory,'u1',OV_BYTES,a).reshape(OV_HEIGHT,OV_WIDTH,3).copy()
            raw=np.frombuffer(self.memory,'<u4',OV_WIDTH*OV_HEIGHT,b).reshape(OV_HEIGHT,OV_WIDTH).copy()
            annotated=np.frombuffer(self.memory,'<u4',OV_WIDTH*OV_HEIGHT,c).reshape(OV_HEIGHT,OV_WIDTH).copy()
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)
        return meta,bgr,raw,annotated

    def close(self):
        if self.child.poll() is None:
            self.child.terminate()
            try:self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:self.child.kill();self.child.wait(timeout=3)
        self.memory.close();os.close(self.fd)
        self.path.unlink(missing_ok=True)


def run_rgb_process(directory):
    import numpy as np
    frames=directory/'frames'
    if (frames/'onboard').exists():
        os.sched_setaffinity(0,{5})
        globals()['TRACK_HISTORY_SECONDS']=3.2
        print('RGB CPU [5], onboard anchor history 3.2s',flush=True)
    if (frames/'cpu-isolated').exists():
        allowed=sorted(os.sched_getaffinity(0));os.sched_setaffinity(0,{allowed[min(1,len(allowed)-1)]})
        print('RGB CPU '+str(sorted(os.sched_getaffinity(0))),flush=True)
    fd=os.open(frames/'rgb-shared',os.O_RDWR)
    memory=mmap.mmap(fd,RgbProcess.SIZE)
    tracker=LandmarkTracker(frames/'face.json')
    previous=None;profile=None
    processed=0;work=0.;at=time.monotonic()
    try:
        while not (frames/'stop').exists():
            tick=time.monotonic()
            try:
                metadata=json.loads((frames/'ov-profile.json').read_text())
                if metadata['profile']!=profile:
                    profile=metadata['profile'];previous=None
                    tracker=LandmarkTracker(frames/'face.json')
                video_fd=os.open(frames/'ov.bgr',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                with os.fdopen(video_fd,'rb') as video:frame=video.read(OV_BYTES+5)
                if len(frame)!=OV_BYTES+4:time.sleep(.002);continue
                sequence,=struct.unpack_from('!I',frame)
                if sequence==previous:time.sleep(.002);continue
                previous=sequence
                started=time.monotonic()
                bgr=np.frombuffer(frame,'u1',offset=4).reshape(OV_HEIGHT,OV_WIDTH,3)
                color=bgr.astype('<u4')
                raw=color[:,:,0]|(color[:,:,1]<<8)|(color[:,:,2]<<16)
                annotated=raw.copy()
                anchored,reliable,displacement=tracker.update(sequence,bgr)
                overlay=draw_overlay(annotated,tracker)
                publish_display_frame(directory,frame)
                meta=dict(sequence=sequence,profile=profile,received=tick,
                          anchor_at=tracker.anchor_at,points=None if tracker.points is None else tracker.points.tolist(),
                          anchored=int(anchored),reliable=int(reliable),displacement=float(displacement),overlay=int(overlay))
                data=json.dumps(meta,separators=(',',':')).encode()
                if len(data)+4>RgbProcess.HEADER:raise ValueError('RGB metadata too large')
                fcntl.flock(fd,fcntl.LOCK_EX)
                try:
                    a=RgbProcess.HEADER;b=a+OV_BYTES;c=b+raw.nbytes
                    memory[a:b]=bgr.tobytes();memory[b:c]=raw.tobytes();memory[c:]=annotated.tobytes()
                    memory[4:4+len(data)]=data;struct.pack_into('<I',memory,0,len(data))
                finally:fcntl.flock(fd,fcntl.LOCK_UN)
                processed+=1;work+=time.monotonic()-started
                if time.monotonic()-at>=5:
                    print('RGB WORKER %.2f/s processing %.2fms/frame'%(processed/(time.monotonic()-at),1000*work/max(1,processed)),flush=True)
                    processed=0;work=0.;at=time.monotonic()
            except (FileNotFoundError,json.JSONDecodeError):time.sleep(.005)
    finally:memory.close();os.close(fd)


# END RGB PROCESS
















# BEGIN HDMI VIDEO
"""Opt-in bounded recording of the completed HDMI surface, not a re-render.

Only a fresh request file starts a recording. Compression runs off the display
thread; a bounded latest-frame queue cannot stall DVS analysis or grow in RAM.
"""
class HdmiVideoCapture:
    LIMIT = 32 * 1024 * 1024

    def __init__(self, directory, codec_factory=None):
        self.frames = Path(directory)/'frames'
        self.request = self.frames/'hdmi-video.request'
        self.codec_factory = codec_factory or (lambda: ProjectJPEG('/home/ina/.e850-star/libturbojpeg.so.0'))
        self.queue = queue.Queue(maxsize=2)
        self.thread = None
        self.done = threading.Event()
        self.used = False
        self.started = None
        self.next_at = 0.
        self.dropped = 0
        self.rows = []
        self.error = None

    def status(self, value):
        part = self.frames/'hdmi-video.status.next'
        with part.open('w') as output:
            json.dump(value,output)
        os.chown(part,-1,self.frames.stat().st_gid)
        os.chmod(part,0o640)
        part.replace(self.frames/'hdmi-video.status.json')

    @staticmethod
    def encode(codec, surface):
        # Little-endian XRGB is B,G,R,X in memory: TurboJPEG TJPF_BGRX=3.
        h,w = surface.shape
        if (surface.dtype != np.dtype('<u4') or not surface.flags.c_contiguous
                or not 0<w<=1920 or not 0<h<=1080):
            raise ValueError('Invalid HDMI recording surface')
        pointer,size = ctypes.c_void_p(),ctypes.c_ulong()
        try:
            result = codec.lib.tjCompress2(codec.encoder,
                ctypes.cast(surface.ctypes.data,ctypes.c_char_p),w,w*4,h,3,
                ctypes.byref(pointer),ctypes.byref(size),2,75,2048)
            if result: codec.fail(codec.encoder)
            if not 0<size.value<=w*h*4+1024: raise ValueError('Invalid encoded HDMI frame')
            return ctypes.string_at(pointer,size.value)
        finally:
            if pointer.value: codec.lib.tjFree(pointer)

    def _run(self):
        codec = None
        total = 0
        try:
            codec = self.codec_factory()
            with self.partial.open('xb') as output:
                os.chown(self.partial,-1,self.frames.stat().st_gid)
                os.chmod(self.partial,0o640)
                while not self.done.is_set() or not self.queue.empty():
                    try: stamp,surface,observations = self.queue.get(timeout=.05)
                    except queue.Empty: continue
                    payload = self.encode(codec,surface)
                    if total+len(payload)>self.LIMIT:
                        raise RuntimeError('HDMI recording reached 32 MiB limit')
                    self.rows.append(dict(monotonic_s=stamp,offset=total,bytes=len(payload),**observations))
                    output.write(payload)
                    total += len(payload)
                output.flush()
                os.fsync(output.fileno())
            if not self.rows: raise RuntimeError('No HDMI frames recorded')
            self.partial.replace(self.destination)
            metadata = dict(schema=1,source='completed HDMI framebuffer; no replayed overlays',
                file=self.destination.name,width=self.width,height=self.height,
                duration_s=self.duration,target_fps=self.fps,start_monotonic_s=self.started,
                frames=self.rows,dropped=self.dropped,bytes=total,
                state_source='RGB landmark aperture; DVS local event activity',
                timing='Debian compositor monotonic time; excludes monitor scanout')
            path = self.destination.with_suffix('.json')
            with path.open('x') as output: json.dump(metadata,output)
            os.chown(path,-1,self.frames.stat().st_gid)
            os.chmod(path,0o640)
            self.status(dict(state='complete',file=self.destination.name,
                             metadata=path.name,frames=len(self.rows),bytes=total,
                             duration_s=self.duration,dropped=self.dropped))
            print(f'HDMI VIDEO complete: {self.destination.name}, {len(self.rows)} frames, {total} bytes',flush=True)
        except Exception as error:
            self.error = str(error)
            self.done.set()
            self.status(dict(state='error',error=self.error))
            print('HDMI VIDEO error: '+self.error,flush=True)
        finally:
            if codec is not None: codec.close()

    def poll(self, surface, now, fusion=None):
        if self.thread is None:
            if self.used or not self.request.exists(): return
            self.used = True
            try:
                if self.request.stat().st_size>128: raise ValueError('Oversized video request')
                options = json.loads(self.request.read_text())
                duration = float(options['duration_s'])
                fps = int(options.get('fps',15))
                if not (5<=duration<=10 and np.isfinite(duration) and 5<=fps<=15):
                    raise ValueError('Video bounds: 5-10 seconds, 5-15 fps')
                self.duration,self.fps = duration,fps
                self.height,self.width = surface.shape
                self.started,self.next_at = now,now
                self.destination = self.frames/f'hdmi-demo-{time.time_ns()}.mjpg'
                self.partial = self.destination.with_suffix('.mjpg.part')
                self.status(dict(state='recording',duration_s=duration,fps=fps))
                self.thread = threading.Thread(target=self._run,daemon=True)
                self.thread.start()
                print(f'HDMI VIDEO started: {duration}s, {fps} fps',flush=True)
            except Exception as error:
                self.error = str(error)
                self.status(dict(state='error',error=self.error))
            finally:
                self.request.unlink(missing_ok=True)
        if self.thread is None or self.done.is_set(): return
        if now-self.started>=self.duration:
            self.done.set()
            return
        if now<self.next_at: return
        self.next_at = now+1/self.fps
        observations = {}
        if fusion is not None:
            state = getattr(fusion,'part_states',None)
            observations=dict(fusion_status=fusion.status,
                part_states=list(state.states) if state is not None else ['UNKNOWN']*3)
        item = (now,surface.copy(),observations)
        try: self.queue.put_nowait(item)
        except queue.Full:
            try: self.queue.get_nowait(); self.dropped+=1
            except queue.Empty: pass
            try: self.queue.put_nowait(item)
            except queue.Full: self.dropped+=1

    def close(self):
        self.done.set()
        if self.thread is not None: self.thread.join(timeout=5)

# END HDMI VIDEO






def start_compositor(lib, directory):
    import numpy as np
    if (directory/'frames/onboard').exists():
        for task in Path('/proc/self/task').iterdir():
            try:os.sched_setaffinity(int(task.name),{0,1})
            except ProcessLookupError:pass

    # Match the calibration legend: green ON, red OFF, in this session only.
    lib.dvs_set.argtypes = [ctypes.c_char_p, ctypes.c_int]
    lib.dvs_set.restype = ctypes.c_int
    if lib.dvs_set(b'color', 0) < 0:
        raise RuntimeError('DVS polarity color mode is unavailable')
    width, height, stride = (ctypes.c_int() for _ in range(3))
    lib.dvs_frame.restype = ctypes.c_void_p
    lib.dvs_frame.argtypes = [ctypes.POINTER(ctypes.c_int)] * 3
    ptr = lib.dvs_frame(ctypes.byref(width), ctypes.byref(height), ctypes.byref(stride))
    if not ptr or min(width.value, height.value) <= 0 or stride.value < width.value * 4:
        raise RuntimeError("DVS preview buffer is unavailable")
    pixels = (ctypes.c_uint8 * (height.value * stride.value)).from_address(ptr)
    dvs = np.ndarray(
        (height.value, width.value), dtype="<u4", buffer=pixels, strides=(stride.value, 4)
    )

    console_fd=None
    try:
        console_fd=os.open('/dev/tty1',os.O_RDWR|os.O_NOCTTY)
        mode_buffer=bytearray(4);fcntl.ioctl(console_fd,0x4b3b,mode_buffer)
        console_mode=struct.unpack('I',mode_buffer)[0]
        fcntl.ioctl(console_fd,0x4b3a,1)
        def restore_console():
            try:fcntl.ioctl(console_fd,0x4b3a,console_mode)
            finally:os.close(console_fd)
        atexit.register(restore_console)
        print('HDMI console graphics mode enabled',flush=True)
    except OSError as error:
        if console_fd is not None:os.close(console_fd)
        print('HDMI console mode unchanged: '+str(error),flush=True)
    fd = os.open("/dev/fb0", os.O_RDWR)
    work = bytearray(160)
    fcntl.ioctl(fd, 0x4600, work)
    xres, yres, _, yvirt, xoff, yoff, bpp = struct.unpack_from("7I", work)
    line = int(Path("/sys/class/graphics/fb0/stride").read_text())
    if bpp != 32 or 4 * (xoff + xres) > line or yoff + yres > yvirt:
        raise RuntimeError("32-bit framebuffer geometry is invalid")
    fcntl.ioctl(fd, 0x4611, 0)
    pan=bytearray(work);struct.pack_into('II',pan,16,0,0)
    try:
        fcntl.ioctl(fd,0x4606,pan);xoff=yoff=0
    except OSError:pass
    fb_map = mmap.mmap(fd, yvirt * line, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    screen = np.ndarray((yres, xres), dtype="<u4", buffer=fb_map,
                        offset=yoff * line + xoff * 4, strides=(line, 4))
    original = screen.copy()
    screen.fill(0xff000000)

    native_resize=None
    if (directory/'frames/native-render').exists():
        native_resize=ctypes.CDLL('/home/ina/.e850-star/libresize-xrgb.so')
    render_surface = np.empty_like(screen) if (directory/'frames/ram-render').exists() else screen
    layout = HdmiLayout(render_surface, native_resize)
    if render_surface is not screen:
        native_resize.copy_xrgb.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_size_t,ctypes.c_size_t]
        native_resize.copy_xrgb.restype=None
    replay_benchmark = (directory/'frames/replay-benchmark').exists()
    flip_request = directory / "frames" / "dvs-flip"
    flipped = flip_request.exists()
    print(
        f"HDMI {xres}x{yres}, stacked OV5647 / OpenFace / DVS with main fusion view; "
        f"DVS source {width.value}x{height.value}; "
        f"DVS vertical flip {'on' if flipped else 'off'}",
        flush=True,
    )
    stop = threading.Event()
    fusion = StereoEventFusion(lib, directory, flipped, (OV_WIDTH, OV_HEIGHT), OV_PROFILE)
    evidence = EvidenceCapture(directory, lib)
    hdmi_video = HdmiVideoCapture(directory)
    fusion.bin_observer = evidence.on_bin
    mode_file = directory/'frames/fusion-async'
    analysis_mode = int(mode_file.read_text().strip() or '1') if mode_file.exists() else 0
    asynchronous = analysis_mode != 0
    pipeline = (FusionProcess(fusion,evidence) if analysis_mode==2 else
                FusionWorker(fusion,evidence) if analysis_mode==1 else None)
    if pipeline is not None:
        pipeline.start()
    print(f'DVS analysis mode: {"independent process" if analysis_mode==2 else "independent worker" if asynchronous else "inline baseline"}',flush=True)

    rgb_worker = RgbProcess(directory) if (directory/"frames/rgb-process").exists() else None

    def loop():
        nonlocal flipped
        if (directory/'frames/onboard').exists():
            os.sched_setaffinity(0,{4})
            print('HDMI CPU [4]',flush=True)
        if (directory/'frames/cpu-isolated').exists():
            allowed=sorted(os.sched_getaffinity(0));os.sched_setaffinity(0,{allowed[min(2,len(allowed)-1)]})
            print('HDMI CPU '+str(sorted(os.sched_getaffinity(0))),flush=True)
        frame_path = directory / "frames" / "ov.bgr"
        tracker = LandmarkTracker(directory / "frames" / "face.json")
        last_sequence = None
        last_frame_at = 0.0
        stats_at = time.monotonic()
        frames = draws = overlays = 0
        anchors = tracked = moving = reliable_total = 0
        tracking_work = 0.0
        latest_bgr = None
        raw = xrgb = None
        layout_work = 0.
        layout_parts=np.zeros(3)
        fusion_work = 0.
        current_profile = None
        profile_notice = None
        current_metadata = None
        publication_ages = []
        observation_ages = []
        last_observed_bins = 0
        completed_ages = []
        priority_ages = []
        while not stop.is_set():
            if pipeline is not None and pipeline.error is not None:
                raise RuntimeError('DVS analysis worker failed') from pipeline.error
            if (directory / "frames" / "stop").is_file():
                if pipeline is not None:
                    pipeline.close()
                else:
                    evidence.finish()
                os.kill(os.getpid(), signal.SIGTERM)
                return
            tick = time.monotonic()
            if pipeline is None:
                evidence.poll(tick, tracker.points is not None and tick - tracker.anchor_at < 1.5)
            fresh = False
            try:
                profile_file=directory/'frames'/'ov-profile.json'
                stamp=profile_file.stat().st_mtime_ns
                if stamp != profile_notice:
                    metadata=json.loads(profile_file.read_text())
                    profile_notice=stamp
                    if metadata['profile'] != current_profile:
                        current_profile=metadata['profile']
                        current_metadata=metadata
                        tracker.history.clear()
                        tracker.points=None
                        tracker.anchor_at=0
                        tracker.notice=None
                        last_frame_at = 0.
                        raw = xrgb = latest_bgr = None
                        if pipeline is not None:
                            pipeline.configure(metadata, flipped)
                        else:
                            fusion.rgb_profile=current_profile
                            fusion.source_metadata=metadata
                            fusion.config_stamp=None
                            fusion.checked=0
                            fusion.matrix=None
                            fusion.rois=None
                            fusion.history.clear()
                            fusion.active[:]=False
                        print('HDMI video profile changed: '+current_profile,flush=True)
            except FileNotFoundError:
                pass
            flip_now = flip_request.exists()
            if flip_now != flipped:
                flipped = flip_now
                if pipeline is not None:
                    pipeline.configure(current_metadata or {'profile':OV_PROFILE}, flipped)
                else:
                    fusion.flipped = flipped
                    fusion.config_stamp = None
                    fusion.checked = 0
                    fusion.matrix = None
                    fusion.suppress('CALIBRATION REQUIRED', drop_geometry=True)
                print(f"DVS vertical flip {'on' if flipped else 'off'}", flush=True)
            view = dvs[::-1] if flipped else dvs
            if pipeline is not None and raw is not None and render_surface is screen and tick-last_frame_at<2:
                priority_view=pipeline.view
                if layout.draw_priority(priority_view,time.monotonic()):
                    priority_ages.append((time.monotonic()-priority_view.observed_monotonic)*1000)
            try:
                packet = rgb_worker.read() if rgb_worker is not None else None
                if packet is not None:
                    meta,latest_bgr,raw,xrgb=packet
                    last_sequence=meta['sequence'];last_frame_at=meta['received']
                    tracker.points=None if meta['points'] is None else np.asarray(meta['points'])
                    tracker.anchor_at=meta['anchor_at']
                    if pipeline is not None:pipeline.submit_frame(last_sequence,latest_bgr,tracker.points,tracker.anchor_at)
                    fresh=True;frames+=1;overlays+=meta['overlay'];anchors+=meta['anchored']
                    tracked+=bool(meta['reliable']);reliable_total+=meta['reliable'];moving+=meta['displacement']>=.35
                frame=b""
                if rgb_worker is None:
                    video_fd = os.open(frame_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with os.fdopen(video_fd, "rb") as video:
                        frame = video.read(OV_BYTES + 5)
                if rgb_worker is None and len(frame) == OV_BYTES + 4:
                    sequence, = struct.unpack_from("!I", frame)
                    if sequence != last_sequence:
                        last_sequence = sequence
                        last_frame_at = tick
                        bgr = np.frombuffer(frame, "u1", offset=4).reshape(OV_HEIGHT, OV_WIDTH, 3)
                        latest_bgr = bgr.copy()
                        color = bgr.astype("<u4")
                        raw = color[:, :, 0] | (color[:, :, 1] << 8) | (color[:, :, 2] << 16)
                        xrgb = raw.copy()
                        track_started = time.monotonic()
                        anchored, reliable, displacement = tracker.update(sequence, bgr)
                        if pipeline is not None:
                            pipeline.submit_frame(sequence,latest_bgr,tracker.points,tracker.anchor_at)
                        else:
                            fusion.landmarks(tracker, tick)
                            evidence.on_frame(sequence, latest_bgr, time.monotonic(),
                                              tracker.points, tracker.anchor_at)
                        overlays += draw_overlay(xrgb, tracker)
                        tracking_work += time.monotonic() - track_started
                        anchors += anchored
                        if reliable:
                            tracked += 1
                            reliable_total += reliable
                            moving += displacement >= 0.35
                        fresh = True
                        publish_display_frame(directory, frame)
                        frames += 1
            except FileNotFoundError:
                pass
            fusion_started = time.monotonic()
            sampled_observed = 0.
            if pipeline is None:
                fusion.poll(fusion_started)
                display_fusion = fusion
            else:
                display_fusion = pipeline.view
                publication_ages.append(max(0,(fusion_started-display_fusion.published_monotonic)*1000))
                observed = getattr(display_fusion,'observed_monotonic',0)
                if observed and display_fusion.bins!=last_observed_bins:
                    observation_ages.append(max(0,(fusion_started-observed)*1000))
                    last_observed_bins=display_fusion.bins
                    sampled_observed=observed
            fusion_work += time.monotonic() - fusion_started
            # Each loop refreshes DVS; RGB is refreshed on its next actual frame.
            begin = time.monotonic()
            layout.draw(raw, xrgb, view, display_fusion, begin, fresh, begin - last_frame_at > 2)
            layout_parts+=layout.last_cost
            if replay_benchmark:
                fusion_text(render_surface,'RECORDED RGB / LIVE DVS BENCHMARK',30,yres-28,scale=3)
            if render_surface is not screen:
                native_resize.copy_xrgb(render_surface.ctypes.data,screen.ctypes.data,xres,yres,render_surface.strides[0],screen.strides[0])
            layout_work += time.monotonic() - begin
            hdmi_video.poll(screen,time.monotonic(),display_fusion)
            if sampled_observed:completed_ages.append((time.monotonic()-sampled_observed)*1000)
            if pipeline is not None:
                pipeline.request_snapshot(latest_bgr,tracker.points,screen)
            else:
                fusion.snapshot(latest_bgr, tracker, time.monotonic(), screen)
            draws += 1
            if tick - stats_at >= 5:
                elapsed = tick - stats_at
                print(f"HDMI draws {draws / elapsed:.1f}/s; OV updates {frames / elapsed:.1f}/s; "
                      f"frames with OpenFace overlay {overlays}; "
                      f"anchors {anchors}; tracked between anchors {tracked}; "
                      f"motion frames {moving}; reliable points {reliable_total / max(1, tracked):.0f}; "
                      f"landmark tracking and draw {1000 * tracking_work / max(1, frames):.1f} ms/frame; "
                      f"layout {1000 * layout_work / max(1,draws):.1f} ms/draw; "
                      f"fusion {1000 * fusion_work / max(1,draws):.1f} ms/draw",
                      flush=True)
                print('LAYOUT STAGES rgb=%.2fms dvs=%.2fms hud=%.2fms'%tuple(1000*layout_parts/max(1,draws)),flush=True)
                layout_parts[:]=0
                if publication_ages:
                    print('DVS RESULT TO DRAW p50=%.2fms p95=%.2fms' % (
                        np.median(publication_ages),np.percentile(publication_ages,95)),flush=True)
                    publication_ages.clear()
                if observation_ages:
                    print('DVS NATIVE BIN TO DRAW p50=%.2fms p95=%.2fms' % (
                        np.median(observation_ages),np.percentile(observation_ages,95)),flush=True)
                    observation_ages.clear()
                if priority_ages:
                    print('DVS LARGE CHANGE TO EARLY HUD p50=%.2fms p95=%.2fms samples=%d'%(np.median(priority_ages),np.percentile(priority_ages,95),len(priority_ages)),flush=True)
                    priority_ages.clear()
                if completed_ages:
                    print("DVS NATIVE BIN TO DRAW COMPLETE p50=%.2fms p95=%.2fms"%(np.median(completed_ages),np.percentile(completed_ages,95)),flush=True)
                    completed_ages.clear()
                frames = draws = overlays = 0
                anchors = tracked = moving = reliable_total = 0
                tracking_work = 0.0
                layout_work = 0.
                fusion_work = 0.
                stats_at = tick
            stop.wait(max(0, 1 / DISPLAY_FPS - (time.monotonic() - tick)))

    def guarded_loop():
        try:
            loop()
        except Exception:
            import traceback

            traceback.print_exc()
            if pipeline is not None:
                pipeline.close()
            else:
                evidence.finish()
            os.kill(os.getpid(), signal.SIGTERM)
        finally:
            hdmi_video.close()
            if pipeline is not None:
                pipeline.close()
            else:
                evidence.finish()

    worker = threading.Thread(target=guarded_loop, daemon=True)
    worker.start()

    def finish():
        stop.set()
        worker.join()
        if rgb_worker is not None:rgb_worker.close()
        if pipeline is not None:
            pipeline.close()
        screen[:] = original
        # The NumPy views keep the mapping alive until the process exits.
        os.close(fd)

    atexit.register(finish)


if __name__ == "__main__":
    action, path = sys.argv[1:]
    session = Path(path)
    if action == "relay":
        relay(session)
    elif action == "snapshot":
        snapshot(session)
    elif action == "overlay":
        write_overlay(session)
    elif action == "face-pipe":
        face_pipe(session)
    elif action == "rgb":
        run_rgb_process(session)
    elif action == "analysis":
        run_fusion_analysis(session)
    elif action == "display":
        shim = types.ModuleType("dvsx11")
        shim.gl_ready = lambda: False
        shim.start = lambda lib: start_compositor(lib, session)
        sys.modules["dvsx11"] = shim
        height_file = session/'frames/capture-height'
        capture_height = int(height_file.read_text()) if height_file.exists() else 127
        if capture_height not in (32,127):
            raise ValueError('Invalid DVS capture buffer height')
        buffer_file=session/'frames/capture-buffers'
        capture_buffers,leader_buffers=map(int,buffer_file.read_text().split()) if buffer_file.exists() else (8,16)
        if not (2<=capture_buffers<=8 and 4<=leader_buffers<=16):
            raise ValueError('Invalid DVS queue depths')
        print(f'DVS transport buffers: 8192x{capture_height}, VC0={capture_buffers}, leader={leader_buffers}',flush=True)
        sys.argv = [
            CAPTURE, "--live", "--x11", "--raw8", "-W", "8192", "-H", str(capture_height),
            "-n", "0", "-b", str(capture_buffers), "-B", str(leader_buffers), "-t", "8", "--fps", "60",
            "--need-sensor", "--ctl", "0",
        ]
        runpy.run_path(CAPTURE, run_name="__main__")
    else:
        raise SystemExit("expected relay or display")

