"""Exercise the direct XRGB JPEG path on ARM without opening any camera."""
import ctypes
import runpy
import numpy as np
import os
import json
from pathlib import Path
import tempfile
import time

api=runpy.run_path('/home/ina/.e850-dual/dual-hdmi.py',run_name='codec_check')
codec=api['ProjectJPEG']('/home/ina/.e850-star/libturbojpeg.so.0')
try:
    surface=np.full((1080,1920),0xff12a0e8,np.uint32)
    data=api['HdmiVideoCapture'].encode(codec,surface)
    w,h,sub,col=(ctypes.c_int() for _ in range(4))
    assert codec.lib.tjDecompressHeader3(codec.decoder,data,len(data),ctypes.byref(w),
        ctypes.byref(h),ctypes.byref(sub),ctypes.byref(col))==0
    assert (w.value,h.value)==(1920,1080)
    decoded=ctypes.create_string_buffer(w.value*h.value*3)
    assert codec.lib.tjDecompress2(codec.decoder,data,len(data),decoded,w.value,
        w.value*3,h.value,1,2048|256)==0
    assert max(abs(int(a)-b) for a,b in zip(decoded.raw[:3],(232,160,18)))<5
    print('ARM HDMI XRGB -> 1920x1080 JPEG -> BGR round trip OK',len(data),flush=True)
finally: codec.close()

# A root display writer must publish artifacts readable by the ina SSH reader.
with tempfile.TemporaryDirectory(dir='/home/ina/.e850-star') as folder:
    root=Path(folder);frames=root/'frames';frames.mkdir()
    gid=__import__('pwd').getpwnam('ina').pw_gid
    os.chown(frames,-1,gid)
    capture=api['HdmiVideoCapture'](root)
    capture.request.write_text('{"duration_s":5,"fps":15}')
    capture.poll(surface,100)
    time.sleep(.05)
    capture.poll(surface,105)
    capture.close()
    state=json.loads((frames/'hdmi-video.status.json').read_text())
    assert state['state']=='complete',state
    for name in ('hdmi-video.status.json',state['file'],state['metadata']):
        st=(frames/name).stat()
        assert st.st_gid==gid and st.st_mode&0o040
    print('ARM recorder artifacts have ina group read permission',flush=True)
