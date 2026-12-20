"""Functional checks for uncapped preview and anchors older than 12 frames."""
import ast
from collections import deque
import ctypes
import io
import json
import os
from pathlib import Path
import queue
import struct
import tempfile
import threading
import time
import types
import zlib
import numpy as np

root = Path(__file__).resolve().parents[1]

def definitions(path, names, namespace):
    tree = ast.parse(path.read_text())
    selected = [node for node in tree.body if getattr(node, 'name', None) in names]
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), 'exec'), namespace)

stream = io.BytesIO()
namespace = dict(queue=queue, threading=threading, time=time, zlib=zlib, struct=struct,
                 stream=stream, sys=__import__('sys'),RAW_ROI=(320,120,1280,960),PROFILE='test',
                 SENSOR_CROP=False,SENSOR_ROI=(320,120,1280,960))
class TestCodec:
    def __init__(self,path): pass
    def encode(self,pixels,w,h): return zlib.compress(pixels)
namespace['ProjectJPEG']=TestCodec
definitions(root / 'board-ssh/ov-stream.py', {'create_sender'}, namespace)
class Base:
    def update_luts(self, red, green, blue):
        levels = np.arange(1024, dtype=np.uint32) & 255
        self.luts = levels, levels << 8, levels << 16

sender = namespace['create_sender'](Base)(4, 4)
for value in range(1, 21):
    raw = bytearray(np.full((4, 4), value, dtype='<u2').tobytes())
    sender.show(raw)
    raw[:] = bytes(len(raw))  # DMA source reuse must not change the queued image.
    time.sleep(0.003)
deadline = time.monotonic() + 1
while sender.sent < sender.n and time.monotonic() < deadline:
    time.sleep(0.001)
assert sender.n >= 10, sender.n
data = stream.getvalue()
last = None
while data:
    sequence, size = struct.unpack('!II', data[:8])
    assert data[8:12]==b'OVR3'
    last = zlib.decompress(data[24:8+size])
    data = data[8+size:]
assert last == bytes([20] * 12), last
assert sender.raw_frames.maxsize == sender.frames.maxsize == 1
print('UNCAPPED_PREVIEW_AND_BUFFER_OWNERSHIP_OK', sender.n)

test_os = types.SimpleNamespace(**(vars(os) | {'O_NOFOLLOW': getattr(os, 'O_NOFOLLOW', 0),
                                             'O_NONBLOCK': getattr(os, 'O_NONBLOCK', 0)}))
namespace = dict(deque=deque, os=test_os, time=time, json=json, TRACK_HISTORY_SECONDS=1.6,
                 OV_WIDTH=320, OV_HEIGHT=240)
module = root / 'board-ssh/dual-hdmi.py'
tree = ast.parse(module.read_text())
selected = [node for node in tree.body if getattr(node, 'name', None) == 'LandmarkTracker'
            or isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == 'WFLW_CONTOURS' for t in node.targets)]
exec(compile(ast.Module(body=selected, type_ignores=[]), str(module), 'exec'), namespace)
with tempfile.TemporaryDirectory(dir=root / 'logs') as temporary:
    overlay = Path(temporary) / 'face.json'
    tracker = namespace['LandmarkTracker'](overlay)
    rng = np.random.default_rng(12)
    frame = rng.integers(0, 256, (240, 320, 3), dtype=np.uint8)
    for sequence in range(1, 21):
        tracker.update(sequence, frame)
    points = [[20 + (i % 14) * 20, 20 + (i // 14) * 25] for i in range(98)]
    overlay.write_text(json.dumps(dict(sequence=1, landmarks=points, bbox=[10,10,305,210], gaze=[0,0])))
    anchored, _, _ = tracker.update(21, frame)
    assert anchored and tracker.anchor_sequence == 1
    assert np.allclose(tracker.points, points)
    tracker.anchor_at = time.monotonic() - 2
    tracker.update(22, frame)
    assert tracker.points is None
print('HIGH_RATE_ANCHOR_CATCHUP_AND_STALE_TIMEOUT_OK')
for filename in ('board-ssh/ov-stream.py', 'board-ssh/dual-hdmi.py', 'OpenFace-3.0/live_com5.py'):
    ast.parse((root / filename).read_text())
print('SYNTAX_OK')
