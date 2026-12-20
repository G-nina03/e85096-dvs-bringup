"""Check independent progress, anchor-only fusion, immutable views and teardown."""
from pathlib import Path
import runpy
import tempfile
import time
import types
import numpy as np

ns=runpy.run_path(str(Path(__file__).with_name('fusion-worker.py')),init_globals={'np':np})

class Engine:
    def __init__(self,path):
        self.directory=path
        self.rois=None;self.status='WAITING FOR FACE';self.active=np.zeros(3,bool)
        self.display_ratios=np.zeros(3);self.calibration=None;self.current_center=None
        self.region_tracker=types.SimpleNamespace(ready=True,velocity=np.zeros((3,2)))
        self.fine_motion=types.SimpleNamespace(active=np.zeros(3,bool),ratios=np.zeros(3))
        self.part_states=types.SimpleNamespace(states=['UNKNOWN']*3)
        self.bins=self.events=0;self.anchors=0
    def suppress(self,*a,**kw):self.status='CALIBRATION REQUIRED'
    def landmarks(self,tracker,now):self.anchors+=1
    def poll(self,now):
        time.sleep(.003)
        self.bins+=1;self.events+=5;self.active[0]=not self.active[0]
    def snapshot(self,*a):pass

class Evidence:
    started=None
    def __init__(self):self.finished=0
    def poll(self,*a):pass
    def finish(self):self.finished+=1

with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temporary:
    path=Path(temporary);(path/'frames').mkdir()
    engine=Engine(path);evidence=Evidence()
    worker=ns['FusionWorker'](engine,evidence)
    worker.configure({'profile':'test-profile'},True)
    worker.start()
    image=np.zeros((2,2,3),np.uint8);points=np.zeros((98,2))
    worker.submit_frame(1,image,points,1.)
    time.sleep(.06)
    view=worker.view;active=view.active.copy();before=engine.bins
    # Emulate a blocked RGB/HDMI computation. DVS must continue independently.
    time.sleep(.15)
    assert engine.bins-before>15
    assert np.array_equal(view.active,active),'published view mutated after publication'
    worker.submit_frame(2,image,points,1.)
    time.sleep(.04)
    assert engine.anchors==1,'old OpenFace anchor was integrated twice'
    worker.submit_frame(3,image,points,2.)
    time.sleep(.04)
    assert engine.anchors==2
    worker.close();worker.close()
    assert not worker.thread.is_alive() and evidence.finished==1
    assert worker.error is None
print('PASS: independent DVS progress while RGB blocks, fresh-anchor fusion, immutable view, clean shutdown')
