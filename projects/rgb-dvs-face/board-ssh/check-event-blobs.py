"""Exercise event-first tracking before and after an OV label is available."""
from pathlib import Path
import numpy as np

source=(Path(__file__).resolve().parent/'event-blobs.py').read_text(encoding='utf-8')
namespace={'np':np}
exec(source,namespace)
Tracker=namespace['DvsBlobTracker']

tracker=Tracker()
for tick in range(25):
    quiet=np.ones((2,120,160),np.uint32)
    tracker.step(quiet,tick*.02)
assert tracker.bins==25 and not tracker.tracks

def frame(x,second=False):
    events=np.ones((2,120,160),np.uint32)
    x=round(x)
    events[:,39:42,x-1:x+2]=90
    if second:
        events[:,79:82,100:103]=90
    return events

for tick in range(15):
    tracker.step(frame(25+tick*.6,True),.5+tick*.02)
assert len(tracker.tracks)>=2
assert not tracker.labeled(.78), 'unanchored activity was given an anatomical name'
eye_center=next(t['center'].copy() for t in tracker.tracks.values() if t['center'][1]<60)
mouth_center=next(t['center'].copy() for t in tracker.tracks.values() if t['center'][1]>60)
def square(center,half=3):
    x,y=center*6
    r=half*6
    return np.array([[x-r,y-r],[x+r,y-r],[x+r,y+r],[x-r,y+r]],float)
tracker.anchor({'left_eye':square(eye_center),'mouth':square(mouth_center)},.8)
assert set(tracker.labeled(.8))=={'left_eye','mouth'}
eye_id=tracker.labeled(.8)['left_eye']['id']

for tick in range(12):
    tracker.step(frame(34+tick*.7,True),.82+tick*.02)
assert tracker.labeled(1.04)['left_eye']['id']==eye_id
assert tracker.labeled(1.04)['left_eye']['center'][0]>eye_center[0]+3

# The next OV result can correct a wrong region name without restarting DVS.
tracker.anchor({'right_eye':square(tracker.labeled(1.04)['left_eye']['center'])},1.05)
assert 'left_eye' not in tracker.labeled(1.05)
assert 'right_eye' in tracker.labeled(1.05)

flood=np.full((2,120,160),100,np.uint32)
before=len(tracker.tracks)
tracker.step(flood,1.07)
assert tracker.global_activity and len(tracker.tracks)<=before
rng=np.random.default_rng(7)
busy=Tracker()
for tick in range(25):
    busy.step(np.ones((2,120,160),np.uint32),tick*.02)
pattern=np.ones((2,120,160),np.uint32)
pattern.reshape(2,-1)[:,rng.choice(120*160,200,replace=False)]=100
busy.step(pattern,.5)
assert not busy.global_activity and len(busy.tracks)<=32
flooded=np.ones((2,120,160),np.uint32)
flooded.reshape(2,-1)[:,rng.choice(120*160,1000,replace=False)]=100
busy.step(flooded,.52)
assert busy.global_activity
print('PASS: global DVS discovery, continuous unlabeled tracking, OV naming/correction and broad-change guard')
