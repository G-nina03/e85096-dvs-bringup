"""Pixel-exact native vs NumPy renderer, including flipped input and padded output."""
import ctypes, pathlib, runpy, sys, numpy as np
root=pathlib.Path(__file__).resolve().parent
native=ctypes.CDLL(sys.argv[1])
sys.argv=sys.argv[:1]
api=runpy.run_path(str(root/'check-hdmi-layout.py'))
for height,width in [(1080,1920),(720,1280),(540,960)]:
    a=np.full((height,width+7),123,np.uint32);b=a.copy()
    cpu=api['HdmiLayout'](a[:,:width]);fast=api['HdmiLayout'](b[:,:width],native)
    for fresh,stale in [(True,False),(False,False),(True,False),(False,True)]:
        for layout in [cpu,fast]:layout.draw(api['raw'],api['marked'],api['dvs'][::-1],api['fusion'],11,fresh,stale)
        assert np.array_equal(a,b),(height,width,np.count_nonzero(a!=b))
print('PASS: native renderer exact pixels, negative stride, padding, stale/dirty HUD')

# Check bulk copy keeps padded destination bytes intact.
native.copy_xrgb.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_size_t,ctypes.c_size_t]
a=np.arange(31*47,dtype=np.uint32).reshape(31,47)
b=np.full((31,52),123,np.uint32)
native.copy_xrgb(a.ctypes.data,b.ctypes.data,47,31,a.strides[0],b.strides[0])
assert np.array_equal(a,b[:,:47]) and np.all(b[:,47:]==123)
print('PASS: bulk output copy and padded stride')
api['HdmiLayout'].__init__.__globals__['fusion_text']=runpy.run_path(str(root/'dual-hdmi.py'),run_name='render_test')['fusion_text']
# Nose overlay agrees with the original CPU layout and cleans up between RGB frames.
api['fusion'].status='LOCAL EVENT BURSTS'
api['fusion'].nose=dict(polygon=[[280,190],[340,190],[340,260],[280,260]],active=True,candidate=True,ratio=12.3)
a=np.zeros((1080,1920),np.uint32);b=a.copy()
cpu=api['HdmiLayout'](a);fast=api['HdmiLayout'](b,native)
for layout in [cpu,fast]:layout.draw(api['raw'],api['marked'],api['dvs'],api['fusion'],10.12,True,False)
assert np.array_equal(a,b)
api['fusion'].nose=None
for layout in [cpu,fast]:layout.draw(api['raw'],api['marked'],api['dvs'],api['fusion'],10.12,False,False)
assert np.array_equal(a,b)
reference=np.zeros_like(a);layout=api['HdmiLayout'](reference)
layout.draw(api['raw'],api['marked'],api['dvs'],api['fusion'],10.12,True,False)
assert np.array_equal(a,reference),'nose overlay was not fully erased'
print('PASS: nose priority overlay and dirty-region cleanup')
# Priority HUD is updated on the existing RGB surface before any RGB repaint.
api['fusion'].status='LOCAL EVENT BURSTS'
api['fusion'].active=np.zeros(3,bool)
api['fusion'].urgent_candidate=[False,False,False]
api['fusion'].observed_monotonic=10.12
screen=np.zeros((1080,1920),np.uint32);early=api['HdmiLayout'](screen)
early.draw(api['raw'],api['marked'],api['dvs'],api['fusion'],10.12,True,False)
api['fusion'].active=np.array([True,False,False]);api['fusion'].urgent_candidate=[True,False,False]
assert early.draw_priority(api['fusion'],10.12)
reference=np.zeros_like(screen);expected=api['HdmiLayout'](reference)
expected.draw(api['raw'],api['marked'],api['dvs'],api['fusion'],10.12,True,False)
assert np.array_equal(screen,reference)
api['fusion'].observed_monotonic=9.5
before=screen.copy();assert not early.draw_priority(api['fusion'],10.12)
assert np.array_equal(screen,before)
print('PASS: early large-change HUD matches complete draw and rejects stale updates')
