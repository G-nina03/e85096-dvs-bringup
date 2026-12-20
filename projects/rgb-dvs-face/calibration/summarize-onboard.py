"""Summarize recorded timing logs; no camera/image data is opened."""
import json,re
from pathlib import Path
from statistics import median
ROOT=Path(__file__).resolve().parents[1]
pc=(ROOT/'logs/onboard-pc-replay.txt').read_text(encoding='utf-8')
pc_display=(ROOT/'logs/onboard-pc-display.txt').read_text(encoding='utf-8')
board=(ROOT/'logs/onboard-board-replay-final.txt').read_text(encoding='utf-8')
updates=[json.loads(line) for line in re.findall(r'^ONBOARD UPDATE (\{.*\})',board,re.M)]
updates=updates[2:] if len(updates)>4 else updates
def display(text):
    rows=re.findall(r'HDMI draws ([\d.]+)/s; OV updates ([\d.]+)/s; frames with OpenFace overlay (\d+); anchors (\d+)',text)
    rows=[(float(a),float(b)) for a,b,c,d in rows if int(c)>0 and int(d)>0]
    return dict(draws_per_s=median(x[0] for x in rows),rgb_updates_per_s=median(x[1] for x in rows),windows=len(rows))
pc_interval=float(re.search(r'PC consecutive face updates: median=([\d.]+)s',pc)[1])
pc_stages=list(map(float,re.findall(r'CPU stages median: RetinaFace ([\d.]+) ms, STAR ([\d.]+) ms, multitask ([\d.]+) ms',pc)[-1]))
board_interval=updates[-1]['update_interval_median_s']
report=dict(input='Same three saved approved RGB images, normal JPEG transport; no new face recording',
    pc=dict(face_update_interval_s=pc_interval,face_updates_per_s=1/pc_interval,
        retina_ms=pc_stages[0],star_ms=pc_stages[1],multitask_ms=pc_stages[2],**display(pc_display)),
    boards=dict(face_update_interval_s=board_interval,face_updates_per_s=1/board_interval,
        star_ms=median(x['star_ms'] for x in updates),star_pre_ms=median(x['star_pre_ms'] for x in updates),
        ov_compute_ms=median(x['ov_compute_ms'] for x in updates),**display(board)),
    new_anchor_interval_ratio=board_interval/pc_interval,
    caveats=['DVS was live in both phases; its events were not identical replay inputs.',
        'Different devices and FP16 GPU/storage versus PC FP32; numerical checks are not accuracy validation.',
        'Initialization and tuning excluded from steady-state anchor intervals.',
        'HDMI draw rate, RGB tracking rate and neural anchor rate are different.',
        'No physical camera-motion-to-monitor latency measurement.'])
(ROOT/'calibration/onboard-comparison.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
