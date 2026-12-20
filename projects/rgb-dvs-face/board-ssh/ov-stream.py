"""Send the decoded OV5647 preview over the current SSH stream."""

import queue
import os
import atexit
import json
import struct
import sys
import threading
import time
import zlib
from pathlib import Path


def max_soc_temp_milli():
    readings = [int(path.read_text().strip()) for path in
                Path('/sys/class/thermal').glob('thermal_zone*/temp')]
    if not readings or min(readings) <= 0:
        raise RuntimeError('OV thermal sensors unavailable')
    return max(readings)
# BEGIN PROJECT JPEG
"""Small bounded TurboJPEG wrapper, embedded in both project stream programs."""
import ctypes


class ProjectJPEG:
    def __init__(self,path):
        c=ctypes
        self.lib=c.CDLL(str(path))
        lib=self.lib
        lib.tjInitCompress.restype=lib.tjInitDecompress.restype=c.c_void_p
        lib.tjCompress2.argtypes=[c.c_void_p,c.c_char_p,c.c_int,c.c_int,c.c_int,c.c_int,
                                 c.POINTER(c.c_void_p),c.POINTER(c.c_ulong),c.c_int,c.c_int,c.c_int]
        lib.tjDecompressHeader3.argtypes=[c.c_void_p,c.c_char_p,c.c_ulong]+[c.POINTER(c.c_int)]*4
        lib.tjDecompress2.argtypes=[c.c_void_p,c.c_char_p,c.c_ulong,c.c_void_p,c.c_int,c.c_int,c.c_int,c.c_int,c.c_int]
        lib.tjFree.argtypes=[c.c_void_p]
        lib.tjDestroy.argtypes=[c.c_void_p]
        lib.tjGetErrorStr2.argtypes=[c.c_void_p]
        lib.tjGetErrorStr2.restype=c.c_char_p
        self.encoder=lib.tjInitCompress()
        self.decoder=lib.tjInitDecompress()
        if not self.encoder or not self.decoder:
            raise RuntimeError('JPEG context allocation failed')

    def fail(self,handle):
        raise ValueError('JPEG: '+self.lib.tjGetErrorStr2(handle).decode(errors='replace'))

    def encode(self,pixels,width,height,quality=85):
        if (len(pixels)!=width*height*3 or not (0<width<=960 and 0<height<=720)
                or not isinstance(quality,int) or not 1<=quality<=100):
            raise ValueError('Invalid JPEG input geometry')
        pointer=ctypes.c_void_p()
        size=ctypes.c_ulong()
        try:
            # TJPF_BGR=1, TJSAMP_420=2, TJFLAG_FASTDCT=2048.
            result=self.lib.tjCompress2(self.encoder,pixels,width,width*3,height,1,
                                       ctypes.byref(pointer),ctypes.byref(size),2,quality,2048)
            if result:
                self.fail(self.encoder)
            if not 0<size.value<=width*height*3+1024:
                raise ValueError('Oversized JPEG output')
            return ctypes.string_at(pointer,size.value)
        finally:
            if pointer.value:
                self.lib.tjFree(pointer)

    def decode(self,jpeg,width,height):
        if not (0<width<=960 and 0<height<=720) or len(jpeg)>width*height*3+1024:
            raise ValueError('Invalid JPEG packet size')
        actual_w,actual_h,subsampling,colorspace=(ctypes.c_int() for _ in range(4))
        if self.lib.tjDecompressHeader3(self.decoder,jpeg,len(jpeg),ctypes.byref(actual_w),
                                       ctypes.byref(actual_h),ctypes.byref(subsampling),ctypes.byref(colorspace)):
            self.fail(self.decoder)
        if (actual_w.value,actual_h.value)!=(width,height):
            raise ValueError('JPEG dimensions do not match negotiated video')
        output=ctypes.create_string_buffer(width*height*3)
        if self.lib.tjDecompress2(self.decoder,jpeg,len(jpeg),output,width,width*3,height,1,2048|256):
            self.fail(self.decoder)
        return output.raw

    def close(self):
        self.lib.tjDestroy(self.encoder)
        self.lib.tjDestroy(self.decoder)

# END PROJECT JPEG

stream = sys.stdout.buffer
sys.stdout = sys.stderr
capture = Path("/opt/e850-hdmi-runtime/ov5647-cap.py")
source = capture.read_text()
anchor = "live = (DvsLive() if a.raw8 else Live(a.W, a.H)) if a.live else None"
if source.count(anchor) != 1:
    raise RuntimeError("Unsupported OV5647 capture program")
# Pablo unmaps/remaps the capture dma-buf per frame (also used by DVS). Cached
# buffers avoid slow scalar reads from uncached memory while holding the GIL.
heap_anchor = "cached = os.open('/dev/dma_heap/system', os.O_RDWR) if a.live and a.raw8 else heap"
if source.count(heap_anchor) != 1:
    raise RuntimeError('Unsupported capture heap selection')
source = source.replace(heap_anchor, "cached = os.open('/dev/dma_heap/system', os.O_RDWR) if a.live else heap")

CAPTURE_WIDTH, CAPTURE_HEIGHT = 1920, 1080
# 4:3 bottom-aligned ROI; preserve Bayer phase with even offsets and sizes.
RAW_ROI = (320, 120, 1280, 960)
PROFILE = '1080p30-roi320-120-1280-960-rgb640x480'
SENSOR_CROP = False
SENSOR_ROI = RAW_ROI
parameter = Path('/sys/module/is_cis_ov5647/parameters/roi')
if parameter.exists() and parameter.read_text().strip() != 'off':
    SENSOR_ROI = tuple(map(int,parameter.read_text().strip().split(',')))
    CAPTURE_WIDTH,CAPTURE_HEIGHT = SENSOR_ROI[2:]
    RAW_ROI = (0,0,CAPTURE_WIDTH,CAPTURE_HEIGHT)
    SENSOR_CROP = True
    PROFILE = 'sensor-roi-v1:'+','.join(map(str,SENSOR_ROI))


def hold_cpu_frequency():
    saved = []
    for policy in Path('/sys/devices/system/cpu/cpufreq').glob('policy*'):
        target = policy/'scaling_min_freq'
        try:
            before = target.read_text()
            ceiling = (policy/'scaling_max_freq').read_text()
            target.write_text(ceiling)
            saved.append((target,before))
        except OSError as error:
            print(f'OV CPU frequency: {error}',file=sys.stderr,flush=True)
    def restore():
        for target,before in saved:
            try:
                target.write_text(before)
            except OSError:
                pass
    atexit.register(restore)
    print('OV CPU frequency floor held during streaming; restore on exit',file=sys.stderr,flush=True)


def create_sender(base):
    class NetworkPreview(base):
        def __init__(self, width, height):
            import numpy as np

            self.np = np
            self.w, self.h = width, height
            self.roi = RAW_ROI if (width,height)==(1920,1080) else (0,0,width,height)
            if SENSOR_CROP:
                self.roi = (0,0,width,height)
            self.sensor_roi = SENSOR_ROI
            self.sequence_base = int(time.monotonic()*1000)&0x7fffffff
            self.crop_w, self.crop_h = self.roi[2:]
            self.luts = None
            self.n = 0
            self.raw_frames = queue.Queue(maxsize=1)
            self.frames = queue.Queue(maxsize=1)
            self.failed = False
            self.received = self.sent = self.raw_dropped = self.preview_dropped = 0
            self.convert_seconds = self.send_seconds = 0.0
            self.compress_seconds = self.write_seconds = 0.0
            self.sent_bytes = 0
            self.stats_at = time.monotonic()
            self.stats_counts = (0, 0, 0)
            threading.Thread(target=self.convert, daemon=True).start()
            threading.Thread(target=self.send, daemon=True).start()
            print("OV5647 horizontal flip on; preview FPS cap removed; latest-frame queues", file=sys.stderr, flush=True)
            print(f'OV profile {PROFILE}; capture {width}x{height}; RAW ROI {self.roi}; '
                  f'BGR {self.crop_w//2}x{self.crop_h//2}',file=sys.stderr,flush=True)

        def send(self):
            try:
                if os.environ.get('OV_ONBOARD')=='1':os.sched_setaffinity(0,{1})
                codec=ProjectJPEG('/tmp/ondevice-ssh/libturbojpeg.so.0')
                while True:
                    sequence, pixels = self.frames.get()
                    started = time.monotonic()
                    data = b'OVR3'+struct.pack('!HH4H',self.crop_w//2,self.crop_h//2,*self.sensor_roi)+codec.encode(pixels,self.crop_w//2,self.crop_h//2)
                    if os.environ.get('OV_ONBOARD')=='1':
                        p=Path('/tmp/ondevice-ssh/onboard/onboard-input.next')
                        p.write_bytes(struct.pack('!I',self.sequence_base+sequence)+data[16:])
                        p.replace(p.with_name('onboard-input.bin'))
                    compressed_at = time.monotonic()
                    stream.write(struct.pack("!II", self.sequence_base+sequence, len(data)))
                    stream.write(data)
                    stream.flush()
                    self.sent += 1
                    self.send_seconds += time.monotonic() - started
                    self.compress_seconds += compressed_at-started
                    self.write_seconds += time.monotonic()-compressed_at
                    self.sent_bytes += len(data)
            except (OSError, ValueError):
                import traceback
                traceback.print_exc(file=sys.stderr)
                self.failed = True

        def show(self, buf):
            if self.failed:
                raise KeyboardInterrupt
            self.received += 1
            try:
                self.raw_frames.get_nowait()
                self.raw_dropped += 1
            except queue.Empty:
                pass
            # Capture buffers can be reused immediately after show() returns.
            # A contiguous memcpy is much faster than NumPy's strided tobytes
            # while holding the GIL. Crop in the worker after DMA ownership ends.
            self.raw_frames.put_nowait(bytes(buf[:self.w*self.h*2]))
            now = time.monotonic()
            if now - self.stats_at >= 5:
                elapsed = now - self.stats_at
                before = self.stats_counts
                print(f"OV pipeline: capture {(self.received-before[0])/elapsed:.1f}/s; "
                      f"converted {(self.n-before[1])/elapsed:.1f}/s; sent {(self.sent-before[2])/elapsed:.1f}/s; "
                      f"convert {1000*self.convert_seconds/max(1,self.n-before[1]):.1f} ms/frame; "
                      f"compress/send {1000*self.send_seconds/max(1,self.sent-before[2]):.1f} ms/frame; "
                      f"compress {1000*self.compress_seconds/max(1,self.sent-before[2]):.1f} ms; "
                      f"write {1000*self.write_seconds/max(1,self.sent-before[2]):.1f} ms; "
                      f"payload {self.sent_bytes/max(1,self.sent-before[2]):.0f} bytes/frame; "
                      f"replaced raw={self.raw_dropped} preview={self.preview_dropped}", file=sys.stderr, flush=True)
                self.stats_at, self.stats_counts = now, (self.received, self.n, self.sent)
                self.convert_seconds = self.send_seconds = 0.0
                self.compress_seconds = self.write_seconds = 0.0
                self.sent_bytes = 0

        def convert(self):
            if os.environ.get('OV_ONBOARD')=='1':os.sched_setaffinity(0,{0})
            try:
                while True:
                    buf = self.raw_frames.get()
                    started = time.monotonic()
                    self.convert_frame(buf)
                    self.convert_seconds += time.monotonic() - started
            except Exception:
                import traceback
                traceback.print_exc(file=sys.stderr)
                self.failed = True

        def convert_frame(self, buf):
            np = self.np
            x,y,w,h = self.roi
            bayer = np.frombuffer(buf,"<u2",self.w*self.h).reshape(self.h,self.w)[y:y+h,x:x+w] & 1023
            blue = bayer[0::2, 0::2]
            green = (bayer[0::2, 1::2] + bayer[1::2, 0::2]) >> 1
            red = bayer[1::2, 1::2]
            if self.luts is None or self.n % 30 == 0:
                self.update_luts(red, green, blue)
            lb, lg, lr = self.luts
            # XRGB8888 in little-endian memory is B, G, R, X.
            pixels = (lb[blue] | lg[green] | lr[red]).astype("<u4", copy=False)
            bgr = pixels.view("u1").reshape(self.crop_h // 2, self.crop_w // 2, 4)[:, :, :3]
            self.n += 1
            try:
                self.frames.get_nowait()
                self.preview_dropped += 1
            except queue.Empty:
                pass
            # Mirror the OV5647 preview horizontally. The DVS stream is independent.
            self.frames.put_nowait((self.n, bgr[:, ::-1].tobytes()))
            if self.n % 75 == 0:
                print(f"OV5647 preview frames: {self.n}", file=sys.stderr)

    return NetworkPreview


if os.environ.get('OV_ONBOARD')=='1':os.sched_setaffinity(0,{6,7})
sys.argv = [str(capture), "--live", "-W", str(CAPTURE_WIDTH), "-H", str(CAPTURE_HEIGHT),
            "-n", os.environ.get('OV_CAPTURE_FRAMES','0'), "-t", "6"]
if os.environ.get('OV_HOLD_CPU_MAX', '1') == '1':
    hold_cpu_frequency()
else:
    print('OV CPU frequency governor retained for cool-mode trial',
          file=sys.stderr, flush=True)
exec(compile(source.replace(anchor, "live = create_sender(Live)(a.W, a.H)"), str(capture), "exec"))
