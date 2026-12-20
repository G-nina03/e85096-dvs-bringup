"""Optional unprivileged face pipe with live DVS status and paired captures."""

import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import select
import struct
import sys
import time
import zlib


CHUNK = 16384
LIMIT = 4 * 1024 * 1024
HEADER = struct.Struct("!BI")
OFFSET = struct.Struct("!I")


def fusion_status(frames):
    try:
        with (frames / "fusion-status.json").open("rb") as stream:
            data = json.loads(stream.read(2048))
        data["status_age_ms"] = round(1000 * (time.monotonic() - data["updated_monotonic"]))
        return json.dumps(data, separators=(",", ":"), allow_nan=False).encode("ascii")
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return b'{"status":"FUSION STATUS UNAVAILABLE"}'


def capture_pair(frames):
    # The compositor atomically replaces the NPZ, then removes the request.
    request = frames / "fusion-snapshot.request"
    output = frames / "fusion-snapshot.npz"
    request.touch(exist_ok=False)
    until = time.monotonic() + 4
    while request.exists():
        if time.monotonic() >= until:
            raise TimeoutError("Compositor capture timeout")
        time.sleep(.025)
    with output.open("rb") as stream:
        pair = stream.read(LIMIT + 1)
    if not pair.startswith(b"PK\x03\x04") or len(pair) > LIMIT:
        raise ValueError("Invalid paired capture")
    return pair


def serve(directory, incoming, outgoing, encoder, hdmi):
    frames = directory / "frames"
    pair = b""

    def reply(kind, payload):
        outgoing.write(HEADER.pack(kind, len(payload)) + payload)
        outgoing.flush()

    outgoing.write(b"E850_FUSION_PIPE_1\n")
    outgoing.flush()
    while not (directory / "stopped").exists():
        if not select.select([incoming], [], [], 12)[0]:
            return
        header = incoming.read(HEADER.size)
        if len(header) != HEADER.size:
            return
        action, length = HEADER.unpack(header)
        if length > 8192:
            raise ValueError("Oversized face pipe packet")
        payload = incoming.read(length)
        if len(payload) != length or action == 3:
            return
        if action in (1, 2):
            if payload:
                hdmi["save_overlay"](directory, payload)
            start = time.monotonic()
            frame = encoder.get() if action == 1 else None
            elapsed_us = round((time.monotonic() - start) * 1_000_000)
            reply(1, hdmi["FACE_FRAME"].pack(frame[0], elapsed_us) + frame[1] if frame else b"")
        elif action == 4 and not payload:
            with (directory / "display.log").open("rb") as log:
                log.seek(max(0, os.fstat(log.fileno()).st_size - 8192))
                lines = log.read(8192).splitlines()
            row = next((r for r in reversed(lines) if r.startswith(b"HDMI draws ")), b"")
            reply(2, row[:512])
        elif action == 5 and not payload:
            reply(5, fusion_status(frames))
        elif action == 6 and not payload:
            pair = b""
            try:
                pair = capture_pair(frames)
            except (OSError, ValueError) as error:
                print(f"Fusion snapshot failed: {error}", file=sys.stderr, flush=True)
            reply(6, OFFSET.pack(len(pair)) + hashlib.sha256(pair).digest())
        elif action == 7 and length == OFFSET.size:
            offset, = OFFSET.unpack(payload)
            block = pair[offset:offset+CHUNK]
            reply(7, OFFSET.pack(zlib.crc32(block)) + block)
        elif action == 8:
            options = json.loads(payload)
            duration = float(options['duration_s'])
            fps = int(options.get('fps',15))
            if not (5<=duration<=10 and 5<=fps<=15):
                raise ValueError('Video bounds: 5-10 seconds, 5-15 fps')
            if (frames/'hdmi-video.status.json').exists():
                raise ValueError('One video recording is allowed per HDMI session')
            request = frames/'hdmi-video.request'
            with request.open('x') as output:
                json.dump(dict(duration_s=duration,fps=fps),output)
            reply(8,b'{"requested":true}')
        elif action == 9 and not payload:
            status = frames/'hdmi-video.status.json'
            try:
                value = status.read_bytes()[:4096] if status.exists() else b'{"state":"idle"}'
            except OSError:
                value = b'{"state":"error","error":"Recording status unreadable"}'
            reply(9,value)
        else:
            raise ValueError("Unknown face pipe packet")


def main():
    base = Path.home() / ".e850-dual"
    directory = Path(sys.argv[1])
    if (not re.fullmatch(r"/run/e850-dual\.[A-Za-z0-9]{8}", str(directory))
            or str(directory) != (base / "current").read_text().strip()
            or (directory / "stopped").exists()):
        raise SystemExit("The current HDMI session is unavailable")
    hdmi = runpy.run_path(str(base / "dual-hdmi.py"))
    encoder = hdmi["PreviewEncoder"](directory)
    try:
        serve(directory, sys.stdin.buffer, sys.stdout.buffer, encoder, hdmi)
    finally:
        encoder.close()


if __name__ == "__main__":
    main()
