"""Compare calibration error scale with projected face-part ROI geometry."""

import json
import ast
from pathlib import Path

import numpy as np


ROOT = Path(__file__).parent
profile = json.loads((ROOT / 'stereo-tablet-20261219/stereo-candidate.json').read_text())
mapper_source = ROOT.parent / 'board-ssh/stereo-event.py'
tree = ast.parse(mapper_source.read_text(encoding='utf-8'))
mapper_class = next(node for node in tree.body
                    if isinstance(node, ast.ClassDef) and node.name == 'StereoMapper')
namespace = {'np': np}
exec(compile(ast.Module(body=[mapper_class], type_ignores=[]),
             str(mapper_source), 'exec'), namespace)
Mapper = namespace['StereoMapper']
mapper = Mapper(profile)
rms_full = [2 * float(item['rms_px']) for item in profile['held_out']]
rows = []
for path in sorted(ROOT.glob('face-window-*.npz')):
    with np.load(path) as sample:
        if 'points' not in sample:
            continue
        points = sample['points']
    if points.shape != (98, 2) or not np.isfinite(points).all():
        continue
    eyes = [points[60:68], points[68:76]]
    eye_distance = float(np.linalg.norm(eyes[0].mean(axis=0) - eyes[1].mean(axis=0)))
    if eye_distance <= 0:
        continue
    depth = float(mapper.rgb_k[0, 0] * 63 / eye_distance)
    if not 400 <= depth <= 850:
        continue
    parts = {}
    padded = {}
    for name, region, margin in (('eye_a', eyes[0], 4), ('eye_b', eyes[1], 4),
                                 ('mouth', points[76:96], 5)):
        projected = mapper.project(region, depth)
        size = projected.max(axis=0) - projected.min(axis=0)
        parts[name] = [round(float(v), 1) for v in size]
        lo, hi = region.min(axis=0) - margin, region.max(axis=0) + margin
        rectangle = np.array([lo, [hi[0], lo[1]], hi, [lo[0], hi[1]]])
        projected_roi = mapper.project(rectangle, depth)
        padded_size = projected_roi.max(axis=0) - projected_roi.min(axis=0)
        padded[name] = [round(float(v), 1) for v in padded_size]
    rows.append({'capture': path.name, 'estimated_depth_mm': round(depth, 1),
                 'raw_landmark_wh_px': parts, 'runtime_padded_roi_wh_px': padded})

output = {
    'held_out_target_rms_full_dvs_px': [round(v, 2) for v in rms_full],
    'held_out_error_note': 'target circle center reprojection; not measured facial landmark error',
    'event_cell_full_dvs_px': 6,
    'face_capture_count': len(rows),
    'captures': rows,
}
(ROOT / 'roi-uncertainty.json').write_text(json.dumps(output, indent=2) + '\n')
print('valid face captures', len(rows), 'held-out full-DVS RMS', output['held_out_target_rms_full_dvs_px'])
if rows:
    for part in ('eye_a', 'eye_b', 'mouth'):
        raw = np.asarray([row['raw_landmark_wh_px'][part] for row in rows])
        sizes = np.asarray([row['runtime_padded_roi_wh_px'][part] for row in rows])
        print(part, 'raw median', np.median(raw, axis=0).round(1).tolist(),
              'padded median', np.median(sizes, axis=0).round(1).tolist(),
              'padded minimum', sizes.min(axis=0).round(1).tolist())
