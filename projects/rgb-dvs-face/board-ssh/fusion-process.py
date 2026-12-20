"""DVS receiver and analysis process connected by a bounded shared-memory ring.

The native library remains in the capture process. Only decoded bin arrays
cross the ring; no native pointers or camera handles cross processes.
"""
import ctypes
import fcntl
import json
import mmap
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
import types


class DvsBinRing:
    HEADER = struct.Struct('<QQQQ')  # write, read, overwritten bins, resets
    STAMP = struct.Struct('<d')
    CAPACITY = 64
    DATA_BYTES = 2*120*160*4
    STATE_BYTES = ctypes.sizeof(EventBin)
    SLOT_BYTES = STAMP.size+STATE_BYTES+DATA_BYTES
    SIZE = 64+CAPACITY*SLOT_BYTES

    def __init__(self,path,create=False):
        self.path=Path(path)
        self.fd=os.open(path,os.O_RDWR | (os.O_CREAT|os.O_EXCL if create else 0),0o600)
        if create:os.ftruncate(self.fd,self.SIZE)
        if os.fstat(self.fd).st_size!=self.SIZE:raise ValueError('Invalid DVS bin ring size')
        self.memory=mmap.mmap(self.fd,self.SIZE)
        self.observed_at=0.
        self.last_reset=0
        self.last_dropped=0

    def push(self,state,counts,observed_at):
        fcntl.flock(self.fd,fcntl.LOCK_EX)
        try:
            write,read,dropped,resets=self.HEADER.unpack_from(self.memory)
            if write-read>=self.CAPACITY:
                read+=1;dropped+=1
            offset=64+(write%self.CAPACITY)*self.SLOT_BYTES
            self.STAMP.pack_into(self.memory,offset,observed_at)
            offset+=self.STAMP.size
            self.memory[offset:offset+self.STATE_BYTES]=bytes(state)
            offset+=self.STATE_BYTES
            self.memory[offset:offset+self.DATA_BYTES]=counts.tobytes()
            self.HEADER.pack_into(self.memory,0,write+1,read,dropped,resets)
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)

    def reset(self):
        fcntl.flock(self.fd,fcntl.LOCK_EX)
        try:
            write,_,dropped,resets=self.HEADER.unpack_from(self.memory)
            self.HEADER.pack_into(self.memory,0,write,write,dropped,resets+1)
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)

    def pop(self,state_pointer,address):
        fcntl.flock(self.fd,fcntl.LOCK_EX)
        try:
            write,read,dropped,resets=self.HEADER.unpack_from(self.memory)
            if dropped!=self.last_dropped or resets!=self.last_reset:
                self.last_dropped,self.last_reset=dropped,resets
                return 2
            if read==write:return 0
            offset=64+(read%self.CAPACITY)*self.SLOT_BYTES
            self.observed_at=self.STAMP.unpack_from(self.memory,offset)[0]
            offset+=self.STAMP.size
            ctypes.memmove(state_pointer,self.memory[offset:offset+self.STATE_BYTES],self.STATE_BYTES)
            offset+=self.STATE_BYTES
            ctypes.memmove(address,self.memory[offset:offset+self.DATA_BYTES],self.DATA_BYTES)
            self.HEADER.pack_into(self.memory,0,write,read+1,dropped,resets)
            return 1
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)

    def counters(self):
        fcntl.flock(self.fd,fcntl.LOCK_SH)
        try:return self.HEADER.unpack_from(self.memory)
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)

    def close(self):self.memory.close();os.close(self.fd)


def process_atomic(frames,name,data):
    temporary=frames/(name+'.next')
    temporary.write_bytes(data)
    os.chown(temporary,-1,frames.stat().st_gid)
    os.chmod(temporary,0o640)
    temporary.replace(frames/name)


def process_ui_payload(engine,observed):
    rois=engine.rois
    cal=engine.calibration or {}
    urgent=getattr(engine,'urgent_until',np.zeros(3))>time.monotonic()
    if engine.rois is None or engine.status not in ('DVS TRACKING','LOCAL EVENT BURSTS') or not 0<=time.monotonic()-observed<=.12:urgent=np.zeros(3,bool)
    nose=None
    if hasattr(engine,'nose_detector') and engine.rois is not None and engine.status=='DVS TRACKING' and 0<=time.monotonic()-observed<=.12 and time.monotonic()-engine.last_ov_anchor_at<=.9:
        nose=dict(polygon=engine.nose_region_rgb.tolist(),active=bool(engine.nose_detector.until[0]>time.monotonic() or engine.nose_urgent_until>time.monotonic()),candidate=bool(engine.nose_urgent_until>time.monotonic()),ratio=float(engine.nose_detector.ratios[0]))
    return dict(status=engine.status,urgent_candidate=urgent.tolist(),confirmed_active=engine.active.tolist(),nose=nose,
        rois=None if rois is None else [float(rois[0]),[p.tolist() for p in rois[1]],None,None,None,bool(rois[5])],
        active=(engine.active|urgent).tolist(),display_ratios=engine.display_ratios.tolist(),
        calibration={key:cal[key] for key in ('face_eye_center_rgb','face_eye_distance_rgb') if key in cal},
        current_center=None if engine.current_center is None else np.asarray(engine.current_center).tolist(),
        tracker_ready=engine.region_tracker.ready,velocity=engine.region_tracker.velocity.tolist(),
        fine_active=engine.fine_motion.active.tolist(),fine_ratios=engine.fine_motion.ratios.tolist(),
        part_states=list(engine.part_states.states),published_monotonic=time.monotonic(),
        observed_monotonic=observed,bins=engine.bins,events=engine.events)


def process_ui_view(data):
    rois=data['rois']
    if rois is not None:rois=(rois[0],[np.asarray(p) for p in rois[1]],*rois[2:])
    return types.SimpleNamespace(status=data['status'],rois=rois,active=np.asarray(data['active']),nose=data.get('nose'),urgent_candidate=data.get('urgent_candidate'),
        display_ratios=np.asarray(data['display_ratios']),calibration=data['calibration'],
        current_center=None if data['current_center'] is None else np.asarray(data['current_center']),
        region_tracker=types.SimpleNamespace(ready=data['tracker_ready'],velocity=np.asarray(data['velocity'])),
        fine_motion=types.SimpleNamespace(active=np.asarray(data['fine_active']),ratios=np.asarray(data['fine_ratios'])),
        part_states=types.SimpleNamespace(states=tuple(data['part_states'])),
        published_monotonic=data['published_monotonic'],observed_monotonic=data['observed_monotonic'],
        bins=data['bins'],events=data['events'])


def run_fusion_analysis(directory):
    frames=directory/'frames'
    if (frames/'onboard').exists():
        os.sched_setaffinity(0,{6})
        print('DVS ANALYSIS CPU [6]',flush=True)
    if (frames/'cpu-isolated').exists():
        os.sched_setaffinity(0,{min(os.sched_getaffinity(0))})
        print('DVS ANALYSIS CPU '+str(sorted(os.sched_getaffinity(0))),flush=True)
    ring=DvsBinRing(frames/'dvs-bins.map')
    source=ring
    if (frames/'dvs-fast').exists():
        kernels=enable_fast_dvs(os.environ.get('E850_DVS_FAST_LIBRARY','/home/ina/.e850-star/libdvs-fast.so'))
        source=ParallelDvsSource(ring,kernels,workers=2)
        source.start()
        global _DVS_FEATURE_POOL
        _DVS_FEATURE_POOL=None
        print('DVS FAST: 2 native CPU processes, ordered commit, queue capacity 4',flush=True)
    class Method:
        def __init__(self,fn):self.fn=fn
        def __call__(self,*args):return self.fn(*args)
    proxy=types.SimpleNamespace(dvs_act_bin=Method(source.pop),dvs_surface=Method(lambda *a:0))
    if source is not ring:proxy.dvs_prepared_counts=lambda:source.prepared
    engine=StereoEventFusion(proxy,directory,True,(640,480),OV_PROFILE)
    engine.low_latency=source is not ring
    calibration=frames/'analysis-calibration.json'
    if calibration.exists():engine.stereo_config=calibration
    engine.global_blob_tracking=False;engine.max_bins_per_poll=1 if source is not ring else 2
    engine.bin_time=lambda:source.observed_at
    engine.clock_age_source='native bin observation to analysis poll, host monotonic clock'
    stamps={};stats_at=time.monotonic();last_ui=0.;work=[];last_anchor=None
    try:
        while not (frames/'analysis-stop').exists():
            started=time.monotonic()
            for name in ('analysis-config.json','analysis-anchor.json'):
                path=frames/name
                try:
                    stamp=path.stat().st_mtime_ns
                    if stamps.get(name)==stamp:continue
                    value=json.loads(path.read_text());stamps[name]=stamp
                except FileNotFoundError:continue
                if name=='analysis-config.json':
                    engine.rgb_profile=value['metadata']['profile']
                    engine.source_metadata=value['metadata'];engine.flipped=value['flipped']
                    engine.suppress('CALIBRATION REQUIRED',drop_geometry=True)
                    engine.reload(started)
                    last_anchor=None
                elif value['anchor_at']!=last_anchor:
                    engine.landmarks(types.SimpleNamespace(points=np.asarray(value['points']),
                        anchor_at=value['anchor_at']),started)
                    last_anchor=value['anchor_at']
            before=engine.bins;engine.poll(started);ended=time.monotonic()
            if engine.bins!=before or ended-last_ui>.1:
                process_atomic(frames,'analysis-ui.json',json.dumps(process_ui_payload(engine,source.observed_at)).encode())
                last_ui=ended
            if engine.bins!=before:
                work.append((ended-started)*1000)
            if (frames/'analysis-trace.request').exists():
                import io
                output=io.BytesIO();np.savez(output,trace=np.asarray(engine.event_trace,dtype=np.float32).reshape(-1,23))
                process_atomic(frames,'analysis-trace.npz',output.getvalue())
                (frames/'analysis-trace.request').unlink(missing_ok=True)
            if ended-stats_at>=5:
                if work:
                    print('DVS PROCESS bins=%d poll_p50=%.2fms poll_p95=%.2fms queued=%d overwritten=%d' % (
                        engine.bins,np.median(work),np.percentile(work,95),ring.counters()[0]-ring.counters()[1],ring.counters()[2]),flush=True)
                if source is not ring:
                    print('DVS PARALLEL prepared=%d committed=%d pending=%d high_water=%d workers=%d'%(source.submitted,source.committed,source.submitted-source.committed,source.high_water,len(source.worker_ids)),flush=True)
                work=[];stats_at=ended
            time.sleep(max(0,.002-(time.monotonic()-started)))
    finally:
        if source is not ring:
            source.close();_DVS_FEATURE_POOL=None
        ring.close()


class FusionProcess:
    def __init__(self,engine,evidence,program=None):
        self.engine,self.evidence=engine,evidence
        self.frames=engine.directory/'frames'
        self.ring=DvsBinRing(self.frames/'dvs-bins.map',create=True)
        self.stopping=threading.Event();self.process=None;self.thread=None
        self._frame=None;self._snapshot=None;self._seen_anchor=None
        self._view=fusion_display_view(engine,time.monotonic());self._view_stamp=None
        self._error=None;self._closed=False
        self.program=program or '/home/ina/.e850-dual/dual-hdmi.py'

    @property
    def error(self):
        if self._error is not None:return self._error
        if self.process is not None and not self._closed and self.process.poll() is not None:
            return RuntimeError(f'DVS analysis process exited {self.process.returncode}')
        return None

    @property
    def view(self):
        path=self.frames/'analysis-ui.json'
        try:
            stamp=path.stat().st_mtime_ns
            if stamp!=self._view_stamp:
                self._view=process_ui_view(json.loads(path.read_text()));self._view_stamp=stamp
        except FileNotFoundError:pass
        return self._view

    def configure(self,metadata,flipped):
        self.engine.flipped=flipped
        process_atomic(self.frames,'analysis-config.json',json.dumps(dict(metadata=metadata,flipped=flipped)).encode())
        self._seen_anchor=None

    def submit_frame(self,sequence,bgr,points,anchor_at):
        self._frame=(sequence,bgr,None if points is None else points.copy(),anchor_at)
        if points is not None and anchor_at!=self._seen_anchor:
            process_atomic(self.frames,'analysis-anchor.json',json.dumps(dict(points=points.tolist(),anchor_at=anchor_at)).encode())
            self._seen_anchor=anchor_at

    def request_snapshot(self,bgr,points,screen):
        if bgr is None or self._snapshot is not None or not (self.frames/'fusion-snapshot.request').exists():return
        snapshot=(bgr,None if points is None else points.copy(),screen.copy())
        (self.frames/'analysis-trace.request').touch()
        self._snapshot=snapshot

    def start(self):
        (self.frames/'analysis-stop').unlink(missing_ok=True)
        log=open(self.engine.directory/'display.log','ab',buffering=0)
        try:
            self.process=subprocess.Popen([sys.executable,'-B',str(self.program),
                'analysis',str(self.engine.directory)],stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1'))
        finally:log.close()
        self.thread=threading.Thread(target=self._receive,name='dvs-native-receiver',daemon=True)
        self.thread.start()

    def _receive(self):
        state=EventBin(cur=2**64-1,step=20000,gap=3000000)
        counts=np.zeros((2,120,160),np.uint32);stats=time.monotonic()
        try:
            while not self.stopping.is_set():
                now=time.monotonic();frame=self._frame
                self.evidence.poll(now,frame is not None and frame[2] is not None and now-frame[3]<1.5)
                result=self.engine.lib.dvs_act_bin(ctypes.byref(state),counts.ctypes.data)
                if result==1:
                    self.ring.push(state,counts,time.monotonic())
                    self.evidence.on_bin(state,counts,now,self.engine.flipped)
                elif result!=0:self.ring.reset()
                if frame is not None and self.evidence.started is not None:
                    self.evidence.on_frame(frame[0],frame[1],now,frame[2],frame[3])
                snapshot=self._snapshot
                if snapshot is not None and not (self.frames/'analysis-trace.request').exists():
                    with np.load(self.frames/'analysis-trace.npz') as data:
                        self.engine.event_trace=deque(data['trace'].copy(),maxlen=3000)
                    view=self.view
                    for key in ('status','display_ratios'):setattr(self.engine,key,getattr(view,key))
                    config=json.loads((self.frames/'analysis-config.json').read_text())
                    self.engine.rgb_profile=config['metadata']['profile'];self.engine.source_metadata=config['metadata']
                    self.engine.flipped=config['flipped']
                    self.engine.snapshot(snapshot[0],types.SimpleNamespace(points=snapshot[1]),time.monotonic(),snapshot[2])
                    self._snapshot=None
                if now-stats>=5:
                    write,read,dropped,resets=self.ring.counters()
                    print(f'DVS RECEIVER bins={write} queued={write-read} overwritten={dropped} resets={resets}',flush=True)
                    stats=now
                if result==0:self.stopping.wait(.002)
        except Exception as error:
            self._error=error
            import traceback;traceback.print_exc()
        finally:self.evidence.finish()

    def close(self):
        if self._closed:return
        self._closed=True;self.stopping.set()
        if self.thread:self.thread.join()
        (self.frames/'analysis-stop').touch()
        if self.process:
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:self.process.kill();self.process.wait()
        self.ring.close()
        (self.frames/'dvs-bins.map').unlink(missing_ok=True)
