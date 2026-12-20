"""Run the upstream OpenFace models on one image without opening a camera."""

import argparse
import json
from contextlib import chdir
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

import cv2
import numpy as np
import torch
from scipy import integrate


def import_models():
    # STAR imports its evaluation metric even when running inference.
    # SciPy 1.14 removed the old function name.
    if not hasattr(integrate, "simps"):
        def simps(values, x=None, dx=1.0, axis=-1):
            return integrate.simpson(values, x=x, dx=dx, axis=axis)

        integrate.simps = simps

    from openface.face_detection import FaceDetector
    from openface.landmark_detection import LandmarkDetector
    from openface.multitask_model import MultitaskPredictor

    return FaceDetector, LandmarkDetector, MultitaskPredictor


def load_star(weights, output_dir, detector_type):
    from openface.STAR.lib import utility as star_utility

    get_config = star_utility.get_config

    def configure_star(star_args):
        # STAR writes logs even during inference. The package defaults to /work.
        star_args.ckpt_dir = str(output_dir / "star")
        return get_config(star_args)

    with patch.object(star_utility, "get_config", configure_star):
        return detector_type(str(weights / "Landmark_98.pkl"), device="cpu")


def load_onnx_star(model_path, detector_type, threads):
    import onnxruntime as ort
    from openface.STAR.demo import Alignment, GetCropMatrix, TransformPerspective

    class OnnxAlignment(Alignment):
        def __init__(self):
            self.input_size = 256
            self.device = torch.device("cpu")
            self.getCropMatrix = GetCropMatrix(image_size=self.input_size, target_face_scale=1.0,
                                               align_corners=True)
            self.transformPerspective = TransformPerspective(image_size=self.input_size)
            options = ort.SessionOptions()
            options.intra_op_num_threads = threads
            options.inter_op_num_threads = 1
            self.session = ort.InferenceSession(str(model_path), sess_options=options,
                                                providers=["CPUExecutionProvider"])
            self.input_name = self.session.get_inputs()[0].name

        def analyze(self, image, scale, center_w, center_h):
            tensor, matrix = self.preprocess(image, scale, center_w, center_h)
            points, = self.session.run(None, {self.input_name: np.ascontiguousarray(tensor.numpy())})
            if points.shape != (1, 98, 2):
                raise RuntimeError(f"Unexpected STAR landmark shape {points.shape}")
            landmarks = self.denorm_points(torch.from_numpy(points)).numpy()[0]
            return self.postprocess(landmarks, np.linalg.inv(matrix))

    class OnnxLandmarkDetector(detector_type):
        def __init__(self):
            self.alignment = OnnxAlignment()

    return OnnxLandmarkDetector()


def load_models(output, *, memory_input=False, threads=1, star_backend="torch"):
    openface_dir = Path(__file__).resolve().parent
    weights = openface_dir / "weights"
    output_dir = output.resolve()
    if not output_dir.is_relative_to(openface_dir.parent):
        raise ValueError("the output directory must be inside the project")
    torch.set_num_threads(threads)
    torch.set_num_interop_threads(1)
    cv2.setNumThreads(1)
    FaceDetector, LandmarkDetector, MultitaskPredictor = import_models()

    class FrameDetector(FaceDetector):
        def preprocess_image(self, frame, resize=1.0):
            if resize != 1.0:
                raise ValueError("FrameDetector expects original dimensions")
            image = frame.astype(np.float32)
            image -= (104, 117, 123)
            tensor = torch.from_numpy(image.transpose(2, 0, 1)).unsqueeze(0)
            return tensor.to(self.device), frame

    # The upstream RetinaFace constructor loads a backbone from ./weights.
    with chdir(weights.parent):
        detector_type = FrameDetector if memory_input else FaceDetector
        detector = detector_type(str(weights / "mobilenet0.25_Final.pth"), device="cpu")
        if star_backend == "onnx":
            model = openface_dir / "results" / "star-benchmark" / "star-wflw-98-fp32.onnx"
            aligner = load_onnx_star(model, LandmarkDetector, threads)
        else:
            aligner = load_star(weights, output_dir, LandmarkDetector)
        predictor = MultitaskPredictor(
            str(weights / "stage2_epoch_7_loss_1.1606_acc_0.5589.pth"), device="cpu"
        )
    return detector, aligner, predictor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output_dir = args.output.resolve()
    detector, aligner, predictor = load_models(output_dir)
    frame = cv2.imread(str(args.image))
    if frame is None:
        parser.error(f"cannot read {args.image}")

    timings_ms = []
    with torch.inference_mode():
        for run in range(6):
            started = perf_counter()
            face, detections = detector.get_face(str(args.image))
            if face is None or detections is None or not len(detections):
                raise RuntimeError("No face was detected in the sample")
            best = detections[np.argmax(detections[:, 4])]
            (landmarks,) = aligner.detect_landmarks(frame, best[None, :])
            _, gaze, action_units = predictor.predict(face)
            if run:
                timings_ms.append((perf_counter() - started) * 1000)

    landmarks = np.asarray(landmarks).reshape(-1, 2)
    gaze = gaze.detach().cpu().numpy().reshape(-1)
    action_units = action_units.detach().cpu().numpy().reshape(-1)
    if landmarks.shape != (98, 2) or gaze.size != 2 or action_units.size != 8:
        raise RuntimeError("Unexpected output dimensions for the supplied checkpoints")
    if not all(np.isfinite(array).all() for array in (landmarks, gaze, action_units)):
        raise RuntimeError("Model returned non-finite values")

    x1, y1, x2, y2 = np.rint(best[:4]).astype(int)
    cv2.rectangle(frame, (x1, y1), (x2, y2), (40, 220, 255), 2)
    for x, y in np.rint(landmarks).astype(int):
        cv2.circle(frame, (x, y), 2, (90, 250, 100), -1, cv2.LINE_AA)

    output_dir.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output_dir / "landmarks.png"), frame):
        raise OSError("Could not save the landmark overlay")
    report = {
        "image": args.image.name,
        "device": "cpu",
        "cpu_threads": 1,
        "face_box_xyxy": best[:4].tolist(),
        "face_detection_score": float(best[4]),
        "landmarks_xy": landmarks.tolist(),
        "gaze_yaw_pitch_rad": gaze.tolist(),
        "action_units": dict(zip((1, 2, 4, 6, 9, 12, 25, 26), action_units.tolist())),
        "median_ms_with_image_decode": round(median(timings_ms), 2),
        "timed_runs": len(timings_ms),
    }
    with (output_dir / "predictions.json").open("w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
    print(
        f"{len(landmarks)} landmarks, {gaze.size} gaze values, {action_units.size} AUs"
        f" | median {report['median_ms_with_image_decode']:.2f} ms on one CPU thread"
    )


if __name__ == "__main__":
    main()
