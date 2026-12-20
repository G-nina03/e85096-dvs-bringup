"""Convert one actual 1080p RAW sample without opening the camera."""
from pathlib import Path
import numpy as np

base=Path('/tmp/ondevice-ssh')
a=np.frombuffer((base/'ov1080-sample.raw').read_bytes(),'<u2').reshape(1080,1920)
print('raw-range',int(a.min()),int(a.max()),'within10bit',float((a<=1023).mean()),flush=True)
a=a & 1023
b=a[0::2,0::2]
g=(a[0::2,1::2]+a[1::2,0::2])>>1
r=a[1::2,1::2]
means=[max(float(c.mean())-16,1) for c in (r,g,b)]
top=max(float(np.percentile(g,99.5))-16,8)
v=np.clip(np.arange(1024,dtype=np.float32)-16,0,None)
lr,lg,lb=[(np.clip(v*(sum(means)/3/m)/top,0,1)**(1/2.2)*255).astype(np.uint8) for m in means]
bgr=np.stack((lb[b],lg[g],lr[r]),axis=-1)[:,::-1]
np.savez_compressed(base/'ov1080-preview.npz',rgb=bgr)
