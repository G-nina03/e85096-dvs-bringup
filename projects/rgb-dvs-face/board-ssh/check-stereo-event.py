"""Compare the deployed projection against OpenCV and exercise event-only motion."""
from pathlib import Path
import json
import runpy
from types import SimpleNamespace
import ctypes
import io
import tempfile

import numpy as np
import cv2

root = Path(__file__).resolve().parent
namespace = runpy.run_path(str(root/'fusion-runtime.py'))
exec((root/'event-blobs.py').read_text(encoding='utf-8'), namespace)
exec((root/'dvs_activity.py').read_text(encoding='utf-8'), namespace)
exec((root/'stereo-event.py').read_text(encoding='utf-8'), namespace)
Mapper = namespace['StereoMapper']
Tracker = namespace['EventRegionTracker']
data = json.loads((root.parent/'calibration/stereo-tablet-20261219/stereo-candidate.json').read_text())
mapper = Mapper(data)
points = np.array([[365.,220.],[376.,273.],[426.,271.],[400.,330.],
                   [300.,170.],[500.,350.]],float)
for depth in (400,550,650,850):
    result = mapper.project(points,depth)/2
    undistorted = cv2.undistortPoints(points.reshape(-1,1,2),
                                      np.asarray(data['rgb_K']),
                                      np.asarray(data['rgb_distortion']))[:,0,:]
    xyz = np.column_stack((undistorted,np.ones(len(points))))*depth
    xyz = xyz@np.asarray(data['rgb_to_event_R']).T+data['rgb_to_event_T_mm']
    expected = cv2.projectPoints(xyz,np.zeros(3),np.zeros(3),
                                 np.asarray(data['event_K']),
                                 np.asarray(data['event_distortion']))[0][:,0,:]
    assert np.max(np.abs(result-expected)) < .02

track = Tracker()
base = [np.array([[x,210],[x+40,210],[x+40,250],[x,250]],float)
        for x in (330,480,630)]
track.anchor(base,1.0)
seed = track.centers[0].copy()
for step in range(16):
    counts = np.zeros((120,160),np.uint64)
    xx,yy = round(seed[0]+1),round(seed[1])
    counts[yy-1:yy+2,xx-1:xx+2] = 100*(4 if 6<=step<10 else 1)
    track.step(counts,1.02+step*.02)
assert abs(track.displacement[0,0]) < .1, 'static event center drifted'
for step in range(8):
    counts = np.zeros((120,160),np.uint64)
    xx,yy = round(seed[0]+1+(step+1)/3),round(seed[1])
    counts[yy-1:yy+2,xx-1:xx+2] = 100
    track.step(counts,1.34+step*.02)
assert track.displacement[0,0] > 0
assert track.velocity[0,0] > 0
assert track.displacement[1,0] == 0
assert track.displacement[2,0] == 0

def movement(common,first_eye):
    state = Tracker()
    state.anchor(base,1.0)
    seeds = state.centers.copy()
    for tick in range(24):
        grid = np.ones((120,160),np.uint64)
        for i,(cx,cy) in enumerate(seeds):
            shift = (common+(first_eye if i==0 else 0))*tick/24
            x,y = round(cx+shift),round(cy)
            grid[y-1:y+2,x-1:x+2] = 100
        state.step(grid,1.02+tick*.02)
    return state

head = movement(4,0)
assert head.common_valid and head.common_velocity[0] > 5
assert np.max(np.abs(head.relative_velocity[:,0])) < 8  # 6 px cell rounding
eye_only = movement(0,4)
assert eye_only.common_valid and abs(eye_only.common_velocity[0]) < 2
assert eye_only.relative_velocity[0,0] > 5

class Method:
    def __init__(self, callback):
        self.callback = callback
    def __call__(self,*args):
        return self.callback(*args)

class Native:
    def __init__(self):
        self.pending = None
        self.host_time = 0.0
        self.dvs_act_bin = Method(self.bin)
        self.dvs_surface = Method(self.surface)
        self.color_frame = np.zeros((720,960),np.uint32)
        self.dvs_frame = Method(self.frame)
    def bin(self, pointer, address):
        if self.pending is None:
            return 0
        state = ctypes.cast(pointer,ctypes.POINTER(namespace['EventBin'])).contents
        state.last = 0
        state.tu = 20000
        state.out = 0
        target = np.ctypeslib.as_array((ctypes.c_uint32*(2*120*160)).from_address(address))
        target[:] = self.pending.ravel()
        self.pending = None
        return 1
    def surface(self, end, window, image, info):
        offset = round(self.host_time*1e6)
        info[0] = 0
        info[1] = offset & 0xffffffff
        info[2] = (offset>>32)&0xffffffff
        return 0
    def frame(self,width,height,stride):
        for pointer,value in ((width,960),(height,720),(stride,3840)):
            ctypes.cast(pointer,ctypes.POINTER(ctypes.c_int)).contents.value=value
        return self.color_frame.ctypes.data

Fusion = namespace['StereoEventFusion']
unlabeled_native=Native()
unlabeled=Fusion(unlabeled_native,root.parent/'logs',True,(640,480),data['rgb_profile'])
unlabeled.stereo_config=root.parent/'calibration/stereo-tablet-20261219/stereo-candidate.json'
unlabeled.publish=lambda *args: None
for tick in range(65):
    now=1+tick*.02
    events=np.ones((2,120,160),np.uint32)
    if tick>=50:
        events[:,79:82,34:37]=100
    unlabeled_native.pending=events
    unlabeled_native.host_time=now
    unlabeled.poll(now)
assert unlabeled.blobs.tracks and not unlabeled.blobs.labeled(2.28)
assert unlabeled.tracked_bins==0 and unlabeled.blobs.bins==32

native = Native()
engine = Fusion(native,root.parent/'logs',True,(640,480),data['rgb_profile'])
published = {}
engine.publish = lambda name,content: published.__setitem__(name,content)
engine.stereo_config = root.parent/'calibration/stereo-tablet-20261219/stereo-candidate.json'
engine.reload(1.0)
assert engine.mapper is not None
with np.load(root.parent/'calibration/face-current-002.npz',allow_pickle=False) as snapshot:
    face = snapshot['points']
engine.landmarks(SimpleNamespace(points=face,anchor_at=1.0),1.0)
assert engine.rois is not None,engine.status
assert all(mask.any() for mask in engine.rois[3])
assert engine.status == 'DVS TRACKING'
assert 400<=engine.depth_mm<=850

# Run the full bin path for a moving eye cluster. The last OV observation is
# refreshed less often than the 20 ms DVS observations.
base_eye = engine.region_tracker.anchor_centers[0].copy()
for tick in range(75):
    now = 1.02+tick*.02
    if tick and tick%11 == 0:
        engine.landmarks(SimpleNamespace(points=face,anchor_at=now),now)
    grid = np.ones((2,120,160),np.uint32)
    if tick >= 50:
        x,y = int(base_eye[0]+(tick-50)/6),int(base_eye[1])
        grid[:,119-y:120-y,max(0,x-1):x+2] = 120
    native.pending = grid
    native.host_time = now
    engine.poll(now)
assert engine.tracked_bins == 75
assert engine.blobs.bins == 37
assert engine.rois is not None and engine.status == 'DVS TRACKING'
assert engine.region_tracker.displacement[0,0] > 0
assert json.loads(published['fusion-status.json'])['tracked_bins'] > 0
native.pending = np.ones((2,120,160),np.uint32)
native.host_time = 2.686
engine.poll(2.6)
assert engine.tracked_bins == 76 and engine.status != 'EVENT CLOCK STALE'
assert len(engine.event_trace)==76
with np.load(root.parent/'calibration/face-current-001.npz',allow_pickle=False) as snapshot:
    first_face = snapshot['points']
engine.landmarks(SimpleNamespace(points=first_face,anchor_at=3.0),3.0)
assert engine.rois is not None and 400<=engine.depth_mm<=850
tiny_face = face.copy()
tiny_face[68:76] -= np.array([45.,0.])
engine.landmarks(SimpleNamespace(points=tiny_face,anchor_at=4.0),4.0)
assert engine.status == 'OUTSIDE CALIBRATED DEPTH' and engine.rois is None
engine.landmarks(SimpleNamespace(points=face,anchor_at=5.0),5.0)
assert engine.rois is not None and engine.status == 'DVS TRACKING'
engine.landmarks(SimpleNamespace(points=None,anchor_at=5.0),6.6)
assert engine.rois is None and not engine.region_tracker.ready
assert not engine.region_tracker.displacement.any()
assert not engine.region_tracker.velocity.any()
with tempfile.TemporaryDirectory(dir=root.parent/'logs') as folder:
    engine.directory=Path(folder)
    (engine.directory/'frames').mkdir()
    (engine.directory/'frames/fusion-snapshot.request').touch()
    engine.snapshot(np.zeros((480,640,3),np.uint8),
                    SimpleNamespace(points=None),6.7)
    with np.load(io.BytesIO(published['fusion-snapshot.npz']),allow_pickle=False) as sample:
        assert sample['event_trace_20ms'].shape==(76,23)
        assert sample['event_trace_columns'][0]=='board_monotonic_s'
print('PASS: OpenCV stereo reprojection, independent trackers, live bin path and no fixed-seat gate')
