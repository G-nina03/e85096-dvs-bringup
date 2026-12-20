"""Compare the board's NumPy preprocessors with the current upstream pipeline."""
from pathlib import Path
import runpy,json
import cv2,numpy as np,torch
import torchvision.transforms.functional as tv
from reproduce_image import import_models
import_models()
from openface.STAR.demo import Alignment,GetCropMatrix,TransformPerspective

ROOT=Path(__file__).resolve().parents[1]
api=runpy.run_path(str(ROOT/'board-ssh/onboard-models.py'))
alignment=Alignment.__new__(Alignment)
alignment.input_size=256;alignment.device=torch.device('cpu')
alignment.getCropMatrix=GetCropMatrix(256,1.,align_corners=True)
alignment.transformPerspective=TransformPerspective(256)
images=[cv2.resize(cv2.imread(str(ROOT/'OpenFace-3.0/images/89.jpg')),(640,480))]
for name in ('eyes-220009','mouth-220944'):
    with np.load(ROOT/'calibration/priority-live-20261220'/f'{name}.npz') as source:
        images.append(source['rgb'][:,:,::-1].copy())
report=[]
for image in images:
    box=np.array([153,91,487,421])
    small=cv2.resize(image,(320,240),interpolation=cv2.INTER_AREA)
    det=np.ascontiguousarray((small.astype('f4')-np.array([104,117,123],'f4')).transpose(2,0,1)[None])
    np.testing.assert_array_equal(api['detection_input'](image),det)
    rgb=image[91:421,153:487,::-1].copy()
    value=tv.resize(torch.from_numpy(rgb.transpose(2,0,1)).float()/255,[224,224],antialias=True)
    expected=tv.normalize(value,[.485,.456,.406],[.229,.224,.225]).numpy()[None]
    actual=api['multitask_input'](image,box)
    multi_error=float(np.max(np.abs(actual-expected)))
    assert multi_error<5e-5,multi_error
    reference,matrix=alignment.preprocess(image,330/200*1.05,320,256)
    actual,inverse=api['star_input'](image,box)
    crop_error=float(np.max(np.abs(actual-reference.numpy())))
    assert crop_error<=2/255+.0001,crop_error
    points=np.linspace(-.8,.8,196,dtype='f4').reshape(1,98,2)
    expected_points=alignment.postprocess(alignment.denorm_points(torch.from_numpy(points)).numpy()[0],np.linalg.inv(matrix))
    np.testing.assert_allclose(api['star_points'](points,inverse),expected_points,atol=.0001)
    report.append(dict(multitask_input_max_abs=multi_error,star_input_max_abs=crop_error))
np.savez_compressed(ROOT/'gpu-runtime/onboard/replay-inputs.npz',images=np.stack(images))
(ROOT/'gpu-runtime/onboard/preprocess-parity.json').write_text(json.dumps(report,indent=2)+'\n')
print('ONBOARD_PREPROCESS_PARITY',report,flush=True)
