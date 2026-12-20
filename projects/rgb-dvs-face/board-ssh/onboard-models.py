"""The existing three OpenFace networks, without PyTorch/OpenCV on the boards."""
import ctypes as ct
from functools import lru_cache
from pathlib import Path
import math
import numpy as np


class Network:
    def __init__(self, directory, name, backend=0, threads=2, precision=0):
        for filename in ('libgcc_s.so.1','libstdc++.so.6'):
            path=Path(directory)/filename
            if path.exists():ct.CDLL(str(path),mode=ct.RTLD_GLOBAL)
        self.lib=ct.CDLL(str(Path(directory)/'libe850-mnn.so'),mode=ct.RTLD_GLOBAL)
        lib=self.lib
        lib.e850_error.restype=ct.c_char_p
        lib.e850_create.argtypes=[ct.c_char_p,ct.c_int,ct.c_int,ct.c_int]
        lib.e850_create.restype=ct.c_void_p
        for method in ('e850_inputs','e850_outputs'):
            getattr(lib,method).argtypes=[ct.c_void_p]
        lib.e850_name.argtypes=[ct.c_void_p,ct.c_int];lib.e850_name.restype=ct.c_char_p
        lib.e850_size.argtypes=[ct.c_void_p,ct.c_int]
        lib.e850_run.argtypes=[ct.c_void_p,ct.POINTER(ct.c_float),ct.c_int]
        lib.e850_read.argtypes=[ct.c_void_p,ct.c_int,ct.POINTER(ct.c_float),ct.c_int]
        lib.e850_close.argtypes=[ct.c_void_p]
        self.handle=lib.e850_create(str(Path(directory)/(name+'.mnn')).encode(),backend,threads,precision)
        if not self.handle: raise RuntimeError(lib.e850_error().decode())
        self.size=lib.e850_inputs(self.handle)
        self.outputs=[(lib.e850_name(self.handle,i).decode(),np.empty(lib.e850_size(self.handle,i),'f4'))
                      for i in range(lib.e850_outputs(self.handle))]

    def run(self, value):
        data=np.ascontiguousarray(value,dtype='f4')
        if data.size!=self.size: raise ValueError('Invalid model input shape')
        if self.lib.e850_run(self.handle,data.ctypes.data_as(ct.POINTER(ct.c_float)),data.size):
            raise RuntimeError(self.lib.e850_error().decode())
        result={}
        for i,(name,output) in enumerate(self.outputs):
            if self.lib.e850_read(self.handle,i,output.ctypes.data_as(ct.POINTER(ct.c_float)),output.size):
                raise RuntimeError('Invalid model output shape')
            result[name]=output.copy()
        return result

    def close(self):
        if self.handle:self.lib.e850_close(self.handle);self.handle=None


@lru_cache(maxsize=32)
def resize_weights(source,target):
    scale=source/target
    support=max(scale,1.)
    center=(np.arange(target,dtype='f8')+.5)*scale-.5
    radius=math.ceil(support)
    index=np.floor(center).astype(int)[:,None]+np.arange(-radius,radius+2)
    weight=np.maximum(1-np.abs(index-center[:,None])/support,0)
    weight[(index<0)|(index>=source)]=0
    weight/=weight.sum(axis=1,keepdims=True)
    return index.clip(0,source-1),weight.astype('f4')


def resize_antialias(image,size=224):
    xi,xw=resize_weights(image.shape[1],size)
    yi,yw=resize_weights(image.shape[0],size)
    along_x=(image[:,xi,:]*xw[None,:,:,None]).sum(axis=2)
    return (along_x[yi,:,:]*yw[:,:,None,None]).sum(axis=1)


def detection_input(image):
    if image.shape!=(480,640,3): raise ValueError('Expected the processing canvas')
    small=((image.astype('u2').reshape(240,2,320,2,3).sum(axis=(1,3))+2)//4).astype('u1')
    return np.ascontiguousarray((small.astype('f4')-np.array([104,117,123],'f4')).transpose(2,0,1)[None])


@lru_cache(maxsize=1)
def priors():
    result=[]
    for stride,sizes in ((8,(16,32)),(16,(64,128)),(32,(256,512))):
        for y in range(math.ceil(240/stride)):
            for x in range(math.ceil(320/stride)):
                for side in sizes:result.append(((x+.5)*stride/320,(y+.5)*stride/240,side/320,side/240))
    return np.asarray(result,'f4')


def decode_detection(output):
    p=priors();loc=output['loc'].reshape(-1,4);conf=output['conf'].reshape(-1,2)[:,1]
    if loc.shape!=p.shape:raise ValueError('Unexpected detector outputs')
    keep=np.nonzero(conf>.02)[0]
    center=p[keep,:2]+loc[keep,:2]*.1*p[keep,2:]
    size=p[keep,2:]*np.exp(loc[keep,2:]*.2)
    boxes=np.column_stack((center-size/2,center+size/2))*np.array([640,480,640,480],'f4')
    landmarks=(p[keep,None,:2]+output['landms'].reshape(-1,5,2)[keep]*.1*p[keep,None,2:])*[640,480]
    scores=conf[keep];order=scores.argsort()[::-1];selected=[]
    while order.size:
        i=order[0];selected.append(i)
        others=order[1:]
        lo=np.maximum(boxes[i,:2],boxes[others,:2]);hi=np.minimum(boxes[i,2:],boxes[others,2:])
        overlap=np.maximum(hi-lo+1,0).prod(axis=1)
        area=(boxes[:,2]-boxes[:,0]+1)*(boxes[:,3]-boxes[:,1]+1)
        iou=overlap/(area[i]+area[others]-overlap)
        order=others[iou<=.4]
    return np.column_stack((boxes[selected],scores[selected],landmarks[selected].reshape(-1,10)))


def choose_face(detections):
    good=detections[detections[:,4]>=.5]
    if not len(good):return None
    return good[np.argmax(np.maximum(good[:,2]-good[:,0],0)*np.maximum(good[:,3]-good[:,1],0))]


def multitask_input(image,box):
    x1,y1,x2,y2=np.asarray(box[:4],int)
    x1,x2=max(0,x1),min(640,x2);y1,y2=max(0,y1),min(480,y2)
    if x2<=x1 or y2<=y1:raise ValueError('Empty face crop')
    rgb=image[y1:y2,x1:x2,::-1].astype('f4')/255
    resized=resize_antialias(rgb)
    return np.ascontiguousarray(((resized-np.array([.485,.456,.406],'f4'))/
        np.array([.229,.224,.225],'f4')).transpose(2,0,1)[None])


def star_input(image,box):
    x1,y1,x2,y2=np.asarray(box[:4],int)
    span=min(x2-x1,y2-y1)*1.05
    if span<=1:raise ValueError('Invalid STAR crop')
    scale=256/span;cx=(x1+x2)/2;cy=(y1+y2)/2
    matrix=np.array([[scale,0,127.5-scale*cx],[0,scale,127.5-scale*cy],[0,0,1]],'f4')
    inv=np.linalg.inv(matrix)
    x=np.rint((np.arange(256)*inv[0,0]+inv[0,2])*32).astype(int)
    y=np.rint((np.arange(256)*inv[1,1]+inv[1,2])*32).astype(int)
    ix,iy=x//32,y//32;fx,fy=x%32,y%32
    total=np.zeros((256,256,3),np.int32)
    for dx,wx in ((0,32-fx),(1,fx)):
        for dy,wy in ((0,32-fy),(1,fy)):
            xx,yy=ix+dx,iy+dy
            valid=(xx[None,:]>=0)&(xx[None,:]<640)&(yy[:,None]>=0)&(yy[:,None]<480)
            pixel=image[yy.clip(0,479)[:,None],xx.clip(0,639)]
            total+=pixel.astype(np.int32)*(wy[:,None]*wx[None,:]*valid)[:,:,None]
    crop=((total+512)>>10).astype('u1')
    return np.ascontiguousarray((crop.astype('f4')/255*2-1).transpose(2,0,1)[None]),inv


def star_points(value,inverse):
    xy=(value.reshape(98,2)+1)*128-.5
    return (np.column_stack((xy,np.ones(98)))@inverse.T)[:,:2].astype('f4')
