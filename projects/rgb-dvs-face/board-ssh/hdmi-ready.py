"""Display a generated readiness pattern. No cameras or image capture."""
import os,mmap,fcntl,struct,runpy
from pathlib import Path
import numpy as np
fd=os.open('/dev/fb0',os.O_RDWR)
info=bytearray(160);fcntl.ioctl(fd,0x4600,info)
w,h,_,virtual,offx,offy,bpp=struct.unpack_from('7I',info)
stride=int(Path('/sys/class/graphics/fb0/stride').read_text())
if bpp!=32 or stride<4*w or virtual<h:raise RuntimeError('Unexpected framebuffer geometry')
memory=mmap.mmap(fd,virtual*stride,mmap.MAP_SHARED,mmap.PROT_READ|mmap.PROT_WRITE)
surface=np.ndarray((h,w),'<u4',buffer=memory,strides=(stride,4))
colors=[0xffeeeeee,0xffffff00,0xff00ffff,0xff00ee00,0xffff00ff,0xffff3333,0xff3366ff]
for i,color in enumerate(colors):surface[:,i*w//7:(i+1)*w//7]=color
surface[h//3:2*h//3,w//10:9*w//10]=0xff101820
api=runpy.run_path('/home/ina/.e850-dual/dual-hdmi.py',run_name='hdmi_ready')
api['fusion_text'](surface,'HDMI READY',w//6,h//2-45,color=0xffffffff,scale=max(2,w//110))
api['fusion_text'](surface,'CAMERAS OFF',w//6,h//2+55,color=0xff55ffaa,scale=max(2,w//200))
for page in range(1,virtual//h):
    np.ndarray((h,w),'<u4',buffer=memory,offset=page*h*stride,strides=(stride,4))[:]=surface
fcntl.ioctl(fd,0x4611,0)
struct.pack_into('II',info,16,0,0)
try:fcntl.ioctl(fd,0x4606,info)
except OSError as error:print('Pan not supported:',error)
print('HDMI_READY_PATTERN %dx%d pages=%d cameras=OFF'%(w,h,virtual//h),flush=True)
os.close(fd)
