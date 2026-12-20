"""Verify the five user-confirmed held poses and retain their HDMI evidence."""
import json
from pathlib import Path
import re
import runpy
import cv2
import numpy as np

ROOT=Path(__file__).resolve().parent
ns=runpy.run_path(str(ROOT.parent/'board-ssh/dvs_activity.py'))
state=ns['FacePartStates']()
log=(ROOT.parent/'logs/small-motion-live.log').read_text(encoding='utf-8-sig')
statuses=[json.loads(line[8:]) for line in log.splitlines() if line.startswith('Fusion: {')]
phases=('eyes-open','eyes-closed','eyes-reopened','mouth-open','mouth-closed')
expected=(['OPEN','OPEN','CLOSED'],['CLOSED','CLOSED','CLOSED'],
          ['OPEN','OPEN','CLOSED'],['OPEN','OPEN','OPEN'],['OPEN','OPEN','CLOSED'])
results=[]
pictures={}
for phase,wanted in zip(phases,expected):
    with np.load(ROOT/f'small-{phase}-20261220.npz',allow_pickle=False) as data:
        now=float(data['captured_monotonic'])
        points=data['points'].copy()
        screen=data['hdmi_xrgb_half'].copy()
    state.anchor(points,now)
    earlier=[item for item in statuses if item['updated_monotonic']<=now]
    live=earlier[-1] if earlier else None
    results.append(dict(phase=phase,computed_state=state.states.copy(),
        expected_held_state=wanted,matched=state.states==wanted,
        aperture_ratios=state.apertures.round(4).tolist(),
        latest_live_state=live['part_open_closed'] if live else None,
        latest_dvs_change=live['fine_region_change'] if live else None,
        latest_dvs_ratios=live['fine_region_ratios'] if live else None,
        board_monotonic_s=now))
    image=np.stack((screen&255,(screen>>8)&255,(screen>>16)&255),-1).astype(np.uint8)
    cv2.imwrite(str(ROOT/f'small-{phase}-20261220.png'),image)
    pictures[phase]=image
frames=re.findall(r'Frame \d+: face=(\d)',log)
report=dict(interpretation='One person holding five instructed poses; not blink-count or gaze accuracy',
    poses=results,frames_received=len(frames),frames_with_face=sum(map(int,frames)),
    timing_summary=[line for line in log.splitlines() if line.startswith(
        ('Median times:','Stream frame:','CPU stages median:','PC consecutive'))],
    dvs_samples_with_change=[sum(bool(item['fine_region_change'][i]) for item in statuses)
                             for i in range(3)],
    dvs_status_samples=len(statuses),
    dvs_region_registration_independently_verified=False)
(ROOT/'small-motion-verification.json').write_text(json.dumps(report,indent=2)+'\n')
rows=[]
for pair in (('eyes-open','eyes-closed'),('mouth-closed','mouth-open')):
    row=[]
    for phase in pair:
        image=pictures[phase][:,240:].copy()
        cv2.rectangle(image,(0,500),(720,540),(10,20,30),-1)
        cv2.putText(image,phase,(20,527),cv2.FONT_HERSHEY_SIMPLEX,.8,(255,255,255),2)
        row.append(image)
    rows.append(np.hstack(row))
cv2.imwrite(str(ROOT/'small-motion-comparison.png'),np.vstack(rows))
print(json.dumps(report,indent=2))
