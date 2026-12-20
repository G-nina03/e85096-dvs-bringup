"""Compare a proposed pre-transmission OV crop using an existing paired image.

This creates review artifacts only; it does not change either camera stream.
"""
import json
from pathlib import Path
import zlib

import cv2
import numpy as np

cv2.setNumThreads(1)
cv2.ocl.setUseOpenCL(False)
directory = Path(__file__).resolve().parent
with np.load(directory/'fusion-snapshot.npz', allow_pickle=False) as data:
    original = data['rgb'].copy()  # already mirrored 320x240 BGR
    dvs = data['dvs_color'][:, :, ::-1].copy()

# Initial proposal only: center the upper-body subject in this sample.
# Coordinates refer to the mirrored 320x240 preview, not sensor registers.
x, y, width, height = 96, 0, 160, 120
crop = original[y:y+height, x:x+width].copy()
shown = original.copy()
cv2.rectangle(shown, (x,y), (x+width-1,y+height-1), (0,255,255), 1)
panels = [cv2.resize(shown,(640,480),interpolation=cv2.INTER_NEAREST),
          cv2.resize(crop,(640,480),interpolation=cv2.INTER_NEAREST),
          cv2.resize(dvs,(640,480),interpolation=cv2.INTER_NEAREST)]
for panel, label in zip(panels, ('CURRENT + CROP PROPOSAL','CROP ENLARGED AT RECEIVER','DVS - ON/OFF COLOR')):
    cv2.rectangle(panel, (0,0), (639,28), (0,0,0), -1)
    cv2.putText(panel,label,(10,20),cv2.FONT_HERSHEY_SIMPLEX,.6,(255,255,255),1,cv2.LINE_AA)
cv2.imwrite(str(directory/'ov-crop-proposal.png'),np.hstack(panels))
full_compressed = len(zlib.compress(original.tobytes(),1))
crop_compressed = len(zlib.compress(crop.tobytes(),1))
report = dict(sample='fusion-snapshot.npz', active_pipeline_changed=False,
              proposal_roi_in_mirrored_preview=[x,y,width,height],
              full_bgr_bytes=original.nbytes,crop_bgr_bytes=crop.nbytes,
              full_zlib1_bytes=full_compressed,crop_zlib1_bytes=crop_compressed,
              sample_compressed_reduction_percent=round(100*(1-crop_compressed/full_compressed),1),
              sensor_readout_roi_supported_by_current_driver=False,
              camera_viewpoint_registration_still_required=True,
              limitations='One-image byte comparison; not a live bandwidth/FPS benchmark or calibrated FOV match.')
(directory/'ov-crop-proposal.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
