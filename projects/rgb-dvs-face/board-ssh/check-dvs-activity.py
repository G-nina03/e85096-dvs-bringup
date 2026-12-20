"""Check provisional DVS region activity and invalid-geometry reset."""
import runpy
from pathlib import Path

import numpy as np


Pilot = runpy.run_path(str(Path(__file__).with_name('dvs_activity.py')))['DvsActivityPilot']
pilot = Pilot()
base = np.array([2.5, 1.9, 1.7])
for _ in range(10):
    assert pilot.step(base, base, True) == (False, False)
for _ in range(10):
    result = pilot.step([6, 5, 1.6], base, True)
assert result == (True, False)
for _ in range(10):
    result = pilot.step([2.7, 2.1, 4.5], base, True)
assert result == (False, True)
assert pilot.step([100, 100, 100], base, False) == (False, False)
assert len(pilot.recent) == 0
print('PASS: DVS eye/mouth activity and invalid-geometry reset')
