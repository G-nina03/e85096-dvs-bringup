"""Check real-size RAW ROI ownership, dimensions/mirror, and CNN coordinates."""
import ast
from contextlib import redirect_stdout
import io
from pathlib import Path
import queue
import struct
import sys
import threading
import time
import zlib
import cv2
import numpy as np

root=Path(__file__).resolve().parents[1]
def extract(path,name,namespace):
    tree=ast.parse(path.read_text())
    node=next(n for n in tree.body if getattr(n,'name',None)==name)
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),namespace)

stream=io.BytesIO()
ns=dict(queue=queue,threading=threading,time=time,zlib=zlib,struct=struct,sys=sys,
        RAW_ROI=(320,120,1280,960),PROFILE='test1080',stream=stream,
        SENSOR_CROP=False,SENSOR_ROI=(320,120,1280,960))
class TestCodec:
    def __init__(self,path): pass
    def encode(self,pixels,w,h): return zlib.compress(pixels)
ns['ProjectJPEG']=TestCodec
extract(root/'board-ssh/ov-stream.py','create_sender',ns)
class Base:
    def update_luts(self,r,g,b):
        values=np.arange(1024,dtype=np.uint32)&255
        self.luts=values,values<<8,values<<16
sender=ns['create_sender'](Base)(1920,1080)
y,x=np.indices((1080,1920))
raw=bytearray((((y//2)+(x//2))&255).astype('<u2').tobytes())
sender.show(raw)
raw[:]=bytes(len(raw))
deadline=time.monotonic()+3
while not sender.sent and time.monotonic()<deadline:
    time.sleep(.005)
sequence,size=struct.unpack('!II',stream.getvalue()[:8])
assert stream.getvalue()[8:12]==b'OVR3'
assert struct.unpack('!HH',stream.getvalue()[12:16])==(640,480)
image=np.frombuffer(zlib.decompress(stream.getvalue()[24:8+size]),np.uint8).reshape(480,640,3)
assert image[0,0].tolist()==[91]*3, image[0,0]
assert image[-1,-1].tolist()==[187]*3, image[-1,-1]
assert image.nbytes==921600
print('PASS: 1920x1080 RAW -> even-phase 1280x960 ROI -> mirrored 640x480 BGR; DMA ownership')

ns=dict(time=time,cv2=cv2,np=np,redirect_stdout=redirect_stdout,io=io)
extract(root/'OpenFace-3.0/live_com5.py','infer',ns)
class Detector:
    def detect_faces(self,frame):
        assert frame.shape==(240,320,3)
        return np.array([[100,60,200,180,.99]],np.float32),None
class Aligner:
    def detect_landmarks(self,frame,boxes):
        assert frame.shape==(480,640,3)
        assert np.allclose(boxes[0,:4],[200,120,400,360])
        return (np.ones((98,2))*200,)
class Tensor:
    def __init__(self,size): self.size=size
    def detach(self): return self
    def cpu(self): return self
    def numpy(self): return np.zeros(self.size)
class Predictor:
    def predict(self,frame):
        assert frame.shape==(240,200,3)
        return None,Tensor(2),Tensor(8)
result=ns['infer'](np.zeros((480,640,3),np.uint8),1,Detector(),Aligner(),Predictor(),timings=[])
assert result['bbox']==[200,120,400,360] and len(result['landmarks'])==98
print('PASS: bounded RetinaFace input; STAR receives detailed source; returned coordinates match HDMI')
