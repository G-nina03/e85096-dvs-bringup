"""Check variable sensor geometry, letterbox fitting and video profile metadata."""
import ast
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import queue
import struct
import sys
import threading
import time
import zlib
import numpy as np

root=Path(__file__).resolve().parents[1]
def extract(file,name,namespace):
    tree=ast.parse(file.read_text())
    node=next(x for x in tree.body if getattr(x,'name',None)==name)
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(file),'exec'),namespace)

stream=io.BytesIO()
ns=dict(queue=queue,threading=threading,time=time,zlib=zlib,struct=struct,sys=sys,
        stream=stream,SENSOR_CROP=True,SENSOR_ROI=(480,180,960,720),
        RAW_ROI=(0,0,960,720),PROFILE='sensor-roi-test')
class TestCodec:
    def __init__(self,path):pass
    def encode(self,pixels,w,h):return zlib.compress(pixels)
ns['ProjectJPEG']=TestCodec
extract(root/'board-ssh/ov-stream.py','create_sender',ns)
class Base:
    def update_luts(self,r,g,b):
        levels=np.arange(1024,dtype=np.uint32)&255
        self.luts=levels,levels<<8,levels<<16
sender=ns['create_sender'](Base)(960,720)
source=bytearray(np.full((720,960),37,dtype='<u2').tobytes())
sender.show(source)
source[:]=bytes(len(source))
deadline=time.monotonic()+3
while not sender.sent and time.monotonic()<deadline:time.sleep(.005)
data=stream.getvalue()
sequence,size=struct.unpack('!II',data[:8])
assert data[8:12]==b'OVR3'
assert struct.unpack('!HH4H',data[12:24])==(480,360,480,180,960,720)
assert zlib.decompress(data[24:8+size])==bytes([37])*(480*360*3)
print('PASS: actual ROI-sized DMA input; JPEG dimensions and sensor ROI metadata; buffer ownership')

ns=dict(OV_WIDTH=640,OV_HEIGHT=480)
extract(root/'board-ssh/dual-hdmi.py','fit_preview',ns)
for w,h,box in ((480,360,[0,0,640,480]),(960,540,[0,60,640,360]),(160,120,[0,0,640,480])):
    pixels=bytes([10,20,30])*(w*h)
    fitted,actual=ns['fit_preview'](pixels,w,h)
    assert actual==box and len(fitted)==640*480*3
    a=np.frombuffer(fitted,np.uint8).reshape(480,640,3)
    x,y,bw,bh=box
    assert np.all(a[y:y+bh,x:x+bw]==[10,20,30])
    if y:assert not a[:y].any() and not a[y+bh:].any()
print('PASS: aspect ratio preserved, receiver-side enlargement, bounded640x480 canvas, letterbox')
