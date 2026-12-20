"""Feed already consented RGB/landmark evidence for a bounded live-DVS test.

No RGB camera is opened and no new images/events are saved. Performance logs
from this trial describe replayed RGB plus live DVS, not face accuracy.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import struct
import time
import numpy as np

parser=argparse.ArgumentParser()
parser.add_argument('session',type=Path)
parser.add_argument('--source',type=Path,required=True)
parser.add_argument('--seconds',type=int,default=35)
args=parser.parse_args()
if not 5<=args.seconds<=60:raise ValueError('Expected bounded test duration')
spec=importlib.util.spec_from_file_location('replay_rgb_codec',Path.home()/'.e850-dual/dual-hdmi.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
codec=module.ProjectJPEG(Path.home()/'.e850-star/libturbojpeg.so.0')
with np.load(args.source,allow_pickle=False) as data:
    payload=data['ov_jpeg_bytes'].copy();offsets=data['ov_jpeg_offsets'].copy()
    landmarks=data['ov_landmarks'].copy()
images=[codec.decode(payload[a:b].tobytes(),640,480) for a,b in zip(offsets[:-1],offsets[1:])]
codec.close()
frames=args.session/'frames'

def atomic(name,content):
    temporary=frames/(name+'.replay-next')
    temporary.write_bytes(content)
    temporary.replace(frames/name)

atomic('ov-profile.json',json.dumps({'profile':'sensor-roi-v1:320,120,1280,960',
    'sensor_roi':[320,120,1280,960],'benchmark_recorded_rgb':True}).encode())
started=time.monotonic();n=0
try:
    while time.monotonic()-started<args.seconds and not (args.session/'stopped').exists():
        index=(n//6)%len(images)
        sequence=round(time.monotonic()*1000)&0xffffffff
        atomic('ov.bgr',struct.pack('!I',sequence)+images[index])
        if n%9==0:
            points=landmarks[index]
            if np.isfinite(points).all():
                box=np.r_[points.min(0)-5,points.max(0)+5].tolist()
                atomic('face.json',json.dumps({'sequence':sequence,'landmarks':points.tolist(),
                    'bbox':box,'gaze':[0,0],'recorded_rgb_benchmark':True}).encode())
        n+=1
        time.sleep(max(0,started+n/30-time.monotonic()))
finally:
    (frames/'stop').touch()
print(f'BENCHMARK recorded RGB frames={n}, seconds={time.monotonic()-started:.2f}',flush=True)
