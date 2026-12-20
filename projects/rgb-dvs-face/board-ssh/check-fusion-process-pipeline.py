"""Exercise native-receiver -> subprocess -> UI -> snapshot without cameras."""
import ctypes
import sys,os
import importlib.util
from pathlib import Path
import tempfile
import time
import numpy as np

root=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('real_pipeline',root/'dual-hdmi.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class Method:
    def __init__(self,fn):self.fn=fn
    def __call__(self,*args):return self.fn(*args)

class Native:
    def __init__(self):
        self.start=time.monotonic();self.produced=0
        self.dvs_act_bin=Method(self.bin);self.dvs_surface=Method(lambda *a:0)
        self.color=np.zeros((720,960),np.uint32);self.dvs_frame=Method(self.frame)
    def bin(self,pointer,address):
        if self.produced>=int((time.monotonic()-self.start)/.02):return 0
        self.produced+=1
        state=ctypes.cast(pointer,ctypes.POINTER(module.EventBin)).contents
        state.cur=self.produced;state.step=20000;state.tu=self.produced*20000
        output=np.ctypeslib.as_array((ctypes.c_uint32*(2*120*160)).from_address(address))
        output[:]=1
        return 1
    def frame(self,width,height,stride):
        for ptr,value in ((width,960),(height,720),(stride,3840)):
            ctypes.cast(ptr,ctypes.POINTER(ctypes.c_int)).contents.value=value
        return self.color.ctypes.data

class Evidence:
    started=None
    def __init__(self):self.closed=0
    def poll(self,*a):pass
    def on_bin(self,*a):pass
    def finish(self):self.closed+=1

with tempfile.TemporaryDirectory(dir=root) as temporary:
    path=Path(temporary);frames=path/'frames';frames.mkdir();(path/'display.log').touch()
    (frames/'analysis-calibration.json').write_bytes(
        (root.parent/'calibration/stereo-tablet-20261219/stereo-candidate.json').read_bytes())
    if '--fast' in sys.argv:
        (frames/'dvs-fast').touch()
        os.environ['E850_DVS_FAST_LIBRARY']=sys.argv[sys.argv.index('--fast')+1]
    native=Native();engine=module.StereoEventFusion(native,path,True,(640,480),'sensor-roi-v1:320,120,1280,960')
    evidence=Evidence();pipeline=module.FusionProcess(engine,evidence,program=root/'dual-hdmi.py')
    pipeline.configure({'profile':'sensor-roi-v1:320,120,1280,960'},True)
    with np.load(root.parent/'calibration/face-current-002.npz') as data:points=data['points'].copy()
    image=np.zeros((480,640,3),np.uint8)
    pipeline.submit_frame(1,image,points,time.monotonic());pipeline.start()
    try:
        # Deliberately block the RGB-side caller. Receiving and analysis must proceed.
        time.sleep(.8)
        assert pipeline.error is None,pipeline.error
        assert native.produced>=30
        view=pipeline.view
        assert view.bins>=25 and view.rois is not None,vars(view)
        assert pipeline.ring.counters()[2]==0
        (frames/'fusion-snapshot.request').touch()
        pipeline.request_snapshot(image,points,np.zeros((1080,1920),np.uint32))
        deadline=time.monotonic()+4
        while (frames/'fusion-snapshot.request').exists() and time.monotonic()<deadline:
            assert pipeline.error is None,pipeline.error
            time.sleep(.02)
        assert not (frames/'fusion-snapshot.request').exists()
        with np.load(frames/'fusion-snapshot.npz') as data:
            assert data['points'].shape==(98,2)
            assert data['event_trace_20ms'].shape[1]==23
    finally:pipeline.close();pipeline.close()
    assert evidence.closed==1 and pipeline.process.returncode==0
print('PASS: separate receiver/analysis process, progress during RGB stall, immutable UI and snapshot round trip')
