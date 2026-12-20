"""Inspect whether the printed target is visible in a paired snapshot."""
import argparse
from pathlib import Path

import cv2
import numpy as np

from solve import detect_events, detect_rgb


def inspect(path):
    with np.load(path, allow_pickle=False) as capture:
        rgb = capture['rgb'].copy()
        event = capture['dvs'].copy()
        count = int(capture['dvs_events'])
        profile = str(capture['rgb_profile'])
    rgb_points = detect_rgb(rgb)
    event_points, mode = detect_events(event)
    if rgb_points is not None:
        cv2.drawChessboardCorners(rgb, (4, 11), rgb_points[:, None, :], True)
    event_display = cv2.cvtColor(event, cv2.COLOR_GRAY2BGR)
    if event_points is not None:
        cv2.drawChessboardCorners(event_display, (4, 11), event_points[:, None, :], True)
    preview = np.concatenate((rgb, cv2.resize(event_display, (640, 480))), axis=1)
    output = path.with_suffix('.preview.png')
    cv2.imwrite(str(output), preview)
    print(f'RGB target: {rgb_points is not None}; DVS target: {event_points is not None}; '
          f'events in 120 ms: {count}; DVS mode: {mode}; profile: {profile}')
    print(f'Preview: {output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('pair', type=Path)
    inspect(parser.parse_args().pair)
