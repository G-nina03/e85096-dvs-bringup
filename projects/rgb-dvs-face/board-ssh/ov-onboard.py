"""Face detection and gaze/AU inference on the COM5 OV board only."""
import argparse,json,os,runpy,struct,sys,time
from pathlib import Path
import numpy as np

BASE=Path(__file__).resolve().parent
api=runpy.run_path(str(BASE/'onboard-models.py'))
JPEG=runpy.run_path(str(BASE/'jpeg-codec.py'))['ProjectJPEG']
parser=argparse.ArgumentParser()
parser.add_argument('--benchmark',type=Path)
parser.add_argument('--runs',type=int,default=3)
args=parser.parse_args()
os.sched_setaffinity(0,{2,3,4,5})
detector=api['Network'](BASE,'retina',threads=4)
multi=api['Network'](BASE,'multitask',threads=4)
codec=JPEG('/tmp/ondevice-ssh/libturbojpeg.so.0')

def infer(image,sequence):
    started=time.monotonic()
    detection=api['decode_detection'](detector.run(api['detection_input'](image)))
    best=api['choose_face'](detection)
    det_at=time.monotonic()
    result=dict(sequence=int(sequence),face=best is not None,ov_affinity=sorted(os.sched_getaffinity(0)))
    if best is not None:
        values=multi.run(api['multitask_input'](image,best))
        raw=best[:4].astype(int)
        clipped=raw.clip((0,0,0,0),(640,480,640,480))
        result.update(bbox=clipped.tolist(),star_bbox=raw.tolist(),confidence=float(best[4]),
                      gaze=values['gaze'].tolist(),aus=values['aus'].tolist())
    ended=time.monotonic()
    result.update(detect_ms=(det_at-started)*1000,multitask_ms=(ended-det_at)*1000,
                  ov_compute_ms=(ended-started)*1000)
    return result

try:
    if args.benchmark:
        with np.load(args.benchmark) as data:images=data['images']
        output=[]
        for repeat in range(args.runs+1):
            for i,image in enumerate(images):
                result=infer(image,i)
                if repeat:output.append(result)
        print('OV_BENCHMARK '+json.dumps(dict(samples=output)),flush=True)
    else:
        last=None;count=0;stats=time.monotonic()
        path=BASE/'onboard-input.bin'
        while not (BASE/'onboard-stop').exists():
            try:payload=path.read_bytes()
            except FileNotFoundError:time.sleep(.005);continue
            sequence=struct.unpack('!I',payload[:4])[0]
            if sequence==last:time.sleep(.003);continue
            last=sequence
            image=np.frombuffer(codec.decode(payload[4:],640,480),'u1').reshape(480,640,3)
            result=infer(image,sequence)
            print(json.dumps(result,separators=(',',':')),flush=True)
            count+=1
            if time.monotonic()-stats>=5:
                print('OV ONBOARD %.2f/s detector %.1fms multitask %.1fms affinity %s'%(
                    count/(time.monotonic()-stats),result['detect_ms'],result['multitask_ms'],
                    result['ov_affinity']),file=sys.stderr,flush=True)
                count=0;stats=time.monotonic()
except BrokenPipeError:
    # The bounded HDMI session closes its receiver during normal shutdown.
    sys.stdout=open(os.devnull,'w')
finally:
    codec.close();detector.close();multi.close()
