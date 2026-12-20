"""Replay saved 20 ms DVS summaries in order, without future action labels.

This is a diagnostic for the event-first path. The saved trace lacks raw
events, exposure timestamps, and exact human action onsets, so it cannot
measure true end-to-end latency or classify individual blinks.
"""

from collections import deque
import json
import runpy
from pathlib import Path

import numpy as np


ROOT = Path(__file__).parent
Pilot = runpy.run_path(str(ROOT.parent / 'board-ssh/dvs_activity.py'))['DvsActivityPilot']
marks = json.loads((ROOT / 'face-window-trial-marks.json').read_text())
trials = {
    'eyes': ('eye_controlled', 'face-window-eye-controlled.npz', ('still1', 'eyes', 'still2')),
    'mouth': ('controlled', 'face-window-controlled.npz', ('still2', 'mouth', 'still3')),
}


def replay(trace, fixed_baseline=None):
    history = deque(maxlen=200)  # Last 4 s of 20 ms bins.
    pilot = Pilot()
    labels = np.zeros((len(trace), 2), bool)
    for i, row in enumerate(trace):
        rates = row[1:4]
        valid = bool(np.isfinite(rates).all() and (rates >= 0).all()
                     and row[9] == 0 and row[20] >= 0)
        if not valid:
            pilot.reset()
            continue
        if len(history) >= 50:
            baseline = (np.percentile(np.asarray(history), 30, axis=0)
                        if fixed_baseline is None else fixed_baseline)
            baseline = np.maximum(baseline, 1)
            labels[i] = pilot.step(rates, baseline, True)
        else:
            pilot.reset()
        history.append(rates.copy())
    return labels


def phase_mask(path, trace, trial, label, shift):
    offset = float(trace[-1, 0]) - path.stat().st_mtime
    duration = 8 if label in ('eyes', 'mouth') else 5
    start = marks[trial][label] / 1000 + offset + shift + 1
    stop = start + duration - 2
    return (trace[:, 0] >= start) & (trace[:, 0] < stop)


output = {'interpretation': 'causal replay of saved region rates, not live latency or action accuracy',
          'trials': {}}
for action, (trial, filename, phases) in trials.items():
    path = ROOT / filename
    with np.load(path) as sample:
        trace = sample['event_trace_20ms'].copy()
    initial_quiet = phase_mask(path, trace, trial, phases[0], 0)
    fixed_baseline = np.median(trace[initial_quiet, 1:4], axis=0)
    modes = {
        'rolling_4s_quantile': replay(trace),
        'first_quiet_fixed': replay(trace, fixed_baseline),
    }
    index = 0 if action == 'eyes' else 1
    delta = np.diff(trace[:, 0])
    positive = delta[delta > 0]
    mode_results = {}
    for mode, labels in modes.items():
        shift_results = []
        for shift in (-2, -1, 0, 1, 2):
            scores = {}
            for phase in phases:
                mask = phase_mask(path, trace, trial, phase, shift)
                scores[phase] = {
                    'bins': int(mask.sum()),
                    'eye_fraction': round(float(labels[mask, 0].mean()), 3),
                    'mouth_fraction': round(float(labels[mask, 1].mean()), 3),
                }
            shift_results.append({'shift_s': shift, 'phases': scores})
        mode_results[mode] = shift_results
    output['trials'][action] = {
        'receiver_poll_timing': {
            'zero_delta_fraction': round(float(np.mean(delta == 0)), 3),
            'positive_delta_p50_ms': round(float(np.percentile(positive, 50) * 1000), 1),
            'positive_delta_p95_ms': round(float(np.percentile(positive, 95) * 1000), 1),
            'positive_delta_p99_ms': round(float(np.percentile(positive, 99) * 1000), 1),
        },
        'first_quiet_baseline': fixed_baseline.round(2).tolist(),
        'modes': mode_results,
    }

(ROOT / 'dvs-causal-replay.json').write_text(json.dumps(output, indent=2) + '\n')
for action, trial in output['trials'].items():
    print(action, 'receiver polls', trial['receiver_poll_timing'])
    print(' first quiet baseline', trial['first_quiet_baseline'])
    for mode, results in trial['modes'].items():
        print(' ', mode)
        for result in results:
            print('  cue shift', result['shift_s'], result['phases'])
