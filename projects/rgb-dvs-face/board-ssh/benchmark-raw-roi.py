"""Conversion-only ROI comparison on the original E850 board.

Input is a synthetic BGGR mosaic reconstructed from the saved RGB scene, not a
new sensor capture. It measures compute cost, not true detail or live latency.
No camera/device is opened or reconfigured. Single sequential worker.
"""
import json
from pathlib import Path
import time
import zlib

import numpy as np

base = Path(__file__).resolve().parent
with np.load(base/'fusion-snapshot.npz', allow_pickle=False) as data:
    bgr = data['rgb'][:, ::-1].copy()  # undo preview mirror for synthetic BGGR
image = np.repeat(np.repeat(bgr, 2, 0), 2, 1).astype(np.uint16) * 4
raw = np.empty((480,640),np.uint16)
raw[0::2,0::2] = image[0::2,0::2,0]
raw[0::2,1::2] = image[0::2,1::2,1]
raw[1::2,0::2] = image[1::2,0::2,1]
raw[1::2,1::2] = image[1::2,1::2,2]
buffer = raw.tobytes()
# Same proposed view as preview ROI x96,y0,w160,h120 after horizontal mirror.
ROI = (slice(0,240),slice(128,448))


def luts(r,g,b):
    means = [max(float(c.mean())-16,1.0) for c in (r,g,b)]
    top = max(float(np.percentile(g,99.5))-16,8.0)
    v = np.clip(np.arange(1024,dtype=np.float32)-16,0,None)
    red,green,blue = [(np.clip(v*(sum(means)/3/m)/top,0,1)**(1/2.2)*255).astype(np.uint32) for m in means]
    return blue | 0xff000000, green << 8, red << 16


def half(raw, lookup):
    blue = raw[0::2,0::2]
    green = (raw[0::2,1::2]+raw[1::2,0::2]) >> 1
    red = raw[1::2,1::2]
    if lookup is None:
        lookup = luts(red,green,blue)
    lb,lg,lr = lookup
    pixels = (lb[blue] | lg[green] | lr[red]).astype('<u4',copy=False)
    return pixels.view('u1').reshape(*pixels.shape,4)[:,:,:3], lookup


def full(raw, lookup):
    p = np.pad(raw,1,mode='reflect')
    n,s,w,e = p[:-2,1:-1],p[2:,1:-1],p[1:-1,:-2],p[1:-1,2:]
    cross = (n+s+w+e) >> 2
    diag = (p[:-2,:-2]+p[:-2,2:]+p[2:,:-2]+p[2:,2:]) >> 2
    horizontal,vertical = (w+e)>>1,(n+s)>>1
    blue,green,red = [np.empty_like(raw) for _ in range(3)]
    blue[0::2,0::2]=raw[0::2,0::2]; blue[0::2,1::2]=horizontal[0::2,1::2]
    blue[1::2,0::2]=vertical[1::2,0::2]; blue[1::2,1::2]=diag[1::2,1::2]
    red[1::2,1::2]=raw[1::2,1::2]; red[0::2,1::2]=vertical[0::2,1::2]
    red[1::2,0::2]=horizontal[1::2,0::2]; red[0::2,0::2]=diag[0::2,0::2]
    green[0::2,1::2]=raw[0::2,1::2]; green[1::2,0::2]=raw[1::2,0::2]
    green[0::2,0::2]=cross[0::2,0::2]; green[1::2,1::2]=cross[1::2,1::2]
    if lookup is None:
        lookup=luts(red,green,blue)
    lb,lg,lr=lookup
    pixels=(lb[blue] | lg[green] | lr[red]).astype('<u4',copy=False)
    return pixels.view('u1').reshape(*pixels.shape,4)[:,:,:3],lookup


cases={
    'current_full640_half_rgb320':(False,False,False),
    'crop_raw320_half_rgb160':(True,False,False),
    'crop_raw320_bilinear_rgb320':(True,True,False),
    'crop_raw320_bilinear_rgb256':(True,True,True),
}
lookups={key:None for key in cases}
times={key:[] for key in cases}
outputs={}
for index in range(110):
    # Round robin avoids measuring all baseline trials before all ROI trials.
    for name,(cropped,bilinear,small) in cases.items():
        started=time.perf_counter()
        array=np.frombuffer(buffer,'<u2').reshape(480,640)
        # Mask only the area that will actually be converted.
        array=(array[ROI] if cropped else array) & 1023
        lookup=None if index%30==0 else lookups[name]
        rgb,lookup=(full if bilinear else half)(array,lookup)
        lookups[name]=lookup
        if small:
            # 5:4 box reduction, separable linear resampling in fixed point.
            yy=np.arange(192)*1.25+.125
            xx=np.arange(256)*1.25+.125
            yi,xi=yy.astype(int),xx.astype(int)
            wy=np.rint((yy-yi)*256).astype(np.uint16)
            wx=np.rint((xx-xi)*256).astype(np.uint16)
            middle=((rgb[:,xi].astype(np.uint16)*(256-wx)[None,:,None]
                     +rgb[:,xi+1].astype(np.uint16)*wx[None,:,None])>>8)
            rgb=((middle[yi]*(256-wy)[:,None,None]+middle[yi+1]*wy[:,None,None])>>8).astype(np.uint8)
        output=rgb[:,::-1].tobytes()
        elapsed=(time.perf_counter()-started)*1000
        if index>=10:
            times[name].append(elapsed)
        outputs[name]=(rgb.shape,output)
report={'input':'synthetic BGGR from saved RGB scene; conversion-only; active camera streaming concurrently',
        'samples_per_case':100,'results':{}}
for name,values in times.items():
    shape,pixels=outputs[name]
    compressed=[]
    for _ in range(15):
        started=time.perf_counter()
        packed=zlib.compress(pixels,1)
        compressed.append((time.perf_counter()-started)*1000)
    report['results'][name]={'convert_median_ms':round(float(np.median(values)),2),
                            'convert_p95_ms':round(float(np.percentile(values,95)),2),
                            'output_shape':list(shape),'bgr_bytes':len(pixels),
                            'zlib1_median_ms':round(float(np.median(compressed)),2),
                            'zlib1_bytes':len(packed)}
(base/'raw-roi-benchmark.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report),flush=True)
