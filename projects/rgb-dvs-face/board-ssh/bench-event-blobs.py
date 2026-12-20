"""Single-thread event-cluster cost under a camera-like synthetic workload."""
from pathlib import Path
import statistics
import time
import numpy as np

namespace={'np':np}
exec((Path(__file__).resolve().parent/'event-blobs.py').read_text(encoding='utf-8'),namespace)
Tracker=namespace['DvsBlobTracker']

quiet=np.ones((2,120,160),np.uint32)
moving=[]
for x in range(36,56):
    event=quiet.copy()
    event[:,48:53,x:x+5]=80
    moving.append(event)
rng=np.random.default_rng(19)
busy=quiet.copy()
busy.reshape(2,-1)[:,rng.choice(120*160,1000,replace=False)]=100

def measure(frames):
    tracker=Tracker()
    for tick in range(25):
        tracker.step(quiet,tick*.02)
    samples=[]
    for tick,event in enumerate(frames):
        start=time.perf_counter()
        tracker.step(event,.5+tick*.02)
        samples.append(1000*(time.perf_counter()-start))
    return statistics.median(samples),sorted(samples)[int(.95*(len(samples)-1))]

normal=measure(moving*5)
loaded=measure([busy]*30)
print('event_blob_ms_per_bin median_p95 normal %.2f %.2f busy %.2f %.2f'
      % (*normal,*loaded))
