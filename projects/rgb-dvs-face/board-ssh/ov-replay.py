"""Approved saved inputs through OV transport; no camera is opened."""
import os,runpy,struct,sys,time
from pathlib import Path
import numpy as np
BASE=Path('/tmp/ondevice-ssh/onboard')
os.sched_setaffinity(0,{0,1})
JPEG=runpy.run_path(str(BASE/'jpeg-codec.py'))['ProjectJPEG']
codec=JPEG('/tmp/ondevice-ssh/libturbojpeg.so.0')
with np.load(BASE/'replay-inputs.npz') as data:images=data['images']
packets=[codec.encode(image.tobytes(),640,480,85) for image in images]
started=time.monotonic();sequence=int(started*1000)&0x7fffffff;count=0
try:
    while True:
        now=time.monotonic();jpeg=packets[int((now-started)//10)%len(packets)]
        packet=b'OVR3'+struct.pack('!HH4H',640,480,320,120,1280,960)+jpeg
        if os.environ.get('OV_ONBOARD')=='1':
            p=BASE/'onboard-input.next';p.write_bytes(struct.pack('!I',sequence+count)+jpeg)
            p.replace(BASE/'onboard-input.bin')
        sys.stdout.buffer.write(struct.pack('!II',sequence+count,len(packet))+packet)
        sys.stdout.buffer.flush();count+=1
        time.sleep(max(0,started+count/30-time.monotonic()))
finally:codec.close()
