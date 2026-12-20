"""Synthetic-only WFLW graph and scaled contour continuity; no private samples."""
from pathlib import Path
from types import SimpleNamespace
import runpy
import cv2
import numpy as np

root=Path(__file__).resolve().parent
api=runpy.run_path(str(root/'dual-hdmi.py'),run_name='public_overlay_test')
tracker=api['LandmarkTracker'](root/'unused-overlay.json')
expected=[]
for chain,closed in ((range(33),False),(range(33,42),True),(range(42,51),True),
                     (range(51,55),False),(range(55,60),False),(range(60,68),True),
                     (range(68,76),True),(range(76,88),True),(range(88,96),True)):
    chain=list(chain);expected.extend(zip(chain,chain[1:]))
    if closed:expected.append((chain[-1],chain[0]))
assert set(map(tuple,tracker.edges))==set(expected) and len(tracker.edges)==93
for width,height in ((480,360),(240,180)):
    for shift in (0,.4,.8):
        points=np.full((98,2),(450,400),float)
        points[0],points[1]=(50+shift,50.4),(150+shift,127.8)
        sample=SimpleNamespace(points=points,edges=np.array([[0,1]]),
                               bbox=np.array([300,300,500,450]),gaze=(0,0))
        surface=np.zeros((480,640),np.uint32)
        api['draw_overlay'](surface,sample)
        mask=(surface==0x58ff7d).astype(np.uint8)
        small=cv2.resize(mask,(width,height),interpolation=cv2.INTER_NEAREST)
        assert cv2.connectedComponents(small[:height//2,:width//2],connectivity=8)[0]==2
print('PASS: official WFLW 98-point / 93-edge graph and scaled contour continuity')
