"""Interval-summary comparison; excludes first two 5s startup intervals."""
from pathlib import Path
import re,json,statistics
root=Path(__file__).resolve().parent.parent
report=dict(conditions='Same Debian E850, recorded 640x480 RGB/98 landmarks at 30fps, live DVS, 1920x1080 HDMI. Sequential bounded 35s replay. No new RGB capture.',
            scope='Native observation to framebuffer draw return, excluding earlier sensor/transport delay and monitor scanout. Interval quantiles are not pooled.',results={})
for name in ['baseline','rgb-process','native-process','ram-process','isolated-process','cached-process']:
    file=root/'logs'/('render-'+name+'.txt')
    if not file.exists():continue
    text=file.read_text(encoding='utf-8-sig').replace('\r','')
    rows=re.findall(r'HDMI draws ([\d.]+)/s; OV updates ([\d.]+)/s;.*?layout ([\d.]+) ms/draw',text)
    times=re.findall(r'DVS NATIVE BIN TO DRAW COMPLETE p50=([\d.]+)ms p95=([\d.]+)ms',text)
    stable=rows[2:];latency=times[2:]
    report['results'][name]=dict(hdmi_fps=statistics.median(float(x[0]) for x in stable),
        rgb_updates_fps=statistics.median(float(x[1]) for x in stable),
        layout_ms=statistics.median(float(x[2]) for x in stable),
        interval_p50_median_ms=statistics.median(float(x[0]) for x in latency),
        interval_p95_median_ms=statistics.median(float(x[1]) for x in latency),
        interval_draws_ms=[1000/float(x[0]) for x in stable],
        observation_to_draw_complete_intervals_ms=[list(map(float,x)) for x in times],
        tracebacks='Traceback' in text,stopped='stopped after' in text,
        max_overwritten_bins=max(map(int,re.findall(r'overwritten=(\d+)',text)),default=0))
gpu=(root/'logs/compose-opencl.txt').read_text(encoding='utf-8-sig').replace('\r','')
report['gpu']=json.loads(re.search(r'\{\s*"device".*?\n\}',gpu,re.S).group())
(root/'calibration/render-bench-results.json').write_text(json.dumps(report,indent=2)+'\n')
for name,data in report['results'].items():print(name,json.dumps({k:v for k,v in data.items() if not isinstance(v,list)}))
