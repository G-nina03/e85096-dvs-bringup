"""Latest-only RGB worker. Pixels and metadata are published under one short lock."""
class RgbProcess:
    HEADER = 16384
    SIZE = HEADER + OV_BYTES + 2*OV_WIDTH*OV_HEIGHT*4

    def __init__(self, directory, program=None):
        self.directory=Path(directory)
        self.path=self.directory/'frames/rgb-shared'
        self.fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
        os.ftruncate(self.fd,self.SIZE)
        self.memory=mmap.mmap(self.fd,self.SIZE)
        self.sequence=None
        self.child=subprocess.Popen([sys.executable,'-B',str(program or '/home/ina/.e850-dual/dual-hdmi.py'),
                                     'rgb',str(directory)])

    def read(self):
        import numpy as np
        if self.child.poll() is not None:
            raise RuntimeError('RGB worker exited: '+str(self.child.returncode))
        fcntl.flock(self.fd,fcntl.LOCK_SH)
        try:
            size=struct.unpack_from('<I',self.memory)[0]
            if not size:return None
            meta=json.loads(self.memory[4:4+size])
            identity=(meta['profile'],meta['sequence'])
            if identity==self.sequence:return None
            self.sequence=identity
            a=self.HEADER;b=a+OV_BYTES;c=b+OV_WIDTH*OV_HEIGHT*4
            bgr=np.frombuffer(self.memory,'u1',OV_BYTES,a).reshape(OV_HEIGHT,OV_WIDTH,3).copy()
            raw=np.frombuffer(self.memory,'<u4',OV_WIDTH*OV_HEIGHT,b).reshape(OV_HEIGHT,OV_WIDTH).copy()
            annotated=np.frombuffer(self.memory,'<u4',OV_WIDTH*OV_HEIGHT,c).reshape(OV_HEIGHT,OV_WIDTH).copy()
        finally:fcntl.flock(self.fd,fcntl.LOCK_UN)
        return meta,bgr,raw,annotated

    def close(self):
        if self.child.poll() is None:
            self.child.terminate()
            try:self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:self.child.kill();self.child.wait(timeout=3)
        self.memory.close();os.close(self.fd)
        self.path.unlink(missing_ok=True)


def run_rgb_process(directory):
    import numpy as np
    frames=directory/'frames'
    if (frames/'onboard').exists():
        os.sched_setaffinity(0,{5})
        globals()['TRACK_HISTORY_SECONDS']=3.2
        print('RGB CPU [5], onboard anchor history 3.2s',flush=True)
    if (frames/'cpu-isolated').exists():
        allowed=sorted(os.sched_getaffinity(0));os.sched_setaffinity(0,{allowed[min(1,len(allowed)-1)]})
        print('RGB CPU '+str(sorted(os.sched_getaffinity(0))),flush=True)
    fd=os.open(frames/'rgb-shared',os.O_RDWR)
    memory=mmap.mmap(fd,RgbProcess.SIZE)
    tracker=LandmarkTracker(frames/'face.json')
    previous=None;profile=None
    processed=0;work=0.;at=time.monotonic()
    try:
        while not (frames/'stop').exists():
            tick=time.monotonic()
            try:
                metadata=json.loads((frames/'ov-profile.json').read_text())
                if metadata['profile']!=profile:
                    profile=metadata['profile'];previous=None
                    tracker=LandmarkTracker(frames/'face.json')
                video_fd=os.open(frames/'ov.bgr',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                with os.fdopen(video_fd,'rb') as video:frame=video.read(OV_BYTES+5)
                if len(frame)!=OV_BYTES+4:time.sleep(.002);continue
                sequence,=struct.unpack_from('!I',frame)
                if sequence==previous:time.sleep(.002);continue
                previous=sequence
                started=time.monotonic()
                bgr=np.frombuffer(frame,'u1',offset=4).reshape(OV_HEIGHT,OV_WIDTH,3)
                color=bgr.astype('<u4')
                raw=color[:,:,0]|(color[:,:,1]<<8)|(color[:,:,2]<<16)
                annotated=raw.copy()
                anchored,reliable,displacement=tracker.update(sequence,bgr)
                overlay=draw_overlay(annotated,tracker)
                publish_display_frame(directory,frame)
                meta=dict(sequence=sequence,profile=profile,received=tick,
                          anchor_at=tracker.anchor_at,points=None if tracker.points is None else tracker.points.tolist(),
                          anchored=int(anchored),reliable=int(reliable),displacement=float(displacement),overlay=int(overlay))
                data=json.dumps(meta,separators=(',',':')).encode()
                if len(data)+4>RgbProcess.HEADER:raise ValueError('RGB metadata too large')
                fcntl.flock(fd,fcntl.LOCK_EX)
                try:
                    a=RgbProcess.HEADER;b=a+OV_BYTES;c=b+raw.nbytes
                    memory[a:b]=bgr.tobytes();memory[b:c]=raw.tobytes();memory[c:]=annotated.tobytes()
                    memory[4:4+len(data)]=data;struct.pack_into('<I',memory,0,len(data))
                finally:fcntl.flock(fd,fcntl.LOCK_UN)
                processed+=1;work+=time.monotonic()-started
                if time.monotonic()-at>=5:
                    print('RGB WORKER %.2f/s processing %.2fms/frame'%(processed/(time.monotonic()-at),1000*work/max(1,processed)),flush=True)
                    processed=0;work=0.;at=time.monotonic()
            except (FileNotFoundError,json.JSONDecodeError):time.sleep(.005)
    finally:memory.close();os.close(fd)

