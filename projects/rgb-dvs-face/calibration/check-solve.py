"""Exercise circle matching and held-out stereo reprojection on synthetic poses."""
import json
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

from solve import object_points, solve, detect_rgb, detect_events

root=Path(__file__).resolve().parent
rng=np.random.default_rng(20261219)
points=object_points()
Krgb=np.array([[650,0,320],[0,650,240],[0,0,1.]],float)
Kdvs=np.array([[480,0,240],[0,480,180],[0,0,1.]],float)
relative_rot,_=cv2.Rodrigues(np.array([.02,-.035,.012]))
baseline=np.array([[58.],[3.],[1.]])
with tempfile.TemporaryDirectory(prefix='check-stereo-',dir=root) as temp:
    folder=Path(temp)
    for i in range(16):
        angles=np.array([rng.uniform(-.2,.2),rng.uniform(-.24,.24),
                         rng.uniform(-.1,.1)])
        rot,_=cv2.Rodrigues(angles)
        xyz=np.array([[-63.+rng.uniform(-45,45)],[-90.+rng.uniform(-35,35)],
                      [rng.uniform(480,760)]])
        rr,_=cv2.Rodrigues(rot)
        er,_=cv2.Rodrigues(relative_rot@rot)
        ey=relative_rot@xyz+baseline
        rp,_=cv2.projectPoints(points,rr,xyz,Krgb,None)
        dp,_=cv2.projectPoints(points,er,ey,Kdvs,None)
        rgb=np.full((480,640,3),255,np.uint8)
        dvs=np.zeros((360,480),np.uint8)
        for (x,y),(u,v) in zip(rp.reshape(-1,2),dp.reshape(-1,2)):
            r=max(4,round(4.5*650/xyz[2,0]))
            cv2.circle(rgb,(round(x),round(y)),r,(0,0,0),-1,cv2.LINE_AA)
            r=max(3,round(4.5*480/ey[2,0]))
            cv2.circle(dvs,(round(u),round(v)),r,225,2,cv2.LINE_AA)
        a=detect_rgb(rgb)
        b,_=detect_events(dvs)
        assert a is not None and b is not None
        assert np.linalg.norm(a-rp.reshape(-1,2),axis=1).mean()<1
        assert np.linalg.norm(b-dp.reshape(-1,2),axis=1).mean()<1
        np.savez_compressed(folder/f'pair-{i+1:03}.npz',
                            rgb=rgb,dvs=dvs,dvs_vertical_flip=True,
                            rgb_profile='sensor-roi-v1:320,120,1280,960',
                            captured_monotonic=float(i))
    report=solve(folder)
    assert len(report['held_out'])>=2,report
    assert report['validation_passed'],report
    assert max(row['rms_px'] for row in report['held_out'])<6,report['held_out']
    print('PASS synthetic multiple-depth stereo, held-out RMS <6px')
