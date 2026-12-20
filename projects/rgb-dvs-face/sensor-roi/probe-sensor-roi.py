"""Bounded real sensor-ROI validation through the existing V4L2 capture path."""
import argparse
import errno
import hashlib
import json
from pathlib import Path
import sys
import time

parser=argparse.ArgumentParser()
parser.add_argument('--roi',default='320,120,1280,960')
parser.add_argument('--frames',type=int,default=150)
args=parser.parse_args()
x,y,width,height=map(int,args.roi.split(','))
parameters=Path('/sys/module/is_cis_ov5647/parameters')
assert (parameters/'roi_bound').read_text().strip()=='Y'
(parameters/'roi').write_text(args.roi)
before=(parameters/'roi').read_text().strip()
try:
    (parameters/'roi').write_text('1,0,640,480')
    raise AssertionError('invalid Bayer coordinate was accepted')
except OSError as error:
    assert error.errno==errno.EINVAL,error
assert (parameters/'roi').read_text().strip()==before
print('ROI_REJECT_INVALID_OK',flush=True)

capture=Path('/opt/e850-hdmi-runtime/ov5647-cap.py')
source=capture.read_text()
anchor='live = (DvsLive() if a.raw8 else Live(a.W, a.H)) if a.live else None'
assert source.count(anchor)==1
heap="cached = os.open('/dev/dma_heap/system', os.O_RDWR) if a.live and a.raw8 else heap"
assert source.count(heap)==1
source=source.replace(heap,"cached = os.open('/dev/dma_heap/system', os.O_RDWR) if a.live else heap")


class ROIProbe:
    def __init__(self,w,h):
        self.w,self.h=w,h
        self.times=[]
        self.hashes=set()
    def show(self,buf):
        self.times.append(time.monotonic())
        self.hashes.add(hashlib.sha256(buf[:4096]).hexdigest())
        if len(self.times)==1:
            assert (parameters/'roi_applied').read_text().strip()==args.roi
            try:
                (parameters/'roi').write_text('0,0,640,480')
                raise AssertionError('ROI change while sensor open was accepted')
            except OSError as error:
                assert error.errno==errno.EBUSY,error
            assert (parameters/'roi').read_text().strip()==args.roi
            print('ROI_REJECT_OPEN_OK; SENSOR_REGISTER_READBACK_OK',flush=True)
        if len(self.times)==30:
            Path('/tmp/ondevice-ssh/roi-sample.raw').write_bytes(buf[:self.w*self.h*2])
        if len(self.times)%30==0:
            report=dict(roi=[x,y,width,height],frames=len(self.times),
                        callback_fps=(len(self.times)-1)/(self.times[-1]-self.times[0]),
                        raw_bytes_per_frame=self.w*self.h*2,
                        unique_prefixes=len(self.hashes),
                        applied=(parameters/'roi_applied').read_text().strip())
            Path('/tmp/ondevice-ssh/roi-probe-result.json').write_text(json.dumps(report))
            print('SENSOR_ROI_PROBE '+json.dumps(report),flush=True)


sys.argv=[str(capture),'--live','-W',str(width),'-H',str(height),'-n',str(args.frames),'-t','6']
exec(compile(source.replace(anchor,'live = ROIProbe(a.W,a.H)'),str(capture),'exec'))
