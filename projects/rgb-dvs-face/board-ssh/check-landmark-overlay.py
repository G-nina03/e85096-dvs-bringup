"""Verify the official WFLW edge graph and visibility in downscaled HDMI panels.

Reuses approved saved captures only; never opens a camera or records new data.
"""
import ast
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
api = runpy.run_path(str(ROOT/'board-ssh/dual-hdmi.py'), run_name='overlay_check')
tracker = api['LandmarkTracker'](ROOT/'logs/nonexistent-overlay-check.json')
expected = []
for chain, closed in ((range(33),False), (range(33,42),True),
                      (range(42,51),True), (range(51,55),False),
                      (range(55,60),False), (range(60,68),True),
                      (range(68,76),True), (range(76,88),True),
                      (range(88,96),True)):
    points = list(chain)
    expected.extend(zip(points, points[1:]))
    if closed: expected.append((points[-1],points[0]))
assert set(map(tuple,tracker.edges)) == set(expected)
assert len(tracker.edges) == 93 and tracker.edges.max() == 95
assert (54,55) not in expected and (32,33) not in expected

# Isolated diagonal contours must stay continuous at the actual small panel
# and at the half-size review resolution, including different subpixel phases.
for width,height in ((480,360),(240,180)):
    for dx in (0,.4,.8):
        p = np.full((98,2),(450,400),float)
        p[0],p[1] = (50+dx,50.4),(150+dx,127.8)
        sample = SimpleNamespace(points=p,edges=np.array([[0,1]]),
                                 bbox=np.array([300,300,500,450]),gaze=(0,0))
        surface = np.zeros((480,640),np.uint32)
        api['draw_overlay'](surface,sample)
        mask = (surface==0x58ff7d).astype(np.uint8)
        small = cv2.resize(mask,(width,height),interpolation=cv2.INTER_NEAREST)
        roi = small[:height//2,:width//2]
        assert cv2.connectedComponents(roi,connectivity=8)[0] == 2

old_tree = ast.parse((ROOT/'board-ssh/dual-hdmi-before-panels.py').read_text())
old_draw = next(n for n in old_tree.body if isinstance(n,ast.FunctionDef) and n.name=='draw_overlay')
old = dict(OV_WIDTH=640,OV_HEIGHT=480)
exec(compile(ast.Module(body=[old_draw],type_ignores=[]),'previous_overlay','exec'),old)
out = ROOT/'calibration/landmark-overlay-20261220'
out.mkdir(exist_ok=True)
for name in ('eyes-220009','mouth-220944'):
    with np.load(ROOT/'calibration/priority-live-20261220'/f'{name}.npz') as data:
        p = data['points']
        rgb = data['rgb'].astype(np.uint32)
    raw = (rgb[:,:,0]<<16) | (rgb[:,:,1]<<8) | rgb[:,:,2]
    tracker.points = p
    tracker.bbox = np.r_[p.min(axis=0)-6,p.max(axis=0)+6]
    tracker.gaze = (0,0)
    panels = []
    for draw,title in ((old['draw_overlay'],'BEFORE'),(api['draw_overlay'],'AFTER: STAR WFLW 98')):
        surface = raw.copy()
        draw(surface,tracker)
        bgr = np.stack((surface&255,(surface>>8)&255,(surface>>16)&255),axis=-1).astype(np.uint8)
        panel = cv2.resize(bgr,(480,360),interpolation=cv2.INTER_NEAREST)
        cv2.putText(panel,title,(10,25),cv2.FONT_HERSHEY_SIMPLEX,.65,(255,255,255),2)
        panels.append(panel)
    assert cv2.imwrite(str(out/f'{name}-comparison.png'),np.hstack(panels))
result = dict(edges=93,model='STAR WFLW 98',stroke_source_px=3,
              tests=['official topology','open nose chains','unlinked pupils',
                     'connected strokes at 480x360 and 240x180',
                     'approved eyes and mouth captures; no new camera capture'])
(out/'checks.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result))
