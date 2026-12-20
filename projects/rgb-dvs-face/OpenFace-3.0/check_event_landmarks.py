"""Offline diagnostic: RGB-trained STAR on a bounded recorded event-face crop.

The region is manually bounded for this diagnostic. This is not a validated
DVS face detector, and its points must be checked against visible event edges.
"""
from pathlib import Path
import json
import cv2
import numpy as np
import torch
from reproduce_image import load_models

root = Path(__file__).resolve().parent.parent
output = root/'calibration/dvs-star-check'
_, aligner, _ = load_models(output,memory_input=True,threads=2,star_backend='onnx')
frame = cv2.imread(str(root/'calibration/confirmed-dvs-activity.png'))
box = np.array([[260,20,510,300,1.0]],np.float32)
with torch.inference_mode():
    (points,) = aligner.detect_landmarks(frame,box)
points = np.asarray(points).reshape(98,2)
output.mkdir(exist_ok=True)
(output/'points.json').write_text(json.dumps({'landmarks_xy':points.tolist(),
    'manual_diagnostic_crop':box.tolist(),'validated_on_dvs':False},indent=2))
for p in points:
    cv2.circle(frame,tuple(np.rint(p).astype(int)),2,(0,255,0),-1)
cv2.imwrite(str(output/'overlay.png'),frame)
print('Saved recorded-DVS STAR diagnostic')
