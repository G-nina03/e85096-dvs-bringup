"""Run a camera-free evidence recording check on the Debian board as ina."""

import importlib.util
import gzip
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
import tempfile
import zlib

import numpy as np

source = Path.home() / '.e850-star/dual-hdmi.py'
spec = importlib.util.spec_from_file_location('e850_dual_evidence_check', source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

with tempfile.TemporaryDirectory(prefix='e850-evidence-') as temporary:
    root = Path(temporary)
    (root / 'frames').mkdir()
    recorder = module.EvidenceCapture(root)
    recorder.request.write_text(json.dumps({'duration_s': 1}))
    recorder.poll(100.0)
    assert recorder.started == 100.0
    state = SimpleNamespace(cur=1, t0=2, tu=3, out=4,
                            start=5, last=6, flags=7, step=20000, gap=3000000)
    bins = np.zeros((2, 120, 160), np.uint32)
    bins[1, 11, 7] = 42
    recorder.on_bin(state, bins, 100.01, False)
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[10:20, 10:20, 1] = 255
    recorder.on_frame(23, frame, 100.02, np.full((98, 2), 10, np.float32), 99.9)
    recorder.poll(101.01)

    files = list((root / 'frames').glob('evidence-*.npz'))
    assert len(files) == 1
    with np.load(files[0], allow_pickle=False) as data:
        i, j = data['dvs_zlib_offsets']
        counts = np.frombuffer(zlib.decompress(data['dvs_zlib_bytes'][i:j].tobytes()),
                               np.uint32).reshape(2, 120, 160)
        assert counts[1, 11, 7] == 42
        i, j = data['ov_jpeg_offsets']
        jpeg = data['ov_jpeg_bytes'][i:j].tobytes()
        codec = module.ProjectJPEG('/home/ina/.e850-star/libturbojpeg.so.0')
        try:
            decoded = np.frombuffer(codec.decode(jpeg, 640, 480), np.uint8).reshape(480, 640, 3)
        finally:
            codec.close()
        assert decoded[15, 15, 1] > 240
        assert int(data['ov_sequence'][0]) == 23
        assert data['ov_landmarks'].shape == (1, 98, 2)
        assert float(data['ov_landmark_anchor_monotonic_s'][0]) == 99.9
    print(f'ARM evidence recording OK: {files[0].stat().st_size} bytes', flush=True)
    if '--publish-session' in sys.argv:
        session = Path((Path.home() / '.e850-dual/current').read_text().strip())
        if not str(session).startswith('/run/e850-dual.'):
            raise RuntimeError('Invalid session path')
        destination = session / 'frames/evidence-0000000000000000001.npz'
        if destination.exists():
            raise RuntimeError('Synthetic evidence already exists')
        shutil.copyfile(files[0], destination)
        print(f'Synthetic evidence ready: {destination}', flush=True)
    if '--publish-raw-session' in sys.argv:
        session = Path((Path.home() / '.e850-dual/current').read_text().strip())
        if not str(session).startswith('/run/e850-dual.'):
            raise RuntimeError('Invalid session path')
        destination = session / 'frames/evidence-0000000000000000001.events.gz'
        if destination.exists():
            raise RuntimeError('Synthetic raw evidence already exists')
        with gzip.open(destination, 'wb') as output:
            output.write(bytes(range(8)))
        print(f'Synthetic raw evidence ready: {destination}', flush=True)
