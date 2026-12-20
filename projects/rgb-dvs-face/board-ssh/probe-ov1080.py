"""Bounded 1080p capture check on the COM5 OV board, no framebuffer use."""
from pathlib import Path
import sys
import time
import json

capture=Path('/opt/e850-hdmi-runtime/ov5647-cap.py')
anchor='live = (DvsLive() if a.raw8 else Live(a.W, a.H)) if a.live else None'
source=capture.read_text()
assert source.count(anchor)==1


class CaptureProbe:
    def __init__(self,w,h):
        self.w,self.h=w,h
        self.times=[]
    def show(self,buf):
        self.times.append(time.monotonic())
        if len(self.times)==30:
            Path('/tmp/ondevice-ssh/ov1080-sample.raw').write_bytes(buf[:self.w*self.h*2])
        if len(self.times)%30==0:
            elapsed=self.times[-1]-self.times[0]
            print('OV1080_PROBE '+json.dumps(dict(frames=len(self.times),width=self.w,height=self.h,
                  callback_fps=(len(self.times)-1)/elapsed,elapsed=elapsed)),flush=True)


sys.argv=[str(capture),'--live','-W','1920','-H','1080','-n','180','-t','6']
exec(compile(source.replace(anchor,'live = CaptureProbe(a.W,a.H)'),str(capture),'exec'))
