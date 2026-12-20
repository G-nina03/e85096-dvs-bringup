"""Offline, explicitly provisional eye/mouth event activity discrimination."""

import json
import runpy
from pathlib import Path

import numpy as np


ROOT = Path(__file__).parent
classify_activity = runpy.run_path(str(ROOT.parent / 'board-ssh/dvs_activity.py'))['classify_activity']
marks = json.loads((ROOT / 'face-window-trial-marks.json').read_text())
sources = {
    'eye_controlled': ('face-window-eye-controlled.npz', ('still1', 'eyes', 'still2')),
    'controlled': ('face-window-controlled.npz', ('still2', 'mouth', 'still3')),
}


def phase_rows(path, trace, start_ms, seconds):
    offset = float(trace[-1, 0]) - path.stat().st_mtime
    start = start_ms / 1000 + offset + 1
    stop = start + seconds - 2
    return trace[(trace[:, 0] >= start) & (trace[:, 0] < stop)]


def summaries(rows):
    # Each row represents one decoded 20 ms bin. Summarize non-overlapping
    # 200 ms windows so short event spikes do not become a named action.
    count = len(rows) // 10
    return np.median(rows[:count * 10, 1:4].reshape(count, 10, 3), axis=1)


output = {}
trial_baselines = {}
for trial, (filename, labels) in sources.items():
    path = ROOT / filename
    with np.load(path) as sample:
        trace = sample['event_trace_20ms']
    phases = {label: phase_rows(path, trace, marks[trial][label],
                                8 if label in ('eyes', 'mouth') else 5)
              for label in labels}
    quiet = np.concatenate([rows[:, 1:4] for label, rows in phases.items()
                            if label.startswith('still')])
    baseline = np.median(quiet, axis=0)
    trial_baselines[trial] = baseline
    results = {}
    for label, rows in phases.items():
        windows = summaries(rows)
        # OV provides the ROI names; only DVS rates decide the active label.
        eye, mouth = classify_activity(windows, baseline)
        results[label] = {
            'windows_200ms': len(windows),
            'eye_activity_fraction': round(float(eye.mean()), 3),
            'mouth_activity_fraction': round(float(mouth.mean()), 3),
            'neither_fraction': round(float((~eye & ~mouth).mean()), 3),
        }
    output[trial] = {'quiet_median_rates': baseline.round(2).tolist(),
                     'phase_results': results}

# These earlier captures did not have precise start/end markers. The most
# recent eight seconds are only a weak independent check, not scored ground
# truth for blink or mouth-open recognition.
for action, filename, source in (
        ('eye_recent8', 'face-window-eyes-8s.npz', 'eye_controlled'),
        ('mouth_recent8', 'face-window-mouth-8s.npz', 'controlled')):
    with np.load(ROOT / filename) as sample:
        trace = sample['event_trace_20ms']
    recent = trace[trace[:, 0] >= trace[-1, 0] - 8]
    windows = summaries(recent)
    baseline = trial_baselines[source]
    eye, mouth = classify_activity(windows, baseline)
    output[action] = {
        'windows_200ms': len(windows),
        'eye_activity_fraction': round(float(eye.mean()), 3),
        'mouth_activity_fraction': round(float(mouth.mean()), 3),
        'timing_ground_truth': False,
    }

(ROOT / 'dvs-pilot-evaluation.json').write_text(json.dumps(output, indent=2) + '\n')
print(json.dumps(output, indent=2))
