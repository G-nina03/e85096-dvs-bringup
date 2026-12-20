"""Synthetic checks for geometry, event bursts, and conservative suppression."""
import ctypes
import importlib.util
from pathlib import Path
import tempfile
import json
import os
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT/file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fusion = load('fusion', 'fusion-runtime.py')
cal = load('calibration', 'calibrate-fusion.py')
assert ctypes.sizeof(fusion.EventBin) == 56
points = np.array([[60, 70], [80, 70], [110, 70], [130, 70],
                   [75, 130], [115, 130], [96, 100], [96, 165]], float)
matrix = np.array([[2.3, .12, 35], [-.1, 2.7, 55], [.0003, .0001, 1]])
target = fusion.project_points(points, matrix)
fitted = cal.fit_calibration(points, target)
assert max(fitted['validation_errors_px']) < .001
assert np.max(np.abs(fusion.project_points(points, np.array(fitted['homography']))-target)) < .001
bad = target.copy()
bad[7] += 70
try:
    cal.fit_calibration(points, bad)
    raise AssertionError('held-out error was not rejected')
except ValueError:
    pass
polygon = np.array([[0, 0], [60, 0], [60, 60], [0, 60]])
assert fusion.polygon_mask(polygon).sum() == 100
def full_mask(polygon):
    y,x=np.mgrid[:120,:160]*6+3
    result=np.zeros_like(x,dtype=bool)
    for a,b in zip(polygon,np.roll(polygon,-1,axis=0)):
        if abs(b[1]-a[1])>1e-9:
            result ^= ((a[1]>y)!=(b[1]>y)) & (x < (b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0])
    return result
rng = np.random.default_rng(19)
for _ in range(80):
    p=polygon@rng.normal(0,2,(2,2))+rng.uniform(-100,1100,2)
    assert np.array_equal(full_mask(p), fusion.polygon_mask(p))
quiet = fusion.BurstDetector()
for t in range(75):
    ok,_=quiet.step([2.1,2.2,1.4],[130,130,226],1.5,t*.02,True)
    assert not ok.any()
for t in range(2):
    ok,_=quiet.step([11,13,1.6],[710,830,260],1.5,2+t*.02,True)
assert ok.tolist()==[True,True,False]
for t in range(70):
    ok,_=quiet.step([2,2.2,8],[130,130,1200],1.6,3+t*.02,True)
assert ok.tolist()==[False,False,True] and quiet.mean[2] < 2
for t in range(2):
    ok,glob=quiet.step([8,9,9],[600,620,1300],8,5+t*.02,True)
assert glob and not ok.any()
detector = fusion.BurstDetector()
for n in range(150):
    active, global_activity = detector.step([10]*3, [10]*3, 5, n*.02, True)
    assert not active.any()
for n in range(2):
    active, global_activity = detector.step([600, 10, 10], [60, 10, 10], 5, 3+n*.02, True)
assert active.tolist() == [True, False, False]
active, global_activity = detector.step([600]*3, [60]*3, 600, 3.05, True)
assert global_activity and not active.any()
active, global_activity = detector.step([600, 10, 10], [60, 10, 10], 5, 3.06, False)
assert not active.any()
assert detector.samples == 152 and not detector.ratios.any()
assert np.allclose(detector.mean, 10), 'suppression changed the baseline'
for invalid in (float('nan'), float('inf'), -1):
    active, _ = detector.step([invalid]*3, [70]*3, 5, 3.08, True)
    assert not active.any() and not detector.ratios.any() and detector.samples == 152
active, _ = detector.step([10]*3, [10]*3, 5, 3.10, True)
assert not active.any() and np.allclose(detector.ratios, 1)
image = np.zeros((720, 960), np.uint32)
fusion.fusion_boxes(image, [polygon]*3, [False, False, True], (960, 720))
assert np.count_nonzero(image) > 50

class Function:
    def __init__(self, callback):
        self.callback = callback
    def __call__(self, *args):
        return self.callback(*args)


class Native:
    def __init__(self):
        self.ready = False
        self.grid = np.zeros((120,160), np.uint32)
        self.grid[0,0] = 11
        self.raw_clock = 0xfffffff0
        self.host_time = 200.0
        self.dvs_act_bin = Function(self.bin)
        self.dvs_surface = Function(self.surface)
        self.color_frame = np.zeros((720, 960), np.uint32)
        self.color_frame[0, 10] = 0xff00ff00
        self.color_frame[-1, 20] = 0xffff0000
        self.dvs_frame = Function(self.frame)
    def frame(self, width, height, stride):
        for pointer, value in ((width,960),(height,720),(stride,3840)):
            ctypes.cast(pointer, ctypes.POINTER(ctypes.c_int)).contents.value = value
        return self.color_frame.ctypes.data
    def bin(self, pointer, address):
        if not self.ready:
            return 0
        self.ready = False
        state = ctypes.cast(pointer, ctypes.POINTER(fusion.EventBin)).contents
        state.last = self.raw_clock
        state.tu = 20000
        state.out = 0
        pixels = np.ctypeslib.as_array((ctypes.c_uint32*(2*120*160)).from_address(address))
        pixels[:] = 0
        pixels[:self.grid.size] = self.grid.ravel()
        return 1
    def surface(self, end, window, image, info):
        newest = (self.raw_clock + 5000) & 0xffffffff
        offset = int((self.host_time+.005)*1e6)-newest
        info[0] = newest
        info[1] = offset & 0xffffffff
        info[2] = (offset >> 32) & 0xffffffff
        return 0


with tempfile.TemporaryDirectory(dir=ROOT) as folder:
    directory = Path(folder)
    (directory/'frames').mkdir()
    native = Native()
    engine = fusion.EventFusion(native, directory, True)
    # Windows has no chown; Linux ownership is checked after deployment.
    engine.publish = lambda name, content: (directory/'frames'/name).write_bytes(content)
    engine.config = directory/'calibration.json'
    engine.poll(200.0)
    assert engine.status == 'CALIBRATION REQUIRED' and not engine.active.any()
    engine.state.last = native.raw_clock
    engine.state.tu = 20000
    engine.state.out = 0
    assert abs(engine.bin_time()-200.0) < .000001, 'uint32 clock wrap conversion failed'
    engine.config.write_text(json.dumps(fitted))
    engine.reload(202.0)
    assert engine.matrix is not None
    native.ready = True
    engine.poll(202.1)
    assert engine.events == 11 and engine.bins == 1 and not engine.active.any()
    face = np.zeros((98,2))
    face[:33] = np.linspace((40,50), (145,165), 33)
    face[60:68] = np.linspace((60,66), (80,74), 8)
    face[68:76] = np.linspace((110,66), (130,74), 8)
    face[76:96] = np.linspace((75,125), (115,135), 20)
    tracker = SimpleNamespace(points=face, anchor_at=202.12)
    for degenerate in (True, False):
        tracker.points = face.copy()
        if degenerate:
            tracker.points[:33] = 100  # No background area.
        else:
            tracker.points[76:96] += 1000  # Empty projected mouth.
        engine.landmarks(tracker, 202.12)
        assert engine.rois is None and not engine.history and not engine.display_ratios.any()
    tracker.points = face
    engine.landmarks(tracker, 202.12)
    assert engine.rois is not None
    eye, _, mouth = engine.rois[3]
    def sample(t, eye_count=0, mouth_count=0, age=0):
        if t - tracker.anchor_at >= .08:
            tracker.anchor_at = t
            engine.landmarks(tracker, t)
        native.grid.fill(0)
        native.grid[::-1][eye] = eye_count
        native.grid[::-1][mouth] = mouth_count
        native.host_time = t-age
        native.ready = True
        engine.poll(t)
    for k in range(50):
        sample(202.12+.02*k)
        assert not engine.display_ratios.any()
    sample(203.12, 180)
    assert not engine.active.any() and np.isclose(engine.display_ratios[0], 250)
    sample(203.14, 90)
    sample(203.16)
    assert engine.active.tolist() == [True,False,False] and np.isclose(engine.display_ratios[0], 250)
    sample(203.18, 90, age=.3)
    assert not engine.active.any() and not engine.display_ratios.any()
    sample(203.20, 90)
    sample(203.22, 90)
    assert engine.alerts == 1, 'repeated alert after a short suppression'
    for k in range(14):
        sample(203.24+.02*k)
    engine.next_status = 0
    engine.poll(203.51)  # Flush the previous telemetry interval explicitly.
    sample(203.52, 90, 180)
    engine.next_status = 0
    sample(203.54, 90, 180)
    packet = json.loads((directory/'frames/fusion-status.json').read_bytes())
    assert packet['bursts_by_region'] == [2,0,1] and packet['bursts'] == 3
    assert np.allclose(packet['display_ratios'], [125,0,250])
    assert np.allclose(packet['peak_ratios'], [125,0,250]) and not engine.peak_ratios.any()
    tracker.points = None
    engine.landmarks(tracker, 203.56)
    assert not engine.history and not engine.active.any() and not engine.display_ratios.any()
    tracker.points = face
    tracker.anchor_at = 203.58
    engine.landmarks(tracker, 203.58)
    engine.poll(203.8)
    assert not engine.history and engine.rois is None and not engine.display_ratios.any()
    print('PASS: area guards; valid-only baseline; ratios, held peak, telemetry and debounce; stale clock/face')
    bad_config = dict(fitted, dvs_vertical_flip=False)
    engine.config.write_text(json.dumps(bad_config))
    # Force a distinct filesystem timestamp even on coarse Windows clocks.
    stamp = engine.config_stamp + 1_000_000_000
    os.utime(engine.config, ns=(stamp, stamp))
    engine.reload(204.0)
    assert engine.matrix is None and engine.rois is None and not engine.history
    (directory/'frames/fusion-snapshot.request').touch()
    engine.snapshot(np.zeros((240,320,3),np.uint8), SimpleNamespace(points=None), 204.0)
    with np.load(directory/'frames/fusion-snapshot.npz', allow_pickle=False) as image:
        assert image['dvs_color'].shape == (720,960,3)
        assert image['dvs_color'][-1,10].tolist() == [0,255,0]
        assert image['dvs_color'][0,20].tolist() == [255,0,0]
        assert not bool(image['rgb_exposure_synchronized'])
    assert not (directory/'frames/fusion-snapshot.request').exists()
    print('PASS: native color snapshot, RGB channel order, vertical flip, metadata, atomic request completion')
print('PASS: geometry/held-out rejection; 56-byte ABI; raw-count bin path; timestamp wrap; missing/wrong-orientation calibration; localized bursts/global suppression; drawing')
