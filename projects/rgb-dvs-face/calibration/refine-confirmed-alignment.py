"""Estimate a local RGB/DVS residual shift from the confirmed recording.

This is a candidate refinement for the current camera arrangement, not a
replacement for stereo calibration or proof of all-depth correspondence.
"""
import json
from pathlib import Path
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
ns = {'np': np}
source = (ROOT.parent/'board-ssh/stereo-event.py').read_text()
exec(source[source.index('class StereoMapper:'):source.index('class EventRegionTracker:')],ns)
mapper = ns['StereoMapper'](json.loads((ROOT/'stereo-tablet-20261219/stereo-candidate.json').read_text()))
with np.load(ROOT/'evidence/evidence-1797745584835492025.npz') as data:
    i,j = data['ov_jpeg_offsets'][:2]
    frame = cv2.imdecode(data['ov_jpeg_bytes'][i:j],cv2.IMREAD_COLOR)
    points = data['ov_landmarks'][0]
with np.load(ROOT/'evidence/confirmed-raw-counts.npz') as data:
    counts = data['polarity_counts'].sum(0)[::-1]
event = np.log1p(counts).astype(np.float32)
event /= max(.01,float(np.percentile(event,99.5)))
gray = cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY).astype(np.float32)/255
depth = float(mapper.rgb_k[0,0]*63/np.linalg.norm(points[60:68].mean(0)-points[68:76].mean(0)))
corners = np.array([[0,0],[639,0],[639,479],[0,479]],np.float32)
matrix = cv2.getPerspectiveTransform(corners,mapper.project(corners,depth).astype(np.float32))
warped = cv2.warpPerspective(gray,matrix,(960,720))
projected = mapper.project(points,depth)
lo = np.floor(projected[:33].min(0)).astype(int).clip((0,0),(959,719))
hi = np.ceil(projected[:33].max(0)).astype(int).clip((0,0),(960,720))
x,y = lo; X,Y = hi


def edges(image):
    blurred = cv2.GaussianBlur(image,(0,0),1.5)
    return cv2.magnitude(cv2.Sobel(blurred,cv2.CV_32F,1,0),
                         cv2.Sobel(blurred,cv2.CV_32F,0,1))


search_x,search_y = max(0,x-120),max(0,y-120)
search_X,search_Y = min(960,X+120),min(720,Y+120)
template = edges(warped)[y:Y,x:X]
search = edges(event)[search_y:search_Y,search_x:search_X]
scores = cv2.matchTemplate(search,template,cv2.TM_CCOEFF_NORMED)
_,score,_,location = cv2.minMaxLoc(scores)
delta = np.array(location)+[search_x-x,search_y-y]
result = dict(method='local gradient template correlation on recorded face',
              native_dvs_shift_px=delta.tolist(),correlation=score,
              nominal_depth_mm=depth, independently_validated=False)
(ROOT/'confirmed-alignment-candidate.json').write_text(json.dumps(result,indent=2)+'\n')
display = cv2.cvtColor(np.uint8(np.minimum(event,1)*255),cv2.COLOR_GRAY2BGR)
for p in projected:
    cv2.circle(display,tuple(np.rint(p).astype(int)),2,(0,0,255),-1)
for p in projected+delta:
    cv2.circle(display,tuple(np.rint(p).astype(int)),2,(0,255,0),-1)
cv2.putText(display,f'Red: stereo / green: residual {delta.tolist()}, NCC {score:.3f}',(8,25),cv2.FONT_HERSHEY_SIMPLEX,.55,(0,255,255),1)
cv2.imwrite(str(ROOT/'confirmed-alignment-candidate.png'),display)
print(json.dumps(result,indent=2))
