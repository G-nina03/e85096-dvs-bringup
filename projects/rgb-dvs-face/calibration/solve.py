"""Detect the circle grid and fit a fixed RGB/event stereo rig.

The fit is never installed automatically. A separate set of captured poses is
used for the reported validation error.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

import cv2
import numpy as np

cv2.setNumThreads(1)
SHAPE = (4, 11)
STEP_MM = 18.0
ROOT = Path(__file__).resolve().parent


def object_points(pitch_mm=STEP_MM):
    return np.array([[(2*c + r%2)*pitch_mm,r*pitch_mm,0] for r in range(11)
                     for c in range(4)],np.float32)


def blobs(color, min_area=8, max_area=15000, circularity=None):
    params = cv2.SimpleBlobDetector_Params()
    params.minThreshold = 5
    params.maxThreshold = 250
    params.thresholdStep = 10
    params.filterByColor = True
    params.blobColor = color
    params.filterByArea = True
    params.minArea = min_area
    params.maxArea = max_area
    params.filterByCircularity = circularity is not None
    if circularity is not None:
        params.minCircularity = circularity
    params.filterByConvexity = False
    params.filterByInertia = False
    params.minDistBetweenBlobs = 4
    return cv2.SimpleBlobDetector_create(params)


def detect_rgb(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    variants = [gray,cv2.GaussianBlur(gray,(3,3),0.7)]
    for candidate in variants:
        for detector in (blobs(0,20,500,.75),blobs(0,16,1000,.6),
                         blobs(0,8)):
            found, centers = cv2.findCirclesGrid(
                candidate,SHAPE,flags=cv2.CALIB_CB_ASYMMETRIC_GRID|cv2.CALIB_CB_CLUSTERING,
                blobDetector=detector)
            if found:
                return centers.reshape(-1,2).astype(np.float32)
    return None


def detect_events(surface):
    # Motion produces rings rather than filled circles. Bridge short breaks in
    # each bright ring, fill its enclosed center, then detect circle centroids.
    for threshold in (150,100,200):
        binary = (surface >= threshold).astype(np.uint8)*255
        for opening,closing in ((3,9),(3,7),(5,9)):
            opened = cv2.morphologyEx(binary,cv2.MORPH_OPEN,
                cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(opening,opening)))
            filled = cv2.morphologyEx(opened,cv2.MORPH_CLOSE,
                cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(closing,closing)))
            for circularity in (.5,.3):
                found, centers = cv2.findCirclesGrid(
                    filled,SHAPE,
                    flags=cv2.CALIB_CB_ASYMMETRIC_GRID|cv2.CALIB_CB_CLUSTERING,
                    blobDetector=blobs(255,15,400,circularity))
                if found:
                    return centers.reshape(-1,2).astype(np.float32), (
                        threshold,opening,closing,circularity)
    for threshold in (65,40,90,115,145):
        binary = (surface >= threshold).astype(np.uint8)*255
        for diameter in (7,11,13,15,19,5,9,23):
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(diameter,diameter))
            filled = cv2.morphologyEx(binary,cv2.MORPH_CLOSE,kernel)
            for area in (8,20,40):
                found, centers = cv2.findCirclesGrid(
                    filled,SHAPE,
                    flags=cv2.CALIB_CB_ASYMMETRIC_GRID|cv2.CALIB_CB_CLUSTERING,
                    blobDetector=blobs(255,area))
                if found:
                    return centers.reshape(-1,2).astype(np.float32), (threshold,diameter,area)
    return None, None


def rms(errors):
    return float(np.sqrt(np.mean(np.square(errors))))


def solve(folder, pitch_mm=STEP_MM):
    folder = folder.resolve()
    if not folder.is_relative_to(ROOT) or not folder.is_dir():
        raise ValueError('Capture folder must be inside this project calibration directory')
    pairs = []
    if not 5 <= pitch_mm <= 40:
        raise ValueError('Physical circle pitch must be 5..40 mm')
    objects = object_points(pitch_mm)
    for file in sorted(path for path in folder.glob('pair-*.npz')
                       if re.fullmatch(r'pair-\d{3}\.npz',path.name)):
        with np.load(file,allow_pickle=False) as capture:
            if (capture['rgb'].shape != (480,640,3)
                    or capture['dvs'].shape != (360,480)
                    or not bool(capture['dvs_vertical_flip'])):
                raise ValueError(f'Unexpected pair geometry or orientation in {file.name}')
            sidecar=file.with_suffix('.guided.npz')
            if sidecar.exists():
                with np.load(sidecar,allow_pickle=False) as guided:
                    digest=hashlib.sha256(file.read_bytes()).hexdigest()
                    if str(guided['source_sha256']) != digest:
                        raise ValueError(f'Guided source hash mismatch: {file.name}')
                    indices=guided['indices'].astype(np.int32)
                    rgb=guided['rgb'].astype(np.float32)
                    dvs=guided['dvs'].astype(np.float32)
                    mode=('guided',str(guided['source']),float(guided['fit_rms']))
                if (len(indices)<22 or len(np.unique(indices))!=len(indices)
                        or np.any(indices<0) or np.any(indices>=44)
                        or rgb.shape != (len(indices),2) or dvs.shape != rgb.shape
                        or not np.isfinite(rgb).all() or not np.isfinite(dvs).all()):
                    raise ValueError(f'Invalid guided corners: {file.name}')
            else:
                indices=np.arange(44,dtype=np.int32)
                rgb = detect_rgb(capture['rgb'])
                candidates = []
                color = capture['dvs_color'] if 'dvs_color' in capture.files else None
                if color is not None and color.shape == (720,960,3):
                    color_surface = cv2.resize(color,(480,360),
                                               interpolation=cv2.INTER_AREA).max(axis=2)
                    color_points,color_mode = detect_events(color_surface)
                    if color_points is not None:
                        candidates.append(('polarity-color',color_points,color_mode))
                time_points,time_mode = detect_events(capture['dvs'])
                if time_points is not None:
                    candidates.append(('time-surface',time_points,time_mode))
                dvs, mode = None, None
                if rgb is not None:
                    scores=[]
                    for source,points,detector_mode in candidates:
                        direction = (rgb[-1]-rgb[0]) @ (points[-1]-points[0])
                        if direction <= 0:
                            continue
                        matrix,_ = cv2.findHomography(rgb,points,0)
                        if matrix is None:
                            continue
                        projected=cv2.perspectiveTransform(rgb[:,None,:],matrix).reshape(-1,2)
                        error=rms(np.linalg.norm(projected-points,axis=1))
                        if error <= 3.0:
                            scores.append((error,source,points,detector_mode))
                    if scores:
                        error,source,dvs,detector_mode=min(scores,key=lambda item:item[0])
                        mode=(source,detector_mode,round(error,3))
            profile = str(capture['rgb_profile'])
            stamp = float(capture['captured_monotonic'])
        pairs.append(dict(file=file.name, rgb=rgb, dvs=dvs, indices=indices,
                          point_count=len(indices) if rgb is not None and dvs is not None else 0,
                          mode=mode,
                          profile=profile, timestamp=stamp))
        print(file.name,'RGB',rgb is not None,'DVS',dvs is not None,'event mode',mode,flush=True)
    valid = [pair for pair in pairs if pair['rgb'] is not None and pair['dvs'] is not None]
    if len(valid)<8:
        raise RuntimeError(f'Only {len(valid)} matched pairs. Need at least 8 diverse poses.')
    if len({pair['profile'] for pair in valid})!=1:
        raise RuntimeError('Multiple OV sensor profiles cannot share a calibration')
    # Validation poses are chosen before fitting and cannot affect the solution.
    train = [pair for i,pair in enumerate(valid) if i%4!=3]
    held = [pair for i,pair in enumerate(valid) if i%4==3]
    if len(train)<6 or len(held)<2:
        raise RuntimeError('Insufficient train/held-out poses')
    obj = [objects[pair['indices']].copy() for pair in train]
    rgb = [pair['rgb'] for pair in train]
    dvs = [pair['dvs'] for pair in train]
    flags = 0
    _, Kr, Dr, _, _ = cv2.calibrateCamera(obj,rgb,(640,480),None,None,flags=flags)
    _, Ke, De, _, _ = cv2.calibrateCamera(obj,dvs,(480,360),None,None,flags=flags)
    err,Kr,Dr,Ke,De,R,T,E,F = cv2.stereoCalibrate(
        obj,rgb,dvs,Kr,Dr,Ke,De,(640,480),criteria=(
            cv2.TERM_CRITERIA_EPS+cv2.TERM_CRITERIA_MAX_ITER,100,1e-7),
        flags=cv2.CALIB_FIX_INTRINSIC)
    held_results=[]
    for pair in held:
        part=objects[pair['indices']]
        ok,rvec,tvec = cv2.solvePnP(part,pair['rgb'],Kr,Dr,flags=cv2.SOLVEPNP_ITERATIVE)
        if not ok:
            continue
        rgb_rot,_=cv2.Rodrigues(rvec)
        depth=(part@rgb_rot.T+tvec.ravel())[:,2]
        event_rot = R@rgb_rot
        event_trans = R@tvec+T
        revent,_=cv2.Rodrigues(event_rot)
        projected,_=cv2.projectPoints(part,revent,event_trans,Ke,De)
        errors=np.linalg.norm(projected.reshape(-1,2)-pair['dvs'],axis=1)
        held_results.append(dict(file=pair['file'],rms_px=rms(errors),
                                 p95_px=float(np.percentile(errors,95)),
                                 max_px=float(errors.max()),
                                 rgb_depth_mm=float(np.median(depth))))
    held_max_rms = max((row['rms_px'] for row in held_results), default=float('inf'))
    held_max_p95 = max((row['p95_px'] for row in held_results), default=float('inf'))
    depths = [row['rgb_depth_mm'] for row in held_results]
    depth_span = max(depths)-min(depths) if depths else 0.0
    validation_passed = (float(err) <= 3.0 and held_max_rms <= 5.0
                         and held_max_p95 <= 8.0 and depth_span >= 50.0)
    report=dict(version=1,method='circle-grid intrinsic and stereo calibration',
                rgb_profile=valid[0]['profile'],rgb_size=[640,480],dvs_size=[480,360],
                dvs_vertical_flip=True,
                pattern=f'4x11 asymmetric circles, {pitch_mm:g} mm pitch',
                files=[{k:v for k,v in pair.items() if k not in ('rgb','dvs','indices')} for pair in pairs],
                stereo_fit_rms_px=float(err),held_out=held_results,
                held_out_depth_span_mm=depth_span,
                validation_passed=validation_passed,
                rgb_exposure_synchronized=False,
                rgb_K=Kr.tolist(),rgb_distortion=Dr.ravel().tolist(),
                event_K=Ke.tolist(),event_distortion=De.ravel().tolist(),
                rgb_to_event_R=R.tolist(),rgb_to_event_T_mm=T.ravel().tolist(),
                installed=False)
    target=folder/'stereo-candidate.json'
    target.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('Stereo training RMS',err,'held-out',held_results,
          'validation',validation_passed,'candidate',target)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--pitch-mm',type=float,default=STEP_MM)
    args=parser.parse_args()
    solve(args.folder,args.pitch_mm)
