"""Native ARM codec smoke check, no device access."""
from pathlib import Path
import runpy
import time
import numpy as np

base=Path(__file__).resolve().parent
Codec=runpy.run_path(str(base/'jpeg-codec.py'))['ProjectJPEG']
codec=Codec(base/'libturbojpeg.so.0')
y,x=np.indices((480,640))
image=np.stack((x%200+20,y%200+20,((x+y)//4)%200+20),axis=-1).astype(np.uint8)
started=time.monotonic()
jpeg=codec.encode(image.tobytes(),640,480)
encoded=time.monotonic()
decoded=codec.decode(jpeg,640,480)
ended=time.monotonic()
assert len(decoded)==640*480*3
error=np.abs(np.frombuffer(decoded,np.uint8).astype(float)-image.ravel()).mean()
assert error<8,error
try:
    codec.decode(jpeg,320,240)
    raise AssertionError('mismatched geometry not rejected')
except ValueError:
    pass
codec.close()
print('ARM_JPEG_OK',len(jpeg),'bytes; encode_ms',round((encoded-started)*1000,2),
      'decode_ms',round((ended-encoded)*1000,2),'mean_abs_error',round(error,2))
