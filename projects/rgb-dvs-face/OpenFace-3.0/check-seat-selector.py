"""Synthetic box tests only. No model weights, camera, or serial connection."""
import json
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
with patch.dict(sys.modules, {name: MagicMock() for name in
                              ("cv2", "numpy", "torch", "serial", "reproduce_image")}):
    Selector = runpy.run_path(str(ROOT / "OpenFace-3.0/live_com5.py"))["SeatSelector"]

with tempfile.TemporaryDirectory(dir=ROOT / "OpenFace-3.0") as tmp:
    root = Path(tmp)
    near = [320, 75, 470, 260, .75]
    far = [35, 50, 92, 135, .99]
    other = [180, 75, 330, 260, .98]
    same_position_small = [365, 118, 425, 196, .99]
    selector = Selector(root)
    assert selector.select([far, near], 640, 480, 1) is near
    assert selector.select([other, near], 640, 480, 1.2) is near
    assert selector.select([other, near], 640, 480, 2.2) is other
    (root / "board-ssh").mkdir()
    (root / "sensor-roi").mkdir()
    (root / "sensor-roi/current-roi.json").write_text(json.dumps({"profile": "current"}))
    config = dict(rgb_profile="current", rgb_size=[640,480], rgb_horizontal_flip=True,
                  face_eye_center_rgb=[395,149], face_eye_distance_rgb=66)
    path = root / "board-ssh/fusion-calibration.json"
    path.write_text(json.dumps(config))
    selector = Selector(root)
    assert selector.seat is not None
    assert selector.select([far], 640, 480, 0) is far
    assert selector.select([far, other, near], 640, 480, .1) is near
    assert selector.select([same_position_small, near], 640, 480, 2) is near
    assert selector.select([[0,0,1,1,.4], [0,1,0,2,.9], [0,0,1,1,float("nan")]], 640, 480, 3) is None
    assert selector.select([], 640, 480, 4) is None
    for edit in ({"rgb_profile":"old"}, {"rgb_size":[320,240]}, {"rgb_horizontal_flip":False}):
        path.write_text(json.dumps({**config, **edit}))
        assert Selector(root).seat is None
    print("PASS seat position, scale, single-face freedom, continuity, expiry, ROI and flip checks")
