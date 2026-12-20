"""Draw the calibrated OV facial landmarks over a paired DVS event view."""

import json
import runpy
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
BOARD = ROOT.parent / 'board-ssh'
namespace = runpy.run_path(str(BOARD / 'fusion-runtime.py'))
exec((BOARD / 'event-blobs.py').read_text(), namespace)
exec((BOARD / 'stereo-event.py').read_text(), namespace)
calibration = json.loads((ROOT / 'stereo-tablet-20261219/stereo-candidate.json').read_text())
mapper = namespace['StereoMapper'](calibration)

for name in ('face-window-mouth-8s', 'face-window-eye-controlled',
             'face-window-left-redo', 'face-window-center-redo',
             'face-window-right-redo'):
    with np.load(ROOT / (name + '.npz')) as sample:
        points = sample['points']
        dvs_bgr = sample['dvs_color']
    if points.shape != (98, 2):
        continue
    eyes = (points[60:68].mean(axis=0), points[68:76].mean(axis=0))
    depth = mapper.rgb_k[0, 0] * 63 / np.linalg.norm(eyes[0] - eyes[1])
    projected = mapper.project(points, depth)
    image = Image.fromarray(dvs_bgr[:, :, ::-1])
    draw = ImageDraw.Draw(image)
    for first, end, color in ((60, 68, '#00ffff'), (68, 76, '#ffff00'),
                              (51, 60, '#ff00ff'), (76, 96, '#ffffff')):
        for x, y in projected[first:end]:
            draw.ellipse((x-3, y-3, x+3, y+3), outline=color, width=2)
    image.save(ROOT / (name + '-projection.png'))
    print(name, 'depth_mm', round(float(depth)),
          'eyes_dvs', np.round(projected[[63, 71]], 1).tolist())
