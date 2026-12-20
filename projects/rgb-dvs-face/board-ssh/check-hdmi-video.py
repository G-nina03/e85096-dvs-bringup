"""Camera-free: actual JPEG encoding, opt-in gating, timing and bounded queue."""
import ctypes.util
import json
from pathlib import Path
import runpy
import tempfile
import time
import subprocess
import sys

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
api = runpy.run_path(str(HERE/'dual-hdmi.py'),run_name='video_check')
Capture = api['HdmiVideoCapture']
library = ctypes.util.find_library('turbojpeg')
if library:
    codec_factory = lambda: api['ProjectJPEG'](library)
else:
    # This exercises the recorder with real JPEGs when host TurboJPEG is absent.
    class Codec:
        def close(self): pass
    codec_factory = Codec
    def encode(codec,surface):
        bgr = np.stack((surface&255,(surface>>8)&255,(surface>>16)&255),axis=-1).astype('u1')
        ok,data = cv2.imencode('.jpg',bgr,[cv2.IMWRITE_JPEG_QUALITY,75])
        assert ok
        return data.tobytes()
    Capture.encode = staticmethod(encode)

with tempfile.TemporaryDirectory(dir=HERE) as folder:
    directory = Path(folder);frames=directory/'frames';frames.mkdir()
    recorder = Capture(directory,codec_factory)
    surface = np.full((1080,1920),0xff12a0e8,np.uint32)
    recorder.poll(surface,100)
    assert recorder.thread is None and not list(frames.iterdir())
    recorder.request.write_text('{"duration_s":5,"fps":15}')
    for i in range(76):
        surface[:] = 0xff12a0e8 if i%2 else 0xffd03a18
        recorder.poll(surface,100+i/15)
        time.sleep(.004)
    recorder.close()
    status=json.loads((frames/'hdmi-video.status.json').read_text())
    assert status['state']=='complete',status
    meta=json.loads((frames/status['metadata']).read_text())
    data=(frames/status['file']).read_bytes()
    assert len(data)==meta['bytes'] and 2<=len(meta['frames'])<=75
    stamps=[r['monotonic_s'] for r in meta['frames']]
    assert stamps==sorted(stamps) and stamps[-1]-stamps[0]<5
    for row in meta['frames']:
        jpeg=data[row['offset']:row['offset']+row['bytes']]
        image=cv2.imdecode(np.frombuffer(jpeg,'u1'),cv2.IMREAD_COLOR)
        assert image.shape==(1080,1920,3)
        expected=np.array([232,160,18]) if image[0,0,0]>100 else np.array([24,58,208])
        assert np.max(np.abs(image[0,0].astype(int)-expected))<5
    assert not list(frames.glob('*.part')) and not recorder.thread.is_alive()
    subprocess.run([sys.executable,'-B',str(HERE/'encode-hdmi-video.py'),
                    str(frames/status['metadata'])],check=True)
    verification=json.loads((frames/status['metadata']).with_suffix('.verification.json').read_text())
    assert verification['streams'][0]['codec_name']=='h264'
    assert verification['streams'][0]['width']==1920
    assert verification['streams'][0]['pix_fmt']=='yuv420p'
    assert abs(float(verification['format']['duration'])-5)<.1
    recorder.request.write_text('{"duration_s":5}')
    recorder.poll(surface,110)
    assert len(list(frames.glob('*.mjpg')))==1 # never silently record again
    bad=directory/'bad';(bad/'frames').mkdir(parents=True)
    invalid=Capture(bad,codec_factory)
    invalid.request.write_text('{"duration_s":999}')
    invalid.poll(surface,120)
    assert invalid.thread is None
    assert json.loads((bad/'frames/hdmi-video.status.json').read_text())['state']=='error'
    print('PASS: opt-in only, full-HD JPEG color, timestamps, bounded queue, one capture/session, invalid request rejection')
