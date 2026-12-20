"""Numerical parity and actual model timings without opening any camera."""
import argparse,json,os,runpy,time
from pathlib import Path
import numpy as np

parser=argparse.ArgumentParser()
parser.add_argument('directory',type=Path)
parser.add_argument('--model',choices=['retina','multitask','star-wflw-98'],required=True)
parser.add_argument('--backend',type=int,default=0)
parser.add_argument('--threads',type=int,default=2)
parser.add_argument('--precision',type=int,default=0)
parser.add_argument('--runs',type=int,default=5)
args=parser.parse_args()
api=runpy.run_path(str(Path(__file__).with_name('onboard-models.py')))
network=api['Network'](args.directory,args.model,args.backend,args.threads,args.precision)
try:
    if args.model.startswith('star'):
        data=np.fromfile(args.directory/'star-input.f32','f4')
        expected={'landmarks':np.fromfile(args.directory/'star-landmarks.f32','f4')}
    else:
        with np.load(args.directory/(args.model+'-reference.npz')) as reference:
            data=reference['input'];expected={key:reference[key].ravel() for key in reference.files if key!='input'}
    times=[];errors={}
    for i in range(args.runs+1):
        start=time.monotonic();output=network.run(data);elapsed=(time.monotonic()-start)*1000
        if i:times.append(elapsed)
        for key,target in expected.items():
            if key not in output and args.model.startswith('star'):key=next(iter(output))
            error=float(np.max(np.abs(output[key]-target)))
            errors[key]=max(errors.get(key,0),error)
    if args.model.startswith('star'):
        euclidean=float(np.linalg.norm((next(iter(output.values()))-next(iter(expected.values()))).reshape(98,2)*128,axis=1).max())
        valid=euclidean<=.25
    else:
        euclidean=None;valid=max(errors.values())<(.002 if args.model=='retina' else .01)
    print('BOARD_MODEL_RESULT '+json.dumps(dict(model=args.model,backend=args.backend,threads=args.threads,
        precision=args.precision,median_ms=float(np.median(times)),p95_ms=float(np.percentile(times,95)),
        max_abs_error=errors,max_crop_pixel_error=euclidean,numerical_parity=valid,
        affinity=sorted(os.sched_getaffinity(0)),runs=args.runs)),flush=True)
    if not valid:raise RuntimeError('Numerical parity limit exceeded')
finally:network.close()
