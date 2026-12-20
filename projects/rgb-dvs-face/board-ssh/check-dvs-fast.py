"""Numerical equivalence and actual concurrent FIFO preparation under stalls."""
import ctypes,runpy,sys,pathlib,tempfile,time
import numpy as np
from concurrent.futures import ThreadPoolExecutor
import importlib.util
root=pathlib.Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('fast_check_target',root/'dual-hdmi.py')
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
api=vars(module)
kernels=api['FastDvsKernels'](sys.argv[1]);rng=np.random.default_rng(120)
# Preserve the Python reference before enabling native dispatch.
for _ in range(250):
    center=rng.uniform([0,0],[960,720]);angles=np.sort(rng.uniform(0,2*np.pi,4))
    polygon=center+np.column_stack([np.cos(angles),np.sin(angles)])*rng.uniform(5,130,(4,1))
    expected=api['polygon_mask'](polygon)
    assert np.array_equal(expected,kernels.polygon(polygon))
raw=rng.integers(0,2**32,(2,120,160),np.uint32)
assert np.array_equal(kernels.sum(raw),raw.sum(axis=0,dtype=np.uint64))
reference=api['EventRegionTracker']();native=api['EventRegionTracker']()
regions=[np.array([[x,210],[x+40,210],[x+40,250],[x,250]],float) for x in (330,480,630)]
reference.anchor(regions,1);native.anchor(regions,1)
globals_=api['polygon_mask'].__globals__
with ThreadPoolExecutor(max_workers=2) as pool:
    for n in range(180):
        grid=rng.integers(0,100,(120,160),np.uint64)
        if n%7==0:grid.fill(1)
        if n%11==0:grid.fill(0)
        when=1.02+n*.02;global_motion=n%19==0
        globals_['_FAST_DVS']=None;globals_['_DVS_FEATURE_POOL']=None
        reference.step(grid,when,global_motion)
        globals_['_FAST_DVS']=kernels;globals_['_DVS_FEATURE_POOL']=pool if n%2 else None
        native.step(grid,when,global_motion)
        for name in ['centers','velocity','displacement','event_strength','last_centroid','common_velocity','relative_velocity']:
            assert np.allclose(getattr(reference,name),getattr(native,name),atol=1e-8,equal_nan=True),name
globals_['_FAST_DVS']=None;globals_['_DVS_FEATURE_POOL']=None
with tempfile.TemporaryDirectory(dir=root) as tmp:
    ring=api['DvsBinRing'](pathlib.Path(tmp)/'ring',True)
    source=api['ParallelDvsSource'](ring,kernels,2,delay_first=.5);source.start()
    state=api['EventBin']();out=np.empty((2,120,160),np.uint32)
    try:
        for i in range(1,13):
            ring.push(api['EventBin'](cur=i,step=20000),np.full_like(out,i),time.monotonic())
        # With first job blocked, another CPU worker must complete a later frame.
        deadline=time.monotonic()+2
        while not source.is_ready(1) and time.monotonic()<deadline:time.sleep(.002)
        assert source.is_ready(1) and not source.is_ready(0),'no actual concurrent preparation'
        ids=[];deadline=time.monotonic()+4
        while len(ids)<12 and time.monotonic()<deadline:
            result=source.pop(ctypes.byref(state),out.ctypes.data)
            if result==1:
                ids.append(state.cur);assert np.all(source.prepared==state.cur*2)
            else:time.sleep(.002)
        assert ids==list(range(1,13)),ids
        assert source.high_water<=4 and ring.counters()[2]==0 and len(source.worker_ids)==2
        ring.reset();deadline=time.monotonic()+1
        while time.monotonic()<deadline:
            if source.pop(ctypes.byref(state),out.ctypes.data)==2:break
            time.sleep(.002)
        else:raise AssertionError('reset was lost')
        # Force a raw ring overrun while result consumption is stalled.
        for i in range(65):ring.push(api['EventBin'](cur=200+i,step=20000),np.full_like(out,42),time.monotonic())
        assert source.pop(ctypes.byref(state),out.ctypes.data)==2
        recovered=[];deadline=time.monotonic()+4
        while len(recovered)<64 and time.monotonic()<deadline:
            result=source.pop(ctypes.byref(state),out.ctypes.data)
            if result==1:
                recovered.append(state.cur);assert np.all(source.prepared==84)
            else:time.sleep(.002)
        assert recovered==list(range(201,265)),recovered
    finally:source.close();ring.close()
print('PASS: native polygons/counts/tracker exact, 2-worker concurrency, ordered commit, bounded queue, reset and shutdown')

