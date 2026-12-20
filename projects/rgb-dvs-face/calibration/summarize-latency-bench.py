"""Summarize controlled recorded-RGB/live-DVS comparisons.

Interval p50/p95 values are kept as interval summaries, not pooled quantiles.
Native-bin observation excludes the sensor/driver time before native delivery.
"""
import json
from pathlib import Path
import re
import numpy as np

ROOT=Path(__file__).resolve().parent
results={}
for name,file in (('inline','latency-bench-legacy.txt'),('thread_first','latency-bench-async.txt'),
                  ('process','latency-bench-process.txt'),('process_shallow_queue','latency-bench-shallow.txt')):
    path=ROOT.parent/'logs'/file
    if not path.exists():continue
    text=path.read_text(encoding='utf-8-sig').replace('\r','')
    draws=np.asarray([float(x) for x in re.findall(r'HDMI draws ([0-9.]+)/s',text)])
    samples=draws[1:] if len(draws)>1 else draws
    transport=re.findall(r'([0-9.]+) buffers/s, ingest.*?\|\s*([0-9]+) ms behind the newest event\s*\|\s*data for ([0-9]+)%',text,re.S)
    rates=[float(rate) for rate,lag,coverage in transport if float(rate)>0 and int(coverage)>=95]
    observed=re.findall(r'DVS NATIVE BIN TO DRAW p50=([0-9.]+)ms p95=([0-9.]+)ms',text)
    overruns=[int(x) for x in re.findall(r'overwritten=(\d+)',text)]
    results[name]=dict(
        hdmi_fps_intervals=draws.tolist(),
        steady_hdmi_fps_median=float(np.median(samples)) if len(samples) else None,
        steady_draw_period_ms=1000/float(np.median(samples)) if len(samples) else None,
        native_buffers_per_s_median=float(np.median(rates[2:] or rates)) if rates else None,
        native_observation_to_draw_interval_quantiles_ms=[list(map(float,pair)) for pair in observed],
        max_overwritten_bins=max(overruns) if overruns else None,
        bounded_test_stopped='BENCH_STOPPED' in text,
        python_traceback='Traceback (most recent call last)' in text)
report=dict(conditions='Recorded RGB/landmarks replay + live DVS. No new face images saved.',
    interpretation='Pipeline stage timing, not physical action-to-HDMI latency or face accuracy',
    results=results)
(ROOT/'latency-bench-results.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
