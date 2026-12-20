"""Check the cross-process DVS ring and process analysis without cameras."""
import ctypes
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import numpy as np

ROOT=Path(__file__).resolve().parent
ns=runpy.run_path(str(ROOT/'fusion-runtime.py'))
state_type=ns['EventBin']
ns=runpy.run_path(str(ROOT/'fusion-process.py'),init_globals={'EventBin':state_type,'np':np})
Ring=ns['DvsBinRing']

if len(sys.argv)>1 and sys.argv[1]=='--consume':
    ring=Ring(Path(sys.argv[2]));state=state_type();data=np.zeros((2,120,160),np.uint32)
    assert ring.pop(ctypes.byref(state),data.ctypes.data)==1
    assert state.cur==2**64-2 and state.step==20000 and int(data[1,23,45])==19
    ring.close();print('child consumed native bin');sys.exit(0)

with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
    path=Path(temporary);(path/'frames').mkdir()
    ring=Ring(path/'ring',True)
    state=state_type(cur=2**64-2,step=20000,gap=3000000)
    data=np.zeros((2,120,160),np.uint32);data[1,23,45]=19
    ring.push(state,data,123.45)
    subprocess.run([sys.executable,'-B',__file__,'--consume',str(path/'ring')],check=True)
    assert ring.counters()[:2]==(1,1)
    for _ in range(65):ring.push(state,data,124.)
    assert ring.counters()[2]==1
    output=np.zeros_like(data)
    assert ring.pop(ctypes.byref(state),output.ctypes.data)==2
    assert ring.pop(ctypes.byref(state),output.ctypes.data)==1
    assert np.array_equal(data,output)
    ring.reset()
    assert ring.pop(ctypes.byref(state),output.ctypes.data)==2
    assert ring.pop(ctypes.byref(state),output.ctypes.data)==0
    ring.close()

    # Exercise the real analysis subprocess with saved landmarks and bins.
    ring=Ring(path/'frames/dvs-bins.map',True)
    (path/'frames/analysis-config.json').write_text(json.dumps(dict(
        metadata={'profile':'sensor-roi-v1:320,120,1280,960'},flipped=True)))
    (path/'frames/analysis-calibration.json').write_bytes(
        (ROOT.parent/'calibration/stereo-tablet-20261219/stereo-candidate.json').read_bytes())
    process=subprocess.Popen([sys.executable,'-B',str(ROOT/'dual-hdmi.py'),'analysis',str(path)],
        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    try:
        deadline=time.monotonic()+8
        while not (path/'frames/analysis-ui.json').exists() and time.monotonic()<deadline:
            time.sleep(.05)
        assert process.poll() is None,'analysis process crashed'
        with np.load(ROOT.parent/'calibration/face-current-002.npz') as source:
            points=source['points'].tolist()
        (path/'frames/analysis-anchor.json').write_text(json.dumps(dict(points=points,anchor_at=time.monotonic())))
        for i in range(30):
            state.tu=20000;ring.push(state,np.ones_like(data),time.monotonic());time.sleep(.02)
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            view=json.loads((path/'frames/analysis-ui.json').read_text())
            if view['bins']>=30:break
            time.sleep(.02)
        assert view['bins']==30 and ring.counters()[2]==0,view
        assert view['part_states'][0] in ('OPEN','CLOSED')
    finally:
        (path/'frames/analysis-stop').touch()
        text,_=process.communicate(timeout=5)
        ring.close()
    assert process.returncode==0,text
print('PASS: real subprocess, native-bin ABI, bounded ring, overrun/reset signals, analyzed ROI publication and shutdown')
