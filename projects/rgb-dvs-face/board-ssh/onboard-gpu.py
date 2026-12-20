"""Local STAR GPU inference and local HDMI anchor publication; no PC client."""
import argparse,json,os,runpy,struct,sys,time
from pathlib import Path
import numpy as np

BASE=Path(__file__).resolve().parent
api=runpy.run_path(str(BASE/'onboard-models.py'))
JPEG=runpy.run_path(str(BASE/'jpeg-codec.py'))['ProjectJPEG']
parser=argparse.ArgumentParser()
parser.add_argument('mode',choices=['receive','gpu','benchmark'])
parser.add_argument('session',type=Path)
parser.add_argument('--input',type=Path)
parser.add_argument('--precision',type=int,default=2)
args=parser.parse_args()
frames=args.session/'frames'

def atomic(name,value):
    temp=frames/(name+'.next')
    temp.write_text(json.dumps(value,separators=(',',':'),allow_nan=False))
    temp.replace(frames/name)

if args.mode=='receive':
    os.sched_setaffinity(0,{0,1})
    for line in sys.stdin:
        if (args.session/'stopped').exists():break
        if not line.startswith('{'):continue
        if len(line)>8192:raise ValueError('Oversized board model packet')
        value=json.loads(line)
        if not isinstance(value.get('sequence'),int):raise ValueError('Missing frame number')
        value['received_monotonic']=time.monotonic()
        atomic('onboard-detection.json',value)
    raise SystemExit(0)

os.sched_setaffinity(0,{7})
network=api['Network'](BASE,'star-wflw-98',backend=3,precision=args.precision)
codec=JPEG(str(BASE/'libturbojpeg.so.0'))

def infer(image,value):
    started=time.monotonic()
    tensor,inverse=api['star_input'](image,value.get('star_bbox',value['bbox']))
    preprocessed=time.monotonic()
    output=network.run(tensor)
    inferred=time.monotonic()
    points=api['star_points'](next(iter(output.values())),inverse)
    result=dict(sequence=value['sequence'],bbox=value['bbox'],
        landmarks=np.rint(points).astype(int).tolist(),gaze=value['gaze'],aus=value['aus'])
    stats=dict(star_ms=(inferred-preprocessed)*1000,star_pre_ms=(preprocessed-started)*1000,
               gpu_host_affinity=sorted(os.sched_getaffinity(0)),**{k:value[k] for k in
               ('detect_ms','multitask_ms','ov_compute_ms')})
    return result,stats

try:
    if args.mode=='benchmark':
        with np.load(args.input) as data:images=data['images']
        packets=json.loads((frames/'ov-benchmark.json').read_text())['samples']
        output=[]
        for value in packets:
            if not value['face']:continue
            result,stats=infer(images[value['sequence']],value)
            output.append(dict(**result,**stats))
        print('ONBOARD_BENCHMARK '+json.dumps(output),flush=True)
    else:
        last=None;last_at=None;count=0;cost=[];intervals=[]
        while not (args.session/'stopped').exists():
            path=frames/'onboard-detection.json'
            try:value=json.loads(path.read_text())
            except FileNotFoundError:time.sleep(.005);continue
            sequence=value['sequence']
            if sequence==last:time.sleep(.003);continue
            last=sequence
            if not value['face']:
                atomic('face.json',dict(sequence=sequence,landmarks=[]));continue
            try:packet=(frames/f'onboard-jpeg-{sequence%128}.bin').read_bytes()
            except FileNotFoundError:continue
            if struct.unpack('!I',packet[:4])[0]!=sequence:continue
            image=np.frombuffer(codec.decode(packet[4:],640,480),'u1').reshape(480,640,3)
            result,stats=infer(image,value)
            atomic('face.json',result)
            now=time.monotonic()
            if last_at is not None:intervals.append(now-last_at)
            last_at=now;count+=1;cost.append(stats['star_ms'])
            stats.update(sequence=sequence,landmarks=98,updates=count,
                detection_receive_to_publish_ms=(now-value['received_monotonic'])*1000,
                update_interval_median_s=float(np.median(intervals)) if intervals else None)
            atomic('onboard-status.json',stats)
            print('ONBOARD UPDATE '+json.dumps(stats),flush=True)
finally:codec.close();network.close()
