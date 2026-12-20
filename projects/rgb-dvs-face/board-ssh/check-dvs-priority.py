"""A one-bin local surge can appear before two-bin confirmation; stale/glare cannot."""
import ctypes,importlib.util,pathlib,sys,tempfile,time,types,json
import numpy as np
root=pathlib.Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('priority_check',root/'dual-hdmi.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
module.enable_fast_dvs(sys.argv[1])
class Method:
    def __init__(self,fn):self.fn=fn
    def __call__(self,*args):return self.fn(*args)
class Native:
    def __init__(self):
        self.pending=None;self.sequence=0;self.dvs_act_bin=Method(self.pop);self.dvs_surface=Method(lambda *a:0)
    def pop(self,pointer,address):
        if self.pending is None:return 0
        self.sequence+=1
        state=ctypes.cast(pointer,ctypes.POINTER(module.EventBin)).contents
        state.cur=self.sequence;state.step=20000
        ctypes.memmove(address,self.pending.ctypes.data,self.pending.nbytes);self.pending=None
        return 1
with np.load(root.parent/'calibration/face-current-002.npz') as data:points=data['points'].copy()
with tempfile.TemporaryDirectory(dir=root) as tmp:
    for part in range(4):
        native=Native();engine=module.StereoEventFusion(native,pathlib.Path(tmp),True,(640,480),'sensor-roi-v1:320,120,1280,960')
        engine.low_latency=True;engine.global_blob_tracking=False;engine.max_bins_per_poll=1;engine.publish=lambda *a:None
        engine.stereo_config=root.parent/'calibration/stereo-tablet-20261219/stereo-candidate.json'
        engine.reload(time.monotonic());engine.bin_time=lambda:when
        for i in range(62):
            when=time.monotonic()
            if i%10==0:engine.landmarks(types.SimpleNamespace(points=points,anchor_at=when),when)
            display=np.ones((2,120,160),np.uint32)
            if i==60:
                mask=engine.rois[3][part] if part<3 else module.polygon_mask(engine.mapper.project(engine.nose_region_rgb,engine.depth_mm))
                display[:,mask]=100
            native.pending=display[:,::-1].copy();engine.poll(when)
            payload=module.process_ui_payload(engine,when)
            if i==59:
                assert not any(payload['active']) and not payload['nose']['active']
            if i==60:
                if part<3:
                    assert payload['urgent_candidate'][part] and not payload['confirmed_active'][part],payload
                else:
                    assert payload['nose']['candidate'] and payload['nose']['active'],payload
                stale=module.process_ui_payload(engine,when-.3)
                assert not any(stale['urgent_candidate']) and stale['nose'] is None
        when=time.monotonic();native.pending=np.full((2,120,160),100,np.uint32);engine.poll(when)
        glare=module.process_ui_payload(engine,when)
        assert engine.global_activity and not any(glare['urgent_candidate']) and glare['nose'] is None
print('PASS: each eye/mouth/nose one-bin priority, independent confirmed state, quiet/glare/stale suppression')
