"""Evaluate the user-confirmed eye/mouth trial; cue times are approximate."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re

import numpy as np

ROOT = Path(__file__).resolve().parent
LOGS = ROOT.parent / 'logs'


def main():
    clock = json.loads((LOGS / 'demo-confirmed-clock.json').read_text())
    midpoint = (clock['pc_utc_start_ms'] + clock['pc_utc_end_ms']) / 2000
    offset = clock['board_monotonic_s'] - midpoint
    uncertainty = (clock['pc_utc_end_ms'] - clock['pc_utc_start_ms']) / 2000
    marks = {row['phase']: datetime.fromisoformat(row['utc']).timestamp() + offset
             for line in (LOGS / 'demo-confirmed-actions.jsonl').read_text().splitlines()
             if (row := json.loads(line))}
    with np.load(ROOT / 'demo-confirmed-20261220.npz', allow_pickle=False) as capture:
        trace = capture['event_trace_20ms'].copy()
    windows = {
        'eyes': (marks['eyes_cue_prepare2s_action8s'] + 2,
                 marks['eyes_cue_prepare2s_action8s'] + 10),
        'rest': (marks['eyes_end_rest'] + 1, marks['mouth_start_action8s'] - 1),
        'mouth': (marks['mouth_start_action8s'], marks['mouth_start_action8s'] + 8),
    }
    phase_scores = {}
    for name, (start, end) in windows.items():
        scores = []
        for shift in (-2, 0, 2):
            rows = trace[(trace[:, 0] >= start + shift + 1)
                         & (trace[:, 0] < end + shift - 1)]
            if not len(rows):
                scores.append({'shift_s': shift, 'bins': 0})
                continue
            scores.append({
                'shift_s': shift, 'bins': len(rows),
                'median_region_rates': np.median(rows[:, 1:4], axis=0).round(3).tolist(),
                'burst_fraction': (rows[:, 4:7] > 0).mean(0).round(3).tolist(),
                'pilot_eye_fraction': round(float(rows[:, 21].mean()), 3),
                'pilot_mouth_fraction': round(float(rows[:, 22].mean()), 3),
                'global_activity_fraction': round(float(rows[:, 9].mean()), 3),
                'fresh_ov_fraction': round(float(((rows[:, 20] >= 0) & (rows[:, 20] <= 1.5)).mean()), 3),
            })
        phase_scores[name] = scores
    log = (LOGS / 'demo-confirmed-live.log').read_text(encoding='utf-8-sig')
    frames = re.findall(r'Frame \d+: face=(\d)', log)
    states = [json.loads(line[len('Fusion: '):]) for line in log.splitlines()
              if line.startswith('Fusion: {')]
    result = {
        'interpretation': 'One user-confirmed trial; activity indicators, not blink/gaze accuracy',
        'clock_alignment_uncertainty_s': uncertainty,
        'human_reaction_latency_measured': False,
        'frames_received': len(frames),
        'frames_with_face': sum(map(int, frames)),
        'fusion_status_sample_counts': dict(Counter(row['status'] for row in states)),
        'timing_summary': [line for line in log.splitlines()
                           if line.startswith(('Median times:', 'Stream frame:', 'CPU stages median:', 'PC consecutive'))],
        'phase_scores': phase_scores,
    }
    (ROOT / 'demo-confirmed-analysis.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError:
        return
    time0 = trace[0, 0]
    fig, axes = plt.subplots(3, 1, figsize=(12, 8), sharex=True)
    colors = ('tab:blue', 'tab:orange', 'tab:green')
    for i, label in enumerate(('Screen-left eye', 'Screen-right eye', 'Mouth')):
        axes[0].plot(trace[:, 0] - time0, trace[:, i + 1], lw=.7, color=colors[i], label=label)
    axes[0].set_ylabel('DVS region activity')
    axes[0].legend(loc='upper right')
    axes[1].plot(trace[:, 0] - time0, trace[:, 21], label='Eye activity indicator')
    axes[1].plot(trace[:, 0] - time0, trace[:, 22] + 1.2, label='Mouth activity indicator (+1.2)')
    axes[1].legend(loc='upper right')
    axes[2].plot(trace[:, 0] - time0, trace[:, 9], label='Broad activity suppressed')
    axes[2].plot(trace[:, 0] - time0, trace[:, 20], label='Age of OV anchor (s)', alpha=.7)
    axes[2].legend(loc='upper right')
    axes[2].set_xlabel('Board receive time relative to saved trace (s)')
    for ax in axes:
        for name, (start, end) in windows.items():
            ax.axvspan(start-time0, end-time0, alpha=.12,
                       color={'eyes':'blue','rest':'gray','mouth':'green'}[name])
        ax.grid(alpha=.2)
    axes[0].set_ylim(0, max(5, float(np.percentile(trace[:, 1:4], 99.5)) * 1.2))
    fig.suptitle('Confirmed trial: approximate eye / rest / mouth cues\n'
                 f'Clock alignment bound +/-{uncertainty:.2f}s; no exact action onset labels')
    fig.tight_layout()
    fig.savefig(ROOT / 'demo-confirmed-activity.png', dpi=150)
    plt.close(fig)


if __name__ == '__main__':
    main()
