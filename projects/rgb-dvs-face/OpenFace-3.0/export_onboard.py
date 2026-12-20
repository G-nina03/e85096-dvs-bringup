"""Export the existing detection/multitask weights; no camera or new training."""
import json
from pathlib import Path
from time import perf_counter
import numpy as np
import torch
import cv2
from reproduce_image import load_models

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'gpu-runtime/onboard'
OUT.mkdir(exist_ok=True)
detector,aligner,predictor=load_models(OUT/'export-log',memory_input=True,threads=2,star_backend='onnx')
image=cv2.imread(str(ROOT/'OpenFace-3.0/images/89.jpg'))
image=cv2.resize(image,(640,480))
det_input=torch.from_numpy(np.ascontiguousarray((cv2.resize(image,(320,240)).astype('f4')-
    np.array([104,117,123],np.float32)).transpose(2,0,1)[None]))
multi_input=predictor.preprocess(image[20:460,20:620])
report={}
with torch.inference_mode():
    for name,network,tensor,names in (
        ('retina',detector.model,det_input,['loc','conf','landms']),
        ('multitask',predictor.model,multi_input,['emotion','gaze','aus'])):
        network.eval()
        torch.onnx.export(network,(tensor,),str(OUT/f'{name}.onnx'),opset_version=17,
                          input_names=['input'],output_names=names,dynamo=False)
        result=network(tensor)
        np.savez(OUT/f'{name}-reference.npz',input=tensor.numpy(),**dict(zip(names,[v.numpy() for v in result])))
        times=[]
        for i in range(7):
            start=perf_counter();network(tensor)
            if i>1:times.append(1000*(perf_counter()-start))
        report[name]=dict(output_shapes={n:list(v.shape) for n,v in zip(names,result)},
            median_pc_torch_ms=float(np.median(times)),parameters=sum(p.numel() for p in network.parameters()))
        print(name,report[name],flush=True)
(OUT/'export-report.json').write_text(json.dumps(report,indent=2)+'\n')
