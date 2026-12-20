"""Event-count/landmark fusion. Embedded into dual-hdmi.py for verified deployment.

Homography is a face-plane approximation. This detects localized event bursts,
not emotions, abnormality, eye velocity, or a verified blink classification.
"""
import ctypes
import json
import time
from pathlib import Path

import numpy as np


class EventBin(ctypes.Structure):
    _fields_ = [('cur', ctypes.c_uint64), ('t0', ctypes.c_int64),
                ('tu', ctypes.c_int64), ('out', ctypes.c_int64),
                ('start', ctypes.c_uint32), ('last', ctypes.c_uint32),
                ('flags', ctypes.c_uint32), ('step', ctypes.c_uint32),
                ('gap', ctypes.c_uint32), ('pad', ctypes.c_uint32)]


def project_points(points, matrix):
    homogeneous = np.column_stack((points, np.ones(len(points)))) @ matrix.T
    if not np.isfinite(homogeneous).all() or np.any(np.abs(homogeneous[:, 2]) < 1e-6):
        raise ValueError('invalid homography projection')
    return homogeneous[:, :2] / homogeneous[:, 2:]


_FAST_DVS = None
_DVS_FEATURE_POOL = None

def polygon_mask(polygon):
    if _FAST_DVS is not None:return _FAST_DVS.polygon(polygon)
    # Count cells are native 6x6 DVS pixels, in the displayed (flipped) view.
    mask = np.zeros((120, 160), bool)
    # Scan only the bounding rows/columns. The eyes use ~90 of 19,200 cells.
    lo = np.floor(polygon.min(axis=0)/6).clip((0,0),(160,120)).astype(int)
    hi = np.ceil(polygon.max(axis=0)/6).clip((0,0),(160,120)).astype(int)
    x = np.arange(lo[0],hi[0])*6+3
    y = (np.arange(lo[1],hi[1])*6+3)[:,None]
    patch = mask[lo[1]:hi[1],lo[0]:hi[0]]
    for a, b in zip(polygon, np.roll(polygon, -1, axis=0)):
        dy = b[1] - a[1]
        if abs(dy) > 1e-9:
            patch ^= ((a[1] > y) != (b[1] > y)) & (x < (b[0] - a[0]) * (y - a[1]) / dy + a[0])
    return mask


class BurstDetector:
    """Warm up an adaptive baseline, reject global activity, and hold alerts."""
    # Live quiet rates were ~1-3 events/pixel/s. A 5-unit noise floor
    # previously hid both eyes and mouth. Ratios are not velocities.
    RATIO_FLOOR = 1.0

    def __init__(self,regions=3):
        self.mean = np.zeros(regions)
        self.quiet = np.zeros((200,regions))
        self.threshold = np.full(regions, np.inf)
        self.samples = 0
        self.hits = np.zeros(regions, int)
        self.until = np.zeros(regions)
        self.ratios = np.zeros(regions)
        self.peak = np.zeros(regions)
        self.valid = False

    def suppress(self):
        # Require new evidence after any gap. Do not resume an old held alert.
        self.valid = False
        self.hits.fill(0)
        self.until.fill(0)
        self.ratios.fill(0)
        self.peak.fill(0)

    def step(self, rates, counts, reference_rate, now, safe):
        rates, counts = np.asarray(rates), np.asarray(counts)
        if (not safe or not np.isfinite(reference_rate) or reference_rate < 0
                or not np.isfinite(rates).all() or (rates < 0).any()
                or not np.isfinite(counts).all() or (counts < 0).any()):
            self.suppress()
            return np.zeros_like(self.mean,dtype=bool), False
        # The reference excludes eyes/mouth. Reject broad illumination/body motion.
        global_activity = reference_rate > 4 and reference_rate > float(rates.max()) * .65
        if global_activity:
            self.suppress()
            return np.zeros_like(self.mean,dtype=bool), True
        self.valid = self.samples >= 50
        if self.valid and self.samples % 10 == 0:
            # Use a lower quantile rather than tracking the motion itself.
            # At 20 ms/bin, the window holds up to 4 s of valid observations.
            quiet = self.quiet[:min(self.samples,len(self.quiet))]
            a, b = int(len(quiet)*.15), int(len(quiet)*.30)
            ranked = np.partition(quiet,(a,b),axis=0)
            self.mean[:] = np.maximum(ranked[b], self.RATIO_FLOOR)
            spread = np.maximum(.35, 2*(ranked[b]-ranked[a]))
            self.threshold = np.maximum(self.mean*2.5, self.mean+4*spread)
        high = (rates > self.threshold) & (rates > reference_rate*1.8) & (counts >= 30)
        if self.valid:
            np.divide(rates, self.mean, out=self.ratios)
            # Include both bins of the confirmation pair in the visible peak.
            self.peak[(self.until <= now) & ((self.hits == 0) | ~high)] = 0
            self.hits = np.where(high, self.hits + 1, 0)
            self.until[self.hits >= 2] = now + .22
            np.maximum(self.peak, self.ratios, out=self.peak)
            self.peak[(self.until <= now) & ~high] = 0
        active = self.until > now
        self.quiet[self.samples % len(self.quiet)] = np.where(high, self.mean, rates)
        self.samples += 1
        return active, global_activity


class EventFusion:
    def __init__(self, lib, directory, flipped, rgb_size=(320,240), rgb_profile=None):
        self.directory = Path(directory)
        self.config = Path('/home/ina/.e850-dual/fusion-calibration.json')
        self.lib = lib
        self.rgb_size = tuple(rgb_size)
        self.rgb_profile = rgb_profile
        self.source_metadata = {}
        self.state = EventBin(cur=2**64-1, step=20000, gap=3000000)
        self.acc = np.zeros((2, 120, 160), np.uint32)
        lib.dvs_act_bin.argtypes = [ctypes.POINTER(EventBin), ctypes.c_void_p]
        lib.dvs_act_bin.restype = ctypes.c_int
        lib.dvs_surface.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        lib.dvs_surface.restype = ctypes.c_int
        self.flipped = flipped
        self.matrix = None
        self.calibration = None
        self.config_stamp = None
        self.checked = 0
        self.status = 'CALIBRATION REQUIRED'
        self.rois = None
        self.detector = BurstDetector()
        self.active = np.zeros(3, bool)
        self.rates = np.zeros(3)
        self.display_ratios = np.zeros(3)
        self.peak_ratios = np.zeros(3)
        self.bursts_by_region = np.zeros(3, np.int64)
        self.count_after = np.zeros(3)
        self.clock_age_ms = None
        self.bins = self.events = self.alerts = 0
        self.last_event_at = 0
        self.stats_at = time.monotonic()
        self.next_status = 0
        self.history = []
        self.last_center = None
        self.current_center = None
        self.motion_until = 0
        self.global_activity = False

    def suppress(self, status=None, drop_geometry=False):
        self.active.fill(False)
        self.display_ratios.fill(0)
        self.rates.fill(0)
        self.global_activity = False
        self.detector.suppress()
        if status:
            self.status = status
        if drop_geometry:
            self.rois = None
            self.history.clear()
            self.last_center = None

    def reload(self, now):
        if now - self.checked < 1:
            return
        self.checked = now
        try:
            stamp = self.config.stat().st_mtime_ns
            if stamp == self.config_stamp:
                return
            self.config_stamp = stamp
            self.matrix = None
            self.rois = None
            data = json.loads(self.config.read_text())
            matrix = np.asarray(data['homography'], float)
            origin = np.asarray(data['face_eye_center_rgb'], float)
            distance = float(data['face_eye_distance_rgb'])
            errors = np.asarray(data['validation_errors_px'], float)
            rms = float(data['fit_rms_px'])
            if (data['version'] != 1 or data['rgb_size'] != list(self.rgb_size)
                    or data.get('rgb_profile') != self.rgb_profile
                    or data['dvs_size'] != [960, 720]
                    or data['dvs_vertical_flip'] != self.flipped
                    or data['rgb_horizontal_flip'] is not True
                    or matrix.shape != (3, 3) or not np.isfinite(matrix).all()
                    or abs(np.linalg.det(matrix)) < 1e-9
                    or origin.shape != (2,) or not np.isfinite(origin).all()
                    or not np.isfinite(distance) or distance <= 1
                    or errors.shape != (2,) or not np.all((errors >= 0) & (errors <= 18))
                    or not 0 <= rms <= 12):
                raise ValueError('calibration validation/orientation failed')
            self.calibration = data
            self.matrix = matrix
            self.detector = BurstDetector()
            self.peak_ratios.fill(0)
            self.suppress('WAITING FOR FACE', drop_geometry=True)
            print('FUSION calibration loaded: held-out errors ' + str(data['validation_errors_px']), flush=True)
        except FileNotFoundError:
            self.matrix = None
            self.config_stamp = None
            self.peak_ratios.fill(0)
            self.suppress('CALIBRATION REQUIRED', drop_geometry=True)
        except (ValueError, KeyError, TypeError) as error:
            self.matrix = None
            self.peak_ratios.fill(0)
            self.suppress('CALIBRATION INVALID', drop_geometry=True)
            print('FUSION calibration rejected: ' + str(error), flush=True)

    def landmarks(self, tracker, now):
        self.current_center = None
        if self.matrix is None:
            self.suppress(drop_geometry=True)
            return
        if (tracker.points is None or tracker.points.shape != (98, 2)
                or not np.isfinite(tracker.points).all() or now - tracker.anchor_at > .7):
            self.suppress('WAITING FOR FACE', drop_geometry=True)
            return
        points = tracker.points.copy()
        center = points[60:76].mean(axis=0)
        self.current_center = center
        eye_distance = float(np.linalg.norm(points[60:68].mean(axis=0) - points[68:76].mean(axis=0)))
        scale = self.rgb_size[0]/320
        if self.last_center is not None and np.linalg.norm(center - self.last_center) > 1.8*scale:
            self.motion_until = now + .2
        self.last_center = center
        expected = float(self.calibration['face_eye_distance_rgb'])
        origin = np.asarray(self.calibration['face_eye_center_rgb'])
        # Conservative head-depth/translation gate for an uncalibrated stereo pair.
        safe = (.88 <= eye_distance / max(expected, 1) <= 1.12
                and np.linalg.norm(center - origin) <= max(12*scale, expected * .35))
        if not safe:
            self.suppress('KEEP CALIBRATED POSE', drop_geometry=True)
            return
        if now < self.motion_until:
            self.suppress('HEAD MOTION - SUPPRESSED')
        regions = []
        for first, end, padding in ((60, 68, 3), (68, 76, 3), (76, 96, 4)):
            padding *= scale
            p = points[first:end]
            lo, hi = p.min(axis=0) - padding, p.max(axis=0) + padding
            regions.append(np.array([lo, [hi[0], lo[1]], hi, [lo[0], hi[1]]]))
        face = points[:33]
        lo, hi = face.min(axis=0), face.max(axis=0)
        face_rect = np.array([lo, [hi[0], lo[1]], hi, [lo[0], hi[1]]])
        try:
            polygons = [project_points(p, self.matrix) for p in regions]
            face_poly = project_points(face_rect, self.matrix)
            masks = [polygon_mask(p) for p in polygons]
            reference = polygon_mask(face_poly)
            for mask in masks:
                reference &= ~mask
            # Cache area once per RGB frame. Invalid geometry never enters the
            # event history and therefore cannot corrupt the rolling baseline.
            sizes = np.array([np.count_nonzero(m) for m in masks] + [np.count_nonzero(reference)])
            if ((sizes[:3] < 4).any() or sizes[3] < 10 or
                    not all((p >= (0, 0)).all() and (p <= (959, 719)).all() for p in polygons)):
                raise ValueError('ROI outside DVS or undersized masks')
            areas = sizes * (36 * .02)
            indices = [np.nonzero(m) for m in (*masks, reference)]
            self.rois = (now, regions, polygons, masks, reference, safe, areas, indices)
            self.history.append(self.rois)
            self.history = [item for item in self.history if now-item[0] < .35]
        except ValueError:
            self.suppress('KEEP CALIBRATED POSE', drop_geometry=True)

    def bin_time(self):
        info = (ctypes.c_uint32 * 4)()
        self.lib.dvs_surface(0, 0, None, info)
        newest = int(info[0])
        offset = int(info[1]) | int(info[2]) << 32
        if offset & (1 << 63):
            offset -= 1 << 64
        elapsed = ((newest - int(self.state.last)) & 0xffffffff) + int(self.state.tu) - (int(self.state.out) + int(self.state.step))
        return (newest + offset - elapsed) / 1e6

    def poll(self, now):
        self.reload(now)
        if self.matrix is None or self.rois is None:
            self.suppress(drop_geometry=True)
        elif now - self.rois[0] > .2:
            self.suppress('WAITING FOR FACE', drop_geometry=True)
        for _ in range(16):  # Drain, but do not starve the display/capture threads.
            result = self.lib.dvs_act_bin(ctypes.byref(self.state), self.acc.ctypes.data)
            if result == 0:
                break
            if result != 1:
                self.detector = BurstDetector()
                self.suppress('BASELINE WARMUP' if self.matrix is not None else None, drop_geometry=True)
                print('FUSION sensor bin reset', flush=True)
                continue
            observer = getattr(self, 'bin_observer', None)
            if observer is not None:
                observer(self.state, self.acc, now, self.flipped)
            counts = self.acc.sum(axis=0, dtype=np.uint64)
            self.bins += 1
            self.events += int(counts.sum())
            self.last_event_at = now
            self.clock_age_ms = (now - self.bin_time()) * 1000
            # Receiver/compositor timestamps are not RGB exposure timestamps.
            # This bound rejects gross clock errors, not a claim of HW synchrony.
            clock_ok = -20 <= self.clock_age_ms <= 180
            if self.rois is None:
                continue
            event_at = now - max(0, self.clock_age_ms / 1000)
            geometry = min(self.history, key=lambda item: abs(item[0]-event_at), default=None)
            if not clock_ok:
                self.suppress('EVENT CLOCK STALE')
                continue
            if geometry is None or abs(geometry[0] - event_at) > .15 or now-geometry[0] > .2:
                self.suppress('WAITING FOR FACE')
                continue
            if event_at < self.motion_until:
                self.suppress('HEAD MOTION - SUPPRESSED')
                continue
            _, _, _, masks, reference, safe, areas, indices = geometry
            if self.flipped:
                counts = counts[::-1]
            totals = np.asarray([int(counts[index].sum()) for index in indices[:3]])
            self.rates = totals / areas[:3]
            reference_rate = float(counts[indices[3]].sum()) / areas[3]
            self.active, self.global_activity = self.detector.step(self.rates, totals, reference_rate, now, safe)
            # Count confirmations, not prolonged display holds or brief gaps
            # during a single burst. Require 250 ms without confirmation.
            confirmed = self.detector.hits >= 2
            starts = confirmed & (event_at >= self.count_after)
            self.count_after[confirmed] = event_at + .25
            self.bursts_by_region += starts
            self.alerts += int(starts.sum())
            self.display_ratios[:] = np.where(self.active, self.detector.peak, self.detector.ratios)
            np.maximum(self.peak_ratios, self.detector.ratios, out=self.peak_ratios)
            self.status = ('GLOBAL ACTIVITY - SUPPRESSED' if self.global_activity else
                           'BASELINE WARMUP' if not self.detector.valid else 'LOCAL EVENT BURSTS')
        if now - self.last_event_at > .2:
            self.suppress('NO RECENT DVS EVENTS' if self.rois is not None else None)
        if now >= self.next_status:
            self.next_status = now + .5
            payload = dict(status=self.status, bins=self.bins, events=self.events,
                           bursts=self.alerts, rate_per_pixel_s=self.rates.tolist(),
                           bursts_by_region=self.bursts_by_region.tolist(),
                           display_ratios=self.display_ratios.tolist(),
                           peak_ratios=self.peak_ratios.tolist(),
                           baseline_rate_per_pixel_s=self.detector.mean.tolist(),
                           threshold_per_pixel_s=self.detector.threshold.tolist() if self.detector.valid else None,
                           ratio_floor_per_pixel_s=self.detector.RATIO_FLOOR,
                           active=self.active.tolist(), clock_age_ms=self.clock_age_ms,
                           rgb_exposure_synchronized=False, updated_monotonic=now)
            self.publish('fusion-status.json', json.dumps(payload, allow_nan=False).encode())
            self.peak_ratios.fill(0)
        if now-self.stats_at >= 5:
            elapsed = now-self.stats_at
            print(f'FUSION {self.status}; bins {self.bins}; {self.events} events; '
                  f'bursts {self.alerts}; rates {np.round(self.rates, 1).tolist()}; '
                  f'event age {self.clock_age_ms} ms', flush=True)
            self.stats_at = now

    def publish(self, name, content):
        import os
        frames = self.directory / 'frames'
        temp = frames / (name + '.next')
        temp.write_bytes(content)
        os.chown(temp, -1, frames.stat().st_gid)
        os.chmod(temp, 0o640)
        temp.replace(frames / name)

    def snapshot(self, bgr, tracker, now, screen=None):
        request = self.directory / 'frames' / 'fusion-snapshot.request'
        if bgr is None or not request.exists():
            return
        import io
        info = (ctypes.c_uint32 * 4)()
        self.lib.dvs_surface(0, 0, None, info)
        surface = np.zeros((360, 480), np.uint8)
        count = self.lib.dvs_surface(info[0], 120000, surface.ctypes.data, info)
        if count < 0:
            return
        if self.flipped:
            surface = surface[::-1].copy()
        # Capture the same native polarity colors as HDMI, before ROI overlays.
        # This is event visualization, not measured natural scene color.
        width, height, stride = (ctypes.c_int() for _ in range(3))
        self.lib.dvs_frame.restype = ctypes.c_void_p
        self.lib.dvs_frame.argtypes = [ctypes.POINTER(ctypes.c_int)] * 3
        pointer = self.lib.dvs_frame(ctypes.byref(width), ctypes.byref(height), ctypes.byref(stride))
        if not pointer or (width.value, height.value) != (960, 720) or stride.value < 3840:
            raise RuntimeError('DVS color snapshot geometry is invalid')
        buffer = (ctypes.c_uint8 * (height.value*stride.value)).from_address(pointer)
        color = np.ndarray((height.value, width.value), dtype='<u4', buffer=buffer,
                           strides=(stride.value, 4)).copy()
        if self.flipped:
            color = color[::-1]
        rgb_color = np.stack(((color >> 16) & 255, (color >> 8) & 255, color & 255), axis=-1).astype(np.uint8)
        # Read back only the project layout on an explicit, one-shot request.
        # A half-resolution sample bounds transfer size over the COM5 stream.
        extra = {}
        if hasattr(self,'event_trace'):
            extra['event_trace_20ms'] = np.asarray(self.event_trace,dtype=np.float32).reshape(-1,23)
            extra['event_trace_columns'] = np.asarray(
                ['board_monotonic_s','left_eye_rate','right_eye_rate','mouth_rate',
                 'left_eye_active','right_eye_active','mouth_active',
                 'common_event_vx_px_s','common_event_vy_px_s','global_activity',
                 'blob_count','blob_label_mask','left_eye_x','left_eye_y',
                 'right_eye_x','right_eye_y','mouth_x','mouth_y','nose_x','nose_y',
                 'ov_anchor_age_s','pilot_eye_activity','pilot_mouth_activity'])
        if screen is not None and screen.shape == (1080,1920):
            extra['hdmi_xrgb_half'] = screen[::2,::2].copy()
        stream = io.BytesIO()
        np.savez_compressed(stream, rgb=bgr, dvs=surface, dvs_color=rgb_color,
                            rgb_profile=self.rgb_profile or '',
                            sensor_roi=np.asarray(self.source_metadata.get('sensor_roi',[]),dtype=np.int32),
                            points=tracker.points if tracker.points is not None else np.empty((0, 2)),
                            captured_monotonic=now, dvs_events=count, dvs_vertical_flip=self.flipped,
                            dvs_color_semantics='native ON/OFF polarity colors, not natural RGB',
                            fusion_status=self.status, activity_ratios=self.display_ratios.copy(),
                            rgb_exposure_synchronized=False, **extra)
        self.publish('fusion-snapshot.npz', stream.getvalue())
        request.unlink(missing_ok=True)
        print(f'FUSION calibration snapshot: native 960x720 color + {count} events in 120 ms surface', flush=True)


# Tiny built-in font avoids installing any graphics/text dependencies on the board.
_FONT = {
 'A':'010101111101101','B':'110101110101110','C':'011100100100011',
 'D':'110101101101110','E':'111100110100111','F':'111100110100100',
 'G':'011100101101011','H':'101101111101101','I':'111010010010111',
 'J':'001001001101010','K':'101101110101101','L':'100100100100111',
 'M':'101111111101101','N':'101111111111101','O':'010101101101010',
 'P':'110101110100100','Q':'010101101111011','R':'110101110101101',
 'S':'011100010001110','T':'111010010010010','U':'101101101101111',
 'V':'101101101101010','W':'101101111111101','X':'101101010101101',
 'Y':'101101010010010','Z':'111001010100111','-':'000000111000000',
 '0':'111101101101111','1':'010110010010111','2':'110001010100111',
 '3':'110001010001110','4':'101101111001001','5':'111100110001110',
 '6':'011100110101010','7':'111001010010010','8':'010101010101010',
 '9':'010101011001110',':':'000010000010000','.':'000000000000010',
 '/':'001001010100100',' ':'000000000000000'}


from functools import lru_cache

@lru_cache(maxsize=256)
def fusion_text_mask(text,scale):
    mask=np.zeros((5*scale,max(0,len(text)*4*scale-scale)),dtype=bool)
    for i,letter in enumerate(text):
        glyph=np.array(list(_FONT.get(letter,_FONT[' '])))=='1'
        mask[:,i*4*scale:(i*4+3)*scale]=np.repeat(np.repeat(glyph.reshape(5,3),scale,0),scale,1)
    mask.flags.writeable=False
    return mask


def fusion_text(image, text, x, y, color=0xffa0e8ff, scale=3):
    text=text.upper()
    mask=fusion_text_mask(text,scale)
    h,w=mask.shape
    if not w or y<0 or y+h>image.shape[0]:return
    if x>=0 and x+w<=image.shape[1]:
        image[y:y+h,x:x+w][mask]=color
        return
    # Preserve the original rule: only draw complete glyphs at clipped edges.
    for i,letter in enumerate(text):
        left=x+i*4*scale
        if 0<=left and left+3*scale<=image.shape[1]:
            image[y:y+h,left:left+3*scale][mask[:,i*4*scale:(i*4+3)*scale]]=color


def fusion_boxes(image, polygons, active, source_size):
    scale = np.array([image.shape[1]/source_size[0], image.shape[0]/source_size[1]])
    for number, polygon in enumerate(polygons):
        color = 0xffff5030 if active[number] else 0xffffce50
        p = polygon * scale
        for a, b in zip(p, np.roll(p, -1, axis=0)):
            length = min(2000, max(2, int(np.max(np.abs(b-a)))+1))
            edge = np.rint(np.linspace(a, b, length)).astype(int)
            x, y = edge.T
            valid = (x >= 0) & (y >= 0) & (x < image.shape[1]-1) & (y < image.shape[0]-1)
            x, y = x[valid], y[valid]
            image[y, x] = color
            image[y+1, x] = color
        name = ('EYE-A', 'EYE-B', 'MOUTH')[number]
        fusion_text(image, name + (' BURST' if active[number] else ''),
                    max(0, int(p[:, 0].min())), max(0, int(p[:, 1].min())-18), color)
