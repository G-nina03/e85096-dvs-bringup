"""Provisional DVS-only activity labels inside OV-identified facial regions.

The labels mean event activity in an eye or mouth region. They do not infer
blinks, gaze, intent, or abnormality. OV updates correct region geometry;
the decision itself uses only DVS rates between those updates.
"""
from collections import deque

import numpy as np


def classify_activity(rates, baseline):
    rates = np.asarray(rates, float)
    baseline = np.asarray(baseline, float)
    ratio = rates / np.maximum(baseline, 1)
    eye_gain = np.minimum(ratio[..., 0], ratio[..., 1])
    mouth_gain = ratio[..., 2]
    eye = (eye_gain >= 1.45) & (eye_gain >= mouth_gain * 1.25)
    mouth = ((mouth_gain >= 1.55) &
             (mouth_gain >= ratio[..., :2].mean(axis=-1) * 1.15))
    return eye, mouth


class DvsActivityPilot:
    def __init__(self):
        self.recent = deque(maxlen=10)  # ~200 ms of 20 ms event bins
        self.eye = False
        self.mouth = False

    def reset(self):
        self.recent.clear()
        self.eye = self.mouth = False

    def step(self, rates, baseline, valid):
        if not valid or not np.isfinite(rates).all():
            self.reset()
            return self.eye, self.mouth
        self.recent.append(np.asarray(rates, float).copy())
        if len(self.recent) < self.recent.maxlen:
            self.eye = self.mouth = False
            return self.eye, self.mouth
        median = np.median(np.asarray(self.recent), axis=0)
        eye, mouth = classify_activity(median, baseline)
        self.eye, self.mouth = bool(eye), bool(mouth)
        return self.eye, self.mouth


class FacePartStates:
    """Open/closed observations from RGB landmarks, not DVS energy alone."""
    def __init__(self):
        self.history = deque(maxlen=60)
        self.states = ['UNKNOWN'] * 3
        self.apertures = np.zeros(3)
        self.updated_at = None

    def anchor(self, points, now):
        points = np.asarray(points, float)
        if points.shape != (98, 2) or not np.isfinite(points).all():
            self.reset()
            return
        ratios = []
        for first in (60, 68):
            eye = points[first:first+8]
            width = np.linalg.norm(eye[0]-eye[4])
            if width < 5:
                self.reset()
                return
            gap = sum(np.linalg.norm(eye[a]-eye[b]) for a,b in ((1,7),(2,6),(3,5)))/3
            ratios.append(float(gap/width))
        mouth = points[88:96]
        width = np.linalg.norm(mouth[0]-mouth[4])
        if width < 5:
            self.reset()
            return
        ratios.append(float(sum(np.linalg.norm(mouth[a]-mouth[b])
                                for a,b in ((1,7),(2,6),(3,5)))/3/width))
        self.apertures[:] = ratios
        self.history.append(np.asarray(ratios[:2]))
        reference = np.maximum(np.percentile(np.asarray(self.history),85,axis=0),.18)
        for i in range(2):
            if ratios[i] < max(.10, reference[i]*.60):
                self.states[i] = 'CLOSED'
            elif ratios[i] > max(.14, reference[i]*.75):
                self.states[i] = 'OPEN'
        if ratios[2] > .12:
            self.states[2] = 'OPEN'
        elif ratios[2] < .07:
            self.states[2] = 'CLOSED'
        self.updated_at = now

    def reset(self):
        self.history.clear()
        self.states[:] = ['UNKNOWN'] * 3
        self.apertures.fill(0)
        self.updated_at = None


class FineEventMotion:
    """Short local event changes with a quiet baseline and Poisson noise floor.

    This reports a change near an eyelid/lip; it never assigns open/closed.
    Three 20ms bins are averaged. Two successive excesses confirm a change.
    """
    def __init__(self):
        self.reset()

    def reset(self):
        self.warmup = []
        self.recent = deque(maxlen=3)
        self.mean = np.zeros(3)
        self.ratios = np.zeros(3)
        self.active = np.zeros(3, bool)
        self.hits = np.zeros(3, int)
        self.hold = np.zeros(3, int)

    def step(self, counts, safe):
        counts = np.asarray(counts, float)
        if not safe or counts.shape != (3,) or not np.isfinite(counts).all() or (counts<0).any():
            self.recent.clear()
            self.active.fill(False)
            self.hits.fill(0)
            self.hold.fill(0)
            return self.active
        self.recent.append(counts.copy())
        if len(self.warmup)<50:
            self.warmup.append(counts.copy())
            self.mean[:] = np.maximum(np.median(self.warmup,axis=0),1)
            self.active.fill(False)
            return self.active
        measured = np.mean(self.recent,axis=0)
        self.ratios[:] = measured/self.mean
        excess = np.maximum(self.mean*.15, np.maximum(4,2.5*np.sqrt(self.mean/3)))
        high = measured > self.mean+excess
        self.hits[:] = np.where(high,self.hits+1,0)
        self.hold[:] = np.maximum(self.hold-1,0)
        self.hold[self.hits>=2] = 6
        self.active[:] = self.hold>0
        # Do not adapt the baseline upward into sustained facial activity.
        quiet = ~high & ~self.active
        self.mean[quiet] = .998*self.mean[quiet]+.002*measured[quiet]
        return self.active
