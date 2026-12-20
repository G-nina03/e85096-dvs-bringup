"""Single-owner DVS analysis worker with immutable display publications.

Only this worker calls the fusion engine and evidence recorder. The RGB/HDMI
thread submits its latest frame/anchor and reads the latest published view;
it never waits for a batch of event analysis. Queues hold at most one item.
"""
import threading
import types
import time
from collections import deque


def fusion_display_view(engine, published_at):
    def vector(value):
        return None if value is None else np.asarray(value).copy()
    rois = engine.rois
    if rois is not None:
        rois = (rois[0], [np.asarray(p).copy() for p in rois[1]], *rois[2:])
    tracker = engine.region_tracker
    return types.SimpleNamespace(
        status=engine.status, rois=rois, active=engine.active.copy(),
        display_ratios=engine.display_ratios.copy(), calibration=engine.calibration,
        current_center=vector(engine.current_center),
        region_tracker=types.SimpleNamespace(ready=tracker.ready, velocity=tracker.velocity.copy()),
        fine_motion=types.SimpleNamespace(active=engine.fine_motion.active.copy(),
                                          ratios=engine.fine_motion.ratios.copy()),
        part_states=types.SimpleNamespace(states=tuple(engine.part_states.states)),
        published_monotonic=published_at, bins=engine.bins, events=engine.events)


class FusionWorker:
    def __init__(self, engine, evidence, poll_interval=.004):
        self.engine, self.evidence = engine, evidence
        # Named local regions are the deadline-critical path. A whole-frame
        # connected-component search is optional and remains in legacy mode.
        engine.global_blob_tracking = False
        engine.max_bins_per_poll = 4
        self.poll_interval = poll_interval
        self.stopping = threading.Event()
        self.thread = None
        self.error = None
        self._frame = None
        self._config = None
        self._snapshot = None
        self._snapshot_pending = False
        self._seen_config = None
        self.view = fusion_display_view(engine, time.monotonic())
        self.poll_times = deque(maxlen=2000)
        self.batch_sizes = deque(maxlen=2000)

    def configure(self, metadata, flipped):
        self._config = (dict(metadata), bool(flipped))

    def submit_frame(self, sequence, bgr, points, anchor_at):
        # BGR is the compositor's immutable copy of this frame. Old references
        # remain alive while the worker encodes them; no shared buffer is reused.
        self._frame = (sequence, bgr, None if points is None else points.copy(), anchor_at)

    def request_snapshot(self, bgr, points, screen):
        if bgr is None or self._snapshot_pending:
            return
        if not (self.engine.directory/'frames/fusion-snapshot.request').exists():
            return
        self._snapshot_pending = True
        self._snapshot = (bgr, None if points is None else points.copy(), screen.copy())

    def start(self):
        self.thread = threading.Thread(target=self._run, name='dvs-fusion', daemon=True)
        self.thread.start()

    def close(self):
        self.stopping.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join()

    def _run(self):
        engine = self.engine
        stats_at = time.monotonic()
        previous_frame = None
        previous_anchor = None
        last_publication = 0.0
        try:
            while not self.stopping.is_set():
                started = time.monotonic()
                config = self._config
                if config is not None and config is not self._seen_config:
                    metadata, flipped = config
                    engine.rgb_profile = metadata['profile']
                    engine.source_metadata = metadata
                    engine.flipped = flipped
                    engine.config_stamp = None
                    engine.checked = 0
                    engine.matrix = None
                    engine.suppress('CALIBRATION REQUIRED', drop_geometry=True)
                    self._seen_config = config
                    previous_anchor = None
                frame = self._frame
                if frame is not None and frame is not previous_frame:
                    sequence, bgr, points, anchor_at = frame
                    if points is not None and anchor_at != previous_anchor:
                        engine.landmarks(types.SimpleNamespace(points=points, anchor_at=anchor_at), started)
                        previous_anchor = anchor_at
                    previous_frame = frame
                face_ready = (frame is not None and frame[2] is not None
                              and started-frame[3] < 1.5)
                self.evidence.poll(started, face_ready)
                before = engine.bins
                engine.poll(started)
                ended = time.monotonic()
                batch = engine.bins-before
                if batch:
                    self.poll_times.append((ended-started)*1000)
                    self.batch_sizes.append(batch)
                if frame is not None and self.evidence.started is not None:
                    self.evidence.on_frame(frame[0], frame[1], ended, frame[2], frame[3])
                if batch or ended-last_publication >= .02:
                    self.view = fusion_display_view(engine, time.monotonic())
                    last_publication = ended
                snapshot = self._snapshot
                if snapshot is not None:
                    self._snapshot = None
                    bgr, points, screen = snapshot
                    engine.snapshot(bgr, types.SimpleNamespace(points=points), time.monotonic(), screen)
                    self._snapshot_pending = False
                if ended-stats_at >= 5:
                    if self.poll_times:
                        print('DVS WORKER batches=%d bins=%d poll_p50=%.2fms poll_p95=%.2fms batch_p50=%.1f batch_max=%d' % (
                            len(self.poll_times),sum(self.batch_sizes),np.median(self.poll_times),
                            np.percentile(self.poll_times,95),np.median(self.batch_sizes),max(self.batch_sizes)),flush=True)
                    stats_at = ended
                self.stopping.wait(max(0,self.poll_interval-(time.monotonic()-started)))
        except Exception as error:
            self.error = error
            import traceback
            traceback.print_exc()
        finally:
            self.evidence.finish()
