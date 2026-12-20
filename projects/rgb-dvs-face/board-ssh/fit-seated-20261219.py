"""Reproduce the fixed-seat registration and check independent motion samples."""
import hashlib
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import cv2
import numpy as np

cv2.setNumThreads(1)
ROOT = Path(__file__).resolve().parent
LOG = ROOT.parent / 'logs'
M = runpy.run_path(str(ROOT / 'fusion-runtime.py'))
profile = 'sensor-roi-v1:320,120,1280,960'


def sample(label):
    key = 'fusion-pair-' + label
    path = ROOT / (key + '.npz')
    with np.load(path, allow_pickle=False) as z:
        assert str(z['rgb_profile']) == profile and bool(z['dvs_vertical_flip'])
        assert z['rgb'].shape == (480,640,3) and z['dvs'].shape == (360,480)
        pts = np.load(LOG / (key + '-landmarks.npy'), allow_pickle=False).astype(float)
        assert pts.shape == (98,2) and np.isfinite(pts).all()
        return path, pts, cv2.resize(z['dvs'], (960,720))


path, pts, _ = sample('19b-2')
# Manual estimates in the displayed 960x720 DVS coordinate system, using
# the 120ms event surface. Six noisy corners don't warrant perspective terms.
src = pts[[60,64,68,72,76,82]]
dst = np.array([[311,204],[366,216],[419,216],[472,218],[335,350],[457,354]])
coef, _, rank, _ = np.linalg.lstsq(np.c_[src,np.ones(6)], dst, rcond=None)
H = np.vstack([coef.T, [0.,0.,1.]])
fit = np.linalg.norm(M['project_points'](src,H)-dst, axis=1)
rms = float(np.sqrt(np.mean(fit**2)))
# Separately marked nostril shadows are visible in both views. The chin
# contour is too faint to use as a control. Neither control is fitted.
controls = np.array([[374,182],[392,184]])
observed = np.array([[373,287],[425,285]])
check = np.linalg.norm(M['project_points'](controls,H)-observed, axis=1)
print('fit', fit.round(2), 'rms', rms, 'held out', check.round(2))
assert rank == 3 and np.linalg.det(H) > 0 and rms <= 12 and max(check) <= 18
eyes = np.array([pts[60:68].mean(0),pts[68:76].mean(0)])
data = dict(version=1, homography=H.tolist(), rgb_size=[640,480], dvs_size=[960,720],
            rgb_profile=profile, rgb_horizontal_flip=True, dvs_vertical_flip=True,
            snapshot=path.name, snapshot_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            method='Fixed-seat affine least squares. Manually estimated DVS corners. Two held-out nostril shadows.',
            source_points=np.vstack([src,controls]).tolist(), target_points=np.vstack([dst,observed]).tolist(),
            fit_errors_px=fit.tolist(), fit_rms_px=rms, validation_errors_px=check.tolist(),
            face_eye_center_rgb=eyes.mean(0).tolist(), face_eye_distance_rgb=float(np.linalg.norm(eyes[1]-eyes[0])),
            rgb_exposure_synchronized=False)


def validate(landmarks):
    # Use the compositor's actual masks, projection, pose and bounds checks.
    class Native:
        def dvs_act_bin(self): pass
        def dvs_surface(self): pass
    fusion = M['EventFusion'](Native, ROOT, True, (640,480), profile)
    fusion.matrix, fusion.calibration = H, data
    fusion.landmarks(SimpleNamespace(points=landmarks,anchor_at=1),1)
    assert fusion.rois is not None and fusion.rois[5]
    return fusion.rois[2:5]


print('calibration cell counts', [int(m.sum()) for m in validate(pts)[1]])
panels, rows = [], []
# Independent broad search windows in DVS coordinates for the exercise set.
# Locate connected patches of dense events without selecting pixels by RGB ROI.
windows = [(245,155,365,260),(375,165,515,270),(280,300,495,421)]
for i in range(1,7):
    file, landmarks, surface = sample('19c-'+str(i))
    polygons, masks, reference = validate(landmarks)
    heat = cv2.GaussianBlur(surface,(0,0),3.0)
    preview = cv2.cvtColor(heat,cv2.COLOR_GRAY2BGR)
    results = []
    for polygon,(x,y,X,Y) in zip(polygons, windows):
        patch = heat[y:Y,x:X]
        n, labels, stats, centers = cv2.connectedComponentsWithStats((patch>=130).astype('uint8'))
        cv2.polylines(preview,[polygon.round().astype('int32')],True,(63,230,249),2)
        if n == 1 or stats[1:,4].max()<100:
            results.append(None)
            continue
        winner = 1 + int(stats[1:,4].argmax())
        center = centers[winner] + (x,y)
        margin = cv2.pointPolygonTest(polygon.astype('float32'),tuple(center),True)
        cv2.circle(preview,tuple(center.round().astype(int)),5,(0,255,0) if margin>=0 else (0,0,255),-1)
        results.append(dict(dvs_center=center.round(1).tolist(),margin_px=round(margin,1),
                            inside=bool(margin>=0),component_area=int(stats[winner,4])))
    panels.append(preview[130:430,190:580])
    print(file.name, [result and result['margin_px'] for result in results])
    rows.append(dict(file=file.name, left_right_mouth=results))
cv2.imwrite(str(LOG/'fusion-19c-projections.png'), np.vstack([np.hstack(panels[:3]),np.hstack(panels[3:])]))
summary = dict(data, check='120ms event surface, Gaussian sigma 3px, intensity >=130, largest component >=100px in each broad window. Positive margin inside projected region.',exercise=rows)
(LOG/'fusion-19c-validation.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
for j in range(3):
    hits = [r['left_right_mouth'][j] for r in rows if r['left_right_mouth'][j]]
    print('region',j, sum(row['inside'] for row in hits), 'of',len(hits))
    assert len(hits)>=2 and all(row['inside'] for row in hits)
(ROOT/'fusion-calibration.json').write_text(json.dumps(data,indent=2),encoding='utf-8')
