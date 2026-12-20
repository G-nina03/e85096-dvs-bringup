"""Plot controlled DVS region event rates from the saved 20 ms traces."""
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).parent
marks = json.loads((ROOT / 'face-window-trial-marks.json').read_text())
fig, axes = plt.subplots(2, 1, figsize=(11, 6), sharex=True, constrained_layout=True)
for ax, (trial, filename, action) in zip(axes, (
        ('eye_controlled', 'face-window-eye-controlled.npz', 'eyes'),
        ('controlled', 'face-window-controlled.npz', 'mouth'))):
    path = ROOT / filename
    with np.load(path) as sample:
        trace = sample['event_trace_20ms']
    board_offset = float(trace[-1, 0]) - path.stat().st_mtime
    cue = marks[trial][action] / 1000 + board_offset
    close = trace[(trace[:, 0] >= cue - 12) & (trace[:, 0] <= cue + 15)]
    chunks = [close[i:i+10] for i in range(0, len(close)-9, 10)]
    t = np.array([np.median(c[:, 0]) - cue for c in chunks])
    rates = np.array([np.median(c[:, 1:4], axis=0) for c in chunks])
    for index, (label, color) in enumerate((('left eye', '#3773b5'),
                                          ('right eye', '#7b60bd'),
                                          ('mouth', '#d0712c'))):
        ax.plot(t, rates[:, index], label=label, color=color, lw=1.8)
    ax.axvspan(0, 8, color='#bfe3d2', alpha=.55, label='requested action window')
    ax.set_title('Intentional blinking' if action == 'eyes' else 'Mouth opening and closing')
    ax.set_ylabel('DVS events / area / s')
    ax.grid(alpha=.22)
    ax.legend(ncol=4, loc='upper left', fontsize=8)
axes[-1].set_xlim(-12, 15)
axes[-1].set_xlabel('Seconds from user cue (actual motion timing not instrumented)')
fig.savefig(ROOT / 'face-event-activity.png', dpi=160)
print(ROOT / 'face-event-activity.png')
