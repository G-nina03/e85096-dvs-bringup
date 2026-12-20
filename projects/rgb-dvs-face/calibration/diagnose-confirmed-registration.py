"""Compare the confirmed RGB landmarks against decoded raw DVS activity."""
import json
from pathlib import Path
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
ns = {'np': np}
source = (ROOT.parent/'board-ssh/stereo-event.py').read_text()
exec(source[source.index('class StereoMapper:'):source.index('class EventRegionTracker:')], ns)
mapper = ns['StereoMapper'](json.loads((ROOT/'stereo-tablet-20261219/stereo-candidate.json').read_text()))
with np.load(ROOT/'evidence/evidence-1797745584835492025.npz') as data:
    i,j = data['ov_jpeg_offsets'][:2]
    frame = cv2.imdecode(data['ov_jpeg_bytes'][i:j],cv2.IMREAD_COLOR)
    points = data['ov_landmarks'][0]
with np.load(ROOT/'evidence/confirmed-raw-counts.npz') as data:
    counts = data['polarity_counts'].sum(0)[::-1]
level = np.log1p(counts)
gray = np.uint8(np.minimum(255,level/max(1,np.percentile(level,99.5))*255))
event = cv2.cvtColor(gray,cv2.COLOR_GRAY2BGR)
depth = float(mapper.rgb_k[0,0]*63/np.linalg.norm(points[60:68].mean(0)-points[68:76].mean(0)))
projected = mapper.project(points,depth)
for point in points:
    cv2.circle(frame,tuple(np.rint(point).astype(int)),2,(0,255,0),-1)
for point in projected:
    cv2.circle(event,tuple(np.rint(point).astype(int)),3,(0,255,0),-1)
cv2.putText(frame,'Recorded OV + landmarks',(10,28),cv2.FONT_HERSHEY_SIMPLEX,.7,(0,255,255),2)
cv2.putText(event,f'Raw DVS activity + projection, depth {depth:.0f}mm',(10,28),cv2.FONT_HERSHEY_SIMPLEX,.7,(0,255,255),2)
cv2.imwrite(str(ROOT/'confirmed-registration.png'),np.hstack((frame,cv2.resize(event,(640,480)))))
print('depth_mm',depth,'Saved confirmed-registration.png')
