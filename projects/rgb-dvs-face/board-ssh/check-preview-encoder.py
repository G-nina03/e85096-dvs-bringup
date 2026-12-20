"""Measure on-demand JPEG supply from an already running HDMI session."""
from importlib.util import spec_from_file_location, module_from_spec
import json
from pathlib import Path
from statistics import median
import time

root = Path.home() / '.e850-dual'
spec = spec_from_file_location('project_dual_hdmi', root / 'dual-hdmi.py')
module = module_from_spec(spec)
spec.loader.exec_module(module)
directory = Path((root / 'current').read_text().strip())
encoder = module.PreviewEncoder(directory)
if module.max_soc_temp_milli() >= 50000:
    encoder.close()
    raise RuntimeError('DVS board is too warm to start preview test')
previous = None
updates = []
sizes = []
start = time.monotonic()
try:
    while time.monotonic() - start < 7:
        if module.max_soc_temp_milli() >= 60000:
            (directory / 'frames' / 'stop').touch()
            raise RuntimeError('DVS thermal limit reached; HDMI stop requested')
        frame = encoder.get()
        if frame is not None and frame[0] != previous:
            updates.append(time.monotonic())
            sizes.append(len(frame[1]))
            previous = frame[0]
        time.sleep(0.08)
finally:
    encoder.close()
if len(updates) < 3:
    raise RuntimeError('No continuous JPEG supply')
intervals = [b-a for a,b in zip(updates, updates[1:])]
print(json.dumps({'frames': len(updates), 'steady_fps': (len(updates)-1)/(updates[-1]-updates[0]),
    'median_interval_ms': median(intervals)*1000, 'max_interval_ms': max(intervals)*1000,
    'median_jpeg_bytes': median(sizes)}))
