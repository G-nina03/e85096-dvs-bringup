"""Exercise the embedded evidence recorder without starting either camera."""

import ast
import ctypes
import gzip
import importlib.util
import json
import os
from pathlib import Path
import struct
import tempfile
import time
from types import SimpleNamespace
import zlib

import numpy as np

source = Path(__file__).with_name('dual-hdmi.py').read_text()
tree = ast.parse(source)
node = next(item for item in tree.body
            if isinstance(item, ast.ClassDef) and item.name == 'EvidenceCapture')


class FakeJPEG:
    def __init__(self, path):
        pass

    def encode(self, pixels, width, height, quality):
        assert (width, height, quality) == (640, 480, 80)
        return b'\xff\xd8' + zlib.compress(pixels) + b'\xff\xd9'

    def close(self):
        pass


class FakeRecord:
    def __init__(self):
        self.argtypes = None
        self.restype = None
        self.output = None

    def __call__(self, path):
        if path is None:
            self.output.close()
            return 0
        self.output = gzip.open(path.decode(), 'wb')
        self.output.write(struct.pack('>IIII', 0x08000001, 0x08800001, 0x0400007b, 0x80000101))
        return 0


class FakeLibrary:
    def __init__(self):
        self.dvs_record = FakeRecord()


board_temperature = [31000]
namespace = {'Path': Path, 'json': json, 'os': os, 'time': time,
             'np': np, 'zlib': zlib, 'ctypes': ctypes, 'ProjectJPEG': FakeJPEG,
             'OV_WIDTH': 640, 'OV_HEIGHT': 480,
             'max_soc_temp_milli': lambda: board_temperature[0]}
exec(compile(ast.Module(body=[node], type_ignores=[]), '<EvidenceCapture>', 'exec'), namespace)
EvidenceCapture = namespace['EvidenceCapture']

with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temporary:
    root = Path(temporary)
    (root / 'frames').mkdir()
    recorder = EvidenceCapture(root)
    recorder.request.write_text('{"duration_s": 1}')
    recorder.poll(100.0)
    assert recorder.started == 100.0 and not recorder.request.exists()

    state = SimpleNamespace(cur=2**64 - 1, t0=11, tu=12, out=13,
                            start=14, last=15, flags=16, step=20000, gap=3000000)
    bins = np.zeros((2, 120, 160), np.uint32)
    bins[0, 0, 3] = 7
    recorder.on_bin(state, bins, 100.02, True)
    bins.fill(0)
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[4, 5, 2] = 123
    points = np.full((98, 2), 12, np.float32)
    recorder.on_frame(99, frame, 100.03, points, 99.9)
    frame.fill(0)
    recorder.poll(101.1)
    recorder.finish()

    files = list((root / 'frames').glob('evidence-*.npz'))
    assert len(files) == 1
    with np.load(files[0], allow_pickle=False) as capture:
        meta = json.loads(str(capture['metadata_json']))
        assert meta['schema'] == 3 and meta['individual_dvs_events'] is False
        assert meta['dvs_vertical_flip'] is True
        assert capture['dvs_zlib_offsets'].shape == (2,)
        begin, end = capture['dvs_zlib_offsets']
        counts = np.frombuffer(zlib.decompress(capture['dvs_zlib_bytes'][begin:end].tobytes()),
                               np.uint32).reshape(2, 120, 160)
        assert counts[0, 119, 3] == 7
        assert capture['dvs_bin_cursor'][0] == 2**64 - 1
        assert capture['dvs_bin_state'].shape == (1, 8)
        assert bool(capture['dvs_bin_vertical_flip'][0])
        assert capture['ov_jpeg_offsets'].shape == (2,)
        begin, end = capture['ov_jpeg_offsets']
        decoded = np.frombuffer(zlib.decompress(capture['ov_jpeg_bytes'][begin+2:end-2].tobytes()),
                                np.uint8).reshape(480, 640, 3)
        assert decoded[4, 5, 2] == 123
        assert capture['ov_sequence'][0] == 99
        assert capture['ov_landmarks'].shape == (1, 98, 2)
        assert capture['ov_landmarks'][0, 0, 0] == 12
        assert capture['ov_landmark_anchor_monotonic_s'][0] == 99.9
        assert capture['dvs_dequeue_monotonic_s'][0] == 100.02

    inspector_path = Path(__file__).parent.parent / 'calibration/inspect-evidence.py'
    inspector_spec = importlib.util.spec_from_file_location('evidence_inspector', inspector_path)
    inspector = importlib.util.module_from_spec(inspector_spec)
    inspector_spec.loader.exec_module(inspector)
    summary = inspector.summarize(files[0])
    assert summary['dvs_bins'] == 1 and summary['dvs_total_events'] == 7
    assert summary['ov_frames'] == 1 and summary['ov_frames_with_landmarks'] == 1

    waiting = EvidenceCapture(root)
    waiting.request.write_text('{"duration_s": 1, "wait_for_face": true}')
    waiting.poll(90.0, False)
    assert waiting.pending == (1.0, True, 0.0) and waiting.started is None
    waiting.poll(100.0, True)
    assert waiting.started == 100.0 and waiting.wait_for_face
    waiting.finish()

    hot = EvidenceCapture(root)
    hot.request.write_text('{"duration_s": 1}')
    board_temperature[0] = 51000
    hot.poll(250.0)
    assert hot.started == 250.0  # Project thermal gating retired by user.
    hot.finish()
    board_temperature[0] = 31000

    raw_root = root / 'rawcase'
    (raw_root / 'frames').mkdir(parents=True)
    raw = EvidenceCapture(raw_root, FakeLibrary())
    raw.request.write_text('{"duration_s": 1, "raw_events_s": 1}')
    raw.poll(300.0)
    raw.poll(301.1)
    raw_files = list((raw_root / 'frames').glob('evidence-*.npz'))
    assert len(raw_files) == 1
    with np.load(raw_files[0], allow_pickle=False) as capture:
        meta = json.loads(str(capture['metadata_json']))
        assert meta['raw_event_recording_s'] == 1
        assert meta['raw_event_file_bytes'] > 0
        assert gzip.decompress((raw_root / 'frames' / meta['raw_event_file']).read_bytes()) == struct.pack('>IIII', 0x08000001, 0x08800001, 0x0400007b, 0x80000101)
    raw_summary = inspector.summarize(raw_files[0])
    assert raw_summary['raw_event_sidecar_present']
    assert raw_summary['raw_event_gzip_and_record_length_valid']
    raw_inspector_path = Path(__file__).parent.parent / 'calibration/inspect-raw-events.py'
    raw_spec = importlib.util.spec_from_file_location('raw_inspector', raw_inspector_path)
    raw_inspector = importlib.util.module_from_spec(raw_spec)
    raw_spec.loader.exec_module(raw_inspector)
    decoded = raw_inspector.summarize(raw_root / 'frames' / meta['raw_event_file'])
    assert decoded['records'] == 2 and decoded['off'] == 1 and decoded['on'] == 1
    assert decoded['columns_seen'] == 1

    invalid = EvidenceCapture(root)
    invalid.request.write_text('{"duration_s": 9}')
    invalid.poll(200.0)
    assert invalid.done and invalid.started is None
    assert len(list((root / 'frames').glob('evidence-*.npz'))) == 1

print('evidence capture checks passed')
