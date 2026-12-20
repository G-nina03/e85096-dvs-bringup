"""Sensitivity check for the provisional DVS eye/mouth activity rule.

The chat cue is an approximate phase marker, not a measured action onset.
Baseline swapping tests dependence on the quiet segment, not generalization
to another person or camera position.
"""

import json
import runpy
from pathlib import Path

import numpy as np


ROOT = Path(__file__).parent
classify = runpy.run_path(str(ROOT.parent / 'board-ssh/dvs_activity.py'))['classify_activity']
marks = json.loads((ROOT / 'face-window-trial-marks.json').read_text())
trials = {
    'eyes': ('eye_controlled', 'face-window-eye-controlled.npz', ('still1', 'still2')),
    'mouth': ('controlled', 'face-window-controlled.npz', ('still2', 'still3')),
}


def phase(path, trace, trial, label, shift=0):
    # The file arrives after capture; this gives only an approximate mapping
    # from the chat cue's wall-clock time into the saved DVS monotonic clock.
    offset = float(trace[-1, 0]) - path.stat().st_mtime
    duration = 8 if label in ('eyes', 'mouth') else 5
    start = marks[trial][label] / 1000 + offset + shift + 1
    stop = start + duration - 2
    rows = trace[(trace[:, 0] >= start) & (trace[:, 0] < stop), 1:4]
    n = len(rows) // 10
    return rows, np.median(rows[:10*n].reshape(n, 10, 3), axis=1)


captures = {}
baselines = {}
for action, (trial, filename, quiet_labels) in trials.items():
    path = ROOT / filename
    with np.load(path) as sample:
        trace = sample['event_trace_20ms'].copy()
    captures[action] = (trial, path, trace, quiet_labels)
    quiet = np.concatenate([phase(path, trace, trial, label)[0]
                            for label in quiet_labels])
    baselines[action] = np.median(quiet, axis=0)

output = {'interpretation': 'instructed-window activity only; not blink/gaze/abnormality accuracy',
          'cue_shift_seconds': [-2, -1, 0, 1, 2], 'trials': {}}
for action, (trial, path, trace, quiet_labels) in captures.items():
    opposite = 'mouth' if action == 'eyes' else 'eyes'
    output['trials'][action] = {}
    for source in (action, opposite):
        rows = []
        for shift in output['cue_shift_seconds']:
            _, windows = phase(path, trace, trial, action, shift)
            eyes, mouth = classify(windows, baselines[source])
            selected, other = (eyes, mouth) if action == 'eyes' else (mouth, eyes)
            quiet_selected = []
            for label in quiet_labels:
                _, still = phase(path, trace, trial, label, shift)
                e, m = classify(still, baselines[source])
                quiet_selected.extend((e if action == 'eyes' else m).tolist())
            rows.append({
                'shift_s': shift,
                'action_windows': len(windows),
                'expected_activity_fraction': round(float(selected.mean()), 3),
                'opposite_activity_fraction': round(float(other.mean()), 3),
                'quiet_false_activity_fraction': round(float(np.mean(quiet_selected)), 3),
            })
        output['trials'][action][source + '_quiet_baseline'] = rows

(ROOT / 'dvs-robustness.json').write_text(json.dumps(output, indent=2) + '\n')
for action, results in output['trials'].items():
    for source, rows in results.items():
        print(action, source, 'expected', [r['expected_activity_fraction'] for r in rows],
              'opposite', [r['opposite_activity_fraction'] for r in rows],
              'quiet', [r['quiet_false_activity_fraction'] for r in rows])
