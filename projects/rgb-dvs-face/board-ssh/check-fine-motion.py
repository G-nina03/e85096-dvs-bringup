"""Check eyelid/lip state geometry and small local DVS changes."""
from pathlib import Path
import runpy
import numpy as np

root = Path(__file__).resolve().parent
ns = runpy.run_path(str(root/'dvs_activity.py'))
states = ns['FacePartStates']()
points = np.zeros((98,2))
eye = np.array([[0,0],[5,-3],[10,-4],[15,-3],[20,0],[15,3],[10,4],[5,3]],float)
points[60:68] = eye + [150,150]
points[68:76] = eye + [220,150]
mouth = np.array([[0,0],[5,-.3],[10,-.4],[15,-.3],[20,0],[15,.3],[10,.4],[5,.3]])
points[88:96] = mouth + [180,220]
for i in range(5):
    states.anchor(points,1+i*.25)
assert states.states == ['OPEN','OPEN','CLOSED'],states.states
closed = points.copy()
closed[60:68,1] = 150+(closed[60:68,1]-150)*.12
states.anchor(closed,2.5)
assert states.states == ['CLOSED','OPEN','CLOSED']
opened = points.copy()
opened[88:96,1] = 220+(opened[88:96,1]-220)*8
states.anchor(opened,2.75)
assert states.states == ['OPEN','OPEN','OPEN']
states.anchor(np.zeros((98,2)),3)
assert states.states == ['UNKNOWN']*3

fine = ns['FineEventMotion']()
for _ in range(50):
    assert not fine.step([100,100,100],True).any()
for _ in range(5):
    changed = fine.step([125,100,100],True)
assert changed.tolist() == [True,False,False]
for _ in range(50):
    fine.step([125,100,100],True)
assert fine.mean[0] < 105, 'baseline learned away sustained motion'
assert not fine.step([1000,1000,1000],False).any()
print('PASS: eye open/closed, mouth open/closed, small local change, invalid/global suppression')
