"""Compare bounded live-DVS/recorded-RGB trials; keep interval quantiles separate."""
from pathlib import Path
import re,json,statistics
root=Path(__file__).resolve().parent.parent
files={'before':'dvs-priority-before.txt','thread_handoff_rejected':'dvs-priority-after-first.txt','pipe_pool_rejected':'dvs-priority-after-processes.txt','shared_workers':'dvs-priority-after-shared.txt','shared_workers_nose':'dvs-priority-after-final.txt','shared_boost_early':'dvs-priority-after-boost.txt'}
report=dict(conditions='35s recorded RGB/98 landmarks replay at 30fps plus live DVS, 1920x1080 HDMI. No new face photos used. Exclude first two 5s startup intervals. Sequential trials; live DVS scene is not identical replay.',scope='Native bin observation to framebuffer draw completion; excludes earlier sensor/transport and monitor scanout. Median of interval quantiles, not pooled quantiles.',results={})
for name,file in files.items():
    text=(root/'logs'/file).read_text(encoding='utf-8-sig').replace('\r','')
    fps=list(map(float,re.findall(r'HDMI draws ([\d.]+)/s',text)))[2:]
    quantiles=[list(map(float,pair)) for pair in re.findall(r'DVS NATIVE BIN TO DRAW COMPLETE p50=([\d.]+)ms p95=([\d.]+)ms',text)][2:]
    dropped=list(map(int,re.findall(r'overwritten=(\d+)',text)))
    report['results'][name]=dict(hdmi_fps_median=statistics.median(fps),observation_to_draw_p50_ms=statistics.median(q[0] for q in quantiles),observation_to_draw_p95_ms=statistics.median(q[1] for q in quantiles),interval_quantiles_ms=quantiles,max_ring_overwrites=max(dropped,default=0),stopped='stopped after' in text,traceback='Traceback' in text)
before=report['results']['before'];after=report['results']['shared_boost_early']
report['improvement_percent']={key:100*(1-after[key]/before[key]) for key in ['observation_to_draw_p50_ms','observation_to_draw_p95_ms']}
(root/'calibration/dvs-priority-results.json').write_text(json.dumps(report,indent=2)+'\n')
for name,data in report['results'].items():print(name,json.dumps({key:value for key,value in data.items() if not isinstance(value,list)}))
