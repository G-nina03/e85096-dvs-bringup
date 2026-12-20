"""Associate small DVS dots with a calibrated grid prediction.

The prediction only narrows the search. Saved coordinates are centroids of
independently segmented event components. A projective RANSAC rejects wrong
associations. Guided pairs are marked so validation can disclose this method.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

import cv2
import numpy as np

from solve import ROOT, detect_rgb, object_points, rms


def candidates(surface, threshold):
    binary=(surface>=threshold).astype(np.uint8)*255
    binary=cv2.morphologyEx(binary,cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(3,3)))
    _,_,stats,centers=cv2.connectedComponentsWithStats(binary)
    area=stats[1:,cv2.CC_STAT_AREA]
    return centers[1:][(area>=2)&(area<=60)]


def associate(predicted, centers):
    if not len(centers):
        return np.empty(0,np.int32),np.empty((0,2),np.float32)
    distances=np.linalg.norm(predicted[:,None,:]-centers[None,:,:],axis=2)
    used_grid=set()
    used_event=set()
    pairs=[]
    for flat in np.argsort(distances,axis=None):
        i,j=np.unravel_index(flat,distances.shape)
        if distances[i,j]>5:
            break
        if i not in used_grid and j not in used_event:
            used_grid.add(i)
            used_event.add(j)
            pairs.append((i,j))
    indices=np.array([i for i,_ in pairs],np.int32)
    points=np.array([centers[j] for _,j in pairs],np.float32).reshape(-1,2)
    return indices,points


def recover(file, model, pitch_mm):
    with np.load(file,allow_pickle=False) as data:
        if str(data['rgb_profile'])!=model['rgb_profile']:
            raise ValueError(f'RGB profile differs: {file.name}')
        rgb=detect_rgb(data['rgb'])
        if rgb is None:
            return None
        surfaces=[('time',data['dvs'])]
        if data['dvs_color'].shape==(720,960,3):
            color=cv2.resize(data['dvs_color'],(480,360),
                             interpolation=cv2.INTER_AREA).max(axis=2)
            surfaces.append(('polarity-color',color))
    obj=object_points(pitch_mm)
    Kr=np.asarray(model['rgb_K'],float)
    Dr=np.asarray(model['rgb_distortion'],float)
    Ke=np.asarray(model['event_K'],float)
    De=np.asarray(model['event_distortion'],float)
    R=np.asarray(model['rgb_to_event_R'],float)
    T=np.asarray(model['rgb_to_event_T_mm'],float).reshape(3,1)
    okay,rv,tv=cv2.solvePnP(obj,rgb,Kr,Dr)
    if not okay:
        return None
    rr,_=cv2.Rodrigues(rv)
    event_rv,_=cv2.Rodrigues(R@rr)
    predicted,_=cv2.projectPoints(obj,event_rv,R@tv+T,Ke,De)
    predicted=predicted.reshape(-1,2)
    best=None
    for source,surface in surfaces:
        for threshold in (50,70,100,130,160):
            centers=candidates(surface,threshold)
            indices,points=associate(predicted,centers)
            if len(indices)<22:
                continue
            H,inliers=cv2.findHomography(rgb[indices],points,
                                         cv2.RANSAC,2.0)
            if H is None:
                continue
            keep=inliers.ravel().astype(bool)
            selected=indices[keep]
            measured=points[keep]
            if len(selected)<22:
                continue
            span=np.ptp(obj[selected,:2],axis=0)
            if span[0]<pitch_mm*5 or span[1]<pitch_mm*7:
                continue
            projected=cv2.perspectiveTransform(rgb[selected,None,:],H).reshape(-1,2)
            errors=np.linalg.norm(projected-measured,axis=1)
            fit=rms(errors)
            if fit>1.3 or np.percentile(errors,95)>2.2:
                continue
            score=(len(selected),-fit)
            if best is None or score>best[0]:
                best=(score,source,threshold,selected,measured,fit,predicted)
    if best is None:
        return None
    _,source,threshold,indices,points,fit,predicted=best
    digest=hashlib.sha256(file.read_bytes()).hexdigest()
    sidecar=file.with_suffix('.guided.npz')
    np.savez_compressed(sidecar,indices=indices,rgb=rgb[indices],dvs=points,
                        source=source,threshold=threshold,fit_rms=fit,
                        source_sha256=digest)
    with np.load(file,allow_pickle=False) as data:
        preview=cv2.cvtColor(data['dvs'],cv2.COLOR_GRAY2BGR)
    for x,y in predicted:
        cv2.circle(preview,(round(x),round(y)),2,(0,0,255),1)
    for x,y in points:
        cv2.circle(preview,(round(x),round(y)),2,(0,255,0),1)
    cv2.imwrite(str(file.with_suffix('.guided.png')),
                cv2.resize(preview,(960,720),interpolation=cv2.INTER_NEAREST))
    return len(indices),round(fit,3),source,threshold,sidecar


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('seed',type=Path)
    parser.add_argument('--pitch-mm',type=float,required=True)
    args=parser.parse_args()
    folder=args.folder.resolve()
    seed=args.seed.resolve()
    if not folder.is_relative_to(ROOT) or not seed.is_relative_to(ROOT):
        raise ValueError('Project calibration paths only')
    model=json.loads(seed.read_text())
    if not 5<=args.pitch_mm<=40:
        raise ValueError('Invalid physical pitch')
    for file in sorted(p for p in folder.glob('pair-*.npz')
                       if re.fullmatch(r'pair-\d{3}\.npz',p.name)):
        print(file.name,recover(file,model,args.pitch_mm),flush=True)
