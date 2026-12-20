"""Summarize the user-cued face-motion windows saved by the HDMI snapshot."""

import json
from pathlib import Path

import numpy as np


ROOT = Path(__file__).parent
marks = json.loads((ROOT / 'face-window-trial-marks.json').read_text())
output = {}

for trial, filename in (('controlled', 'face-window-controlled.npz'),
                        ('eye_controlled', 'face-window-eye-controlled.npz')):
    path = ROOT / filename
    with np.load(path) as sample:
        trace = sample['event_trace_20ms']
        status = str(sample['fusion_status'])
    # The PC's NPZ modification time is set when the frame arrives. Its
    # difference from the DVS monotonic time is only an approximate offset;
    # stay away from each phase boundary by one second.
    offset = float(trace[-1, 0]) - path.stat().st_mtime
    items = {}
    for label, duration in (('still1', 5), ('eyes', 8), ('still2', 5),
                            ('mouth', 8), ('still3', 5)):
        if label not in marks[trial]:
            continue
        start = marks[trial][label] / 1000 + offset + 1
        stop = start + duration - 2
        rows = trace[(trace[:, 0] >= start) & (trace[:, 0] < stop)]
        if not len(rows):
            items[label] = {'rows': 0}
            continue
        items[label] = {
            'rows': len(rows),
            'median_event_rate': np.median(rows[:, 1:4], axis=0).round(2).tolist(),
            'p90_event_rate': np.percentile(rows[:, 1:4], 90, axis=0).round(2).tolist(),
            'active_fraction': np.mean(rows[:, 4:7] > 0, axis=0).round(3).tolist(),
            'mouth_to_mean_eye_rate': round(float(np.median(
                rows[:, 3] / np.maximum(1, rows[:, 1:3].mean(axis=1)))), 2),
            'mouth_dominant_fraction': round(float(np.mean(
                rows[:, 3] > rows[:, 1:3].mean(axis=1) * 1.2)), 3),
            'both_eyes_active_fraction': round(float(np.mean(
                (rows[:, 4] > 0) & (rows[:, 5] > 0))), 3),
            'global_activity_fraction': round(float(np.mean(rows[:, 9] > 0)), 3),
            'named_blob_fraction': [round(float(np.mean((rows[:, 11].astype(int) & (1 << i)) > 0)), 3)
                                    for i in range(4)],
            'ov_anchor_age_median_ms': round(float(np.median(
                rows[rows[:, 20] >= 0, 20])) * 1000, 1)
                if np.any(rows[:, 20] >= 0) else None,
            'ov_anchor_age_p90_ms': round(float(np.percentile(
                rows[rows[:, 20] >= 0, 20], 90)) * 1000, 1)
                if np.any(rows[:, 20] >= 0) else None,
        }
    output[trial] = {'snapshot_status': status,
                     'trace_span_s': round(float(trace[-1, 0] - trace[0, 0]), 1),
                     'phase_metrics': items}

(ROOT / 'face-window-analysis.json').write_text(json.dumps(output, indent=2) + '\n')
print(json.dumps(output, indent=2))
