"""Profile saved real DVS grids without opening any camera or display."""
import argparse
import ctypes
import importlib.util
import json
from pathlib import Path
import time
import types
import zlib
import numpy as np

parser=argparse.ArgumentParser()
parser.add_argument('recording',type=Path)
parser.add_argument('--module',type=Path,default=Path(__file__).with_name('dual-hdmi.py'))
parser.add_argument('--calibration',type=Path)
args=parser.parse_args()
spec=importlib.util.spec_from_file_location('fusion_replay_target',args.module)
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
with np.load(args.recording,allow_pickle=False) as data:
    payload=data['dvs_zlib_bytes'].copy()
    offsets=data['dvs_zlib_offsets'].copy()
    grids=[np.frombuffer(zlib.decompress(payload[a:b].tobytes()),'<u4').reshape(2,120,160).copy()
           for a,b in zip(offsets[:-1],offsets[1:])]
    times=data['dvs_dequeue_monotonic_s'].copy()
    states=data['dvs_bin_state'].copy()
    frame_times=data['ov_compositor_monotonic_s'].copy()
    landmarks=data['ov_landmarks'].copy()
flipped=True

class Method:
    def __init__(self,callback):self.callback=callback
    def __call__(self,*args):return self.callback(*args)

class Native:
    def __init__(self):
        self.pending=None
        self.dvs_act_bin=Method(self.bin)
        self.dvs_surface=Method(lambda *a:0)
    def bin(self,pointer,address):
        if self.pending is None:return 0
        i=self.pending;self.pending=None
        state=ctypes.cast(pointer,ctypes.POINTER(module.EventBin)).contents
        for key,value in zip(('t0','tu','out','start','last','flags','step','gap'),states[i]):
            setattr(state,key,int(value))
        array=np.ctypeslib.as_array((ctypes.c_uint32*(2*120*160)).from_address(address))
        # The archive grids were already vertically flipped into display coordinates.
        array[:]=grids[i][:,::-1,:].ravel()
        return 1

output={}
for mode in ('full','without_global_blobs'):
    native=Native()
    fusion=module.StereoEventFusion(native,args.recording.parent,True,(640,480),
                                    'sensor-roi-v1:320,120,1280,960')
    if args.calibration:fusion.stereo_config=args.calibration
    fusion.publish=lambda *a:None
    fusion.stats_at=float(times[-1])+100
    fusion.reload(float(times[0]))
    if fusion.mapper is None:raise RuntimeError('Stereo calibration unavailable')
    work={key:[] for key in ('global_blobs','region_tracking','follow_masks','fine_motion')}
    for obj,name,key in ((fusion.blobs,'step','global_blobs'),
                         (fusion.region_tracker,'step','region_tracking'),
                         (fusion,'_follow_events','follow_masks'),
                         (fusion.fine_motion,'step','fine_motion')):
        original=getattr(obj,name)
        def timed(*a,_fn=original,_key=key,**kw):
            start=time.perf_counter()
            result=_fn(*a,**kw)
            work[_key].append((time.perf_counter()-start)*1000)
            return result
        setattr(obj,name,timed)
    if mode=='without_global_blobs':fusion.blobs.step=lambda *a:None
    durations=[];last_frame=-1
    for i,now in enumerate(times):
        now=float(now)
        ready=np.flatnonzero(frame_times<=now)
        fi=int(ready[-1]) if len(ready) else 0
        if fi!=last_frame:
            fusion.landmarks(types.SimpleNamespace(points=landmarks[fi],anchor_at=now),now)
            last_frame=fi
        native.pending=i
        start=time.perf_counter();fusion.poll(now)
        durations.append((time.perf_counter()-start)*1000)
    output[mode]=dict(bins=len(grids),tracked_bins=fusion.tracked_bins,
        total_cpu_ms=sum(durations),bin_cpu_p50_ms=float(np.median(durations)),
        bin_cpu_p95_ms=float(np.percentile(durations,95)),
        ancillary_ms={key:sum(values) for key,values in work.items()},
        interpretation='Camera-free CPU replay; excludes driver, streaming, HDMI and RGB tracking')
print(json.dumps(output,indent=2))
