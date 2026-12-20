"""Opt-in bounded recording of the completed HDMI surface, not a re-render.

Only a fresh request file starts a recording. Compression runs off the display
thread; a bounded latest-frame queue cannot stall DVS analysis or grow in RAM.
"""
class HdmiVideoCapture:
    LIMIT = 32 * 1024 * 1024

    def __init__(self, directory, codec_factory=None):
        self.frames = Path(directory)/'frames'
        self.request = self.frames/'hdmi-video.request'
        self.codec_factory = codec_factory or (lambda: ProjectJPEG('/home/ina/.e850-star/libturbojpeg.so.0'))
        self.queue = queue.Queue(maxsize=2)
        self.thread = None
        self.done = threading.Event()
        self.used = False
        self.started = None
        self.next_at = 0.
        self.dropped = 0
        self.rows = []
        self.error = None

    def status(self, value):
        part = self.frames/'hdmi-video.status.next'
        with part.open('w') as output:
            json.dump(value,output)
        os.chown(part,-1,self.frames.stat().st_gid)
        os.chmod(part,0o640)
        part.replace(self.frames/'hdmi-video.status.json')

    @staticmethod
    def encode(codec, surface):
        # Little-endian XRGB is B,G,R,X in memory: TurboJPEG TJPF_BGRX=3.
        h,w = surface.shape
        if (surface.dtype != np.dtype('<u4') or not surface.flags.c_contiguous
                or not 0<w<=1920 or not 0<h<=1080):
            raise ValueError('Invalid HDMI recording surface')
        pointer,size = ctypes.c_void_p(),ctypes.c_ulong()
        try:
            result = codec.lib.tjCompress2(codec.encoder,
                ctypes.cast(surface.ctypes.data,ctypes.c_char_p),w,w*4,h,3,
                ctypes.byref(pointer),ctypes.byref(size),2,75,2048)
            if result: codec.fail(codec.encoder)
            if not 0<size.value<=w*h*4+1024: raise ValueError('Invalid encoded HDMI frame')
            return ctypes.string_at(pointer,size.value)
        finally:
            if pointer.value: codec.lib.tjFree(pointer)

    def _run(self):
        codec = None
        total = 0
        try:
            codec = self.codec_factory()
            with self.partial.open('xb') as output:
                os.chown(self.partial,-1,self.frames.stat().st_gid)
                os.chmod(self.partial,0o640)
                while not self.done.is_set() or not self.queue.empty():
                    try: stamp,surface,observations = self.queue.get(timeout=.05)
                    except queue.Empty: continue
                    payload = self.encode(codec,surface)
                    if total+len(payload)>self.LIMIT:
                        raise RuntimeError('HDMI recording reached 32 MiB limit')
                    self.rows.append(dict(monotonic_s=stamp,offset=total,bytes=len(payload),**observations))
                    output.write(payload)
                    total += len(payload)
                output.flush()
                os.fsync(output.fileno())
            if not self.rows: raise RuntimeError('No HDMI frames recorded')
            self.partial.replace(self.destination)
            metadata = dict(schema=1,source='completed HDMI framebuffer; no replayed overlays',
                file=self.destination.name,width=self.width,height=self.height,
                duration_s=self.duration,target_fps=self.fps,start_monotonic_s=self.started,
                frames=self.rows,dropped=self.dropped,bytes=total,
                state_source='RGB landmark aperture; DVS local event activity',
                timing='Debian compositor monotonic time; excludes monitor scanout')
            path = self.destination.with_suffix('.json')
            with path.open('x') as output: json.dump(metadata,output)
            os.chown(path,-1,self.frames.stat().st_gid)
            os.chmod(path,0o640)
            self.status(dict(state='complete',file=self.destination.name,
                             metadata=path.name,frames=len(self.rows),bytes=total,
                             duration_s=self.duration,dropped=self.dropped))
            print(f'HDMI VIDEO complete: {self.destination.name}, {len(self.rows)} frames, {total} bytes',flush=True)
        except Exception as error:
            self.error = str(error)
            self.done.set()
            self.status(dict(state='error',error=self.error))
            print('HDMI VIDEO error: '+self.error,flush=True)
        finally:
            if codec is not None: codec.close()

    def poll(self, surface, now, fusion=None):
        if self.thread is None:
            if self.used or not self.request.exists(): return
            self.used = True
            try:
                if self.request.stat().st_size>128: raise ValueError('Oversized video request')
                options = json.loads(self.request.read_text())
                duration = float(options['duration_s'])
                fps = int(options.get('fps',15))
                if not (5<=duration<=10 and np.isfinite(duration) and 5<=fps<=15):
                    raise ValueError('Video bounds: 5-10 seconds, 5-15 fps')
                self.duration,self.fps = duration,fps
                self.height,self.width = surface.shape
                self.started,self.next_at = now,now
                self.destination = self.frames/f'hdmi-demo-{time.time_ns()}.mjpg'
                self.partial = self.destination.with_suffix('.mjpg.part')
                self.status(dict(state='recording',duration_s=duration,fps=fps))
                self.thread = threading.Thread(target=self._run,daemon=True)
                self.thread.start()
                print(f'HDMI VIDEO started: {duration}s, {fps} fps',flush=True)
            except Exception as error:
                self.error = str(error)
                self.status(dict(state='error',error=self.error))
            finally:
                self.request.unlink(missing_ok=True)
        if self.thread is None or self.done.is_set(): return
        if now-self.started>=self.duration:
            self.done.set()
            return
        if now<self.next_at: return
        self.next_at = now+1/self.fps
        observations = {}
        if fusion is not None:
            state = getattr(fusion,'part_states',None)
            observations=dict(fusion_status=fusion.status,
                part_states=list(state.states) if state is not None else ['UNKNOWN']*3)
        item = (now,surface.copy(),observations)
        try: self.queue.put_nowait(item)
        except queue.Full:
            try: self.queue.get_nowait(); self.dropped+=1
            except queue.Empty: pass
            try: self.queue.put_nowait(item)
            except queue.Full: self.dropped+=1

    def close(self):
        self.done.set()
        if self.thread is not None: self.thread.join(timeout=5)
