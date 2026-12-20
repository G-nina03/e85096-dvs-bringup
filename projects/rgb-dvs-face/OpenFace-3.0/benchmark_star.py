"""Benchmark the full STAR landmark network and verify a portable export."""

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import cv2
import numpy as np
import torch

from reproduce_image import import_models, load_star


class LandmarkOutput(torch.nn.Module):
    """Retain the final 98 points used by OpenFace, with all stacks active."""

    def __init__(self, network):
        super().__init__()
        self.network = network

    def forward(self, crop):
        return self.network(crop)[-1][0].reshape(1, 98, 2)


def measure(run, count):
    for _ in range(4):
        run()
    samples = []
    for _ in range(count):
        start = perf_counter()
        run()
        samples.append(1000 * (perf_counter() - start))
    return {"median_ms": round(median(samples), 3), "p95_ms": round(float(np.percentile(samples, 95)), 3),
            "runs": count}


def check_points(actual, reference, alignment):
    difference = float(np.max(np.abs(actual - reference)))
    with torch.no_grad():
        predicted = alignment.denorm_points(torch.from_numpy(actual.copy())).numpy()
        expected = alignment.denorm_points(torch.from_numpy(reference.copy())).numpy()
    error = np.linalg.norm(predicted - expected, axis=-1)
    if not np.isfinite(error).all() or float(error.max()) > 0.15:
        raise RuntimeError(f"STAR landmark output differs by {float(error.max()):.4f} px")
    return {"max_output_error": difference, "max_input_crop_pixel_error": float(error.max())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=18)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--export", action="store_true")
    args = parser.parse_args()

    model_dir = Path(__file__).resolve().parent
    out = model_dir / "results" / "star-benchmark"
    out.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    cv2.setNumThreads(1)
    _, detector_type, _ = import_models()
    aligner = load_star(model_dir / "weights", out, detector_type).alignment
    model = LandmarkOutput(aligner.alignment).eval()
    image = cv2.imread(str(model_dir / "images" / "89.jpg"))
    # Bounding box measured by RetinaFace for this repository sample.
    x1, y1, x2, y2 = 14, 10, 205, 228
    crop, _ = aligner.preprocess(image, min(x2 - x1, y2 - y1) / 200 * 1.05,
                                 (x1 + x2) / 2, (y1 + y2) / 2)
    report = {"threads": args.threads, "torch_version": torch.__version__, "input_nchw": list(crop.shape),
              "test_input": "OpenFace repository sample 89.jpg, fixed RetinaFace crop"}

    with torch.inference_mode():
        reference = model(crop).detach().numpy()
        if reference.shape != (1, 98, 2):
            raise RuntimeError(f"Unexpected STAR output {reference.shape}")
        report["torch_fp32"] = measure(lambda: model(crop), args.runs)
        model.to(memory_format=torch.channels_last)
        formatted = crop.contiguous(memory_format=torch.channels_last)
        output = model(formatted).detach().numpy()
        report["torch_channels_last"] = check_points(output, reference, aligner)
        report["torch_channels_last"].update(measure(lambda: model(formatted), args.runs))

        if args.export:
            import onnx
            import onnxruntime as ort

            destination = out / "star-wflw-98-fp32.onnx"
            model.to(memory_format=torch.contiguous_format)
            torch.onnx.export(model, (crop,), str(destination), input_names=["face_crop"],
                              output_names=["landmarks"], opset_version=17, dynamo=False)
            graph = onnx.load(destination)
            onnx.checker.check_model(graph)
            report["onnx"] = {"operators": dict(sorted(Counter(n.op_type for n in graph.graph.node).items())),
                              "bytes": destination.stat().st_size}
            options = ort.SessionOptions()
            options.intra_op_num_threads = args.threads
            options.inter_op_num_threads = 1
            session = ort.InferenceSession(str(destination), sess_options=options,
                                           providers=["CPUExecutionProvider"])
            feed = {"face_crop": crop.numpy()}

            def evaluate_onnx():
                return session.run(["landmarks"], feed)[0]

            report["onnx_cpu"] = check_points(evaluate_onnx(), reference, aligner)
            report["onnx_cpu"].update(measure(evaluate_onnx, args.runs))
            np.savez(out / "star-reference.npz", face_crop=crop.numpy(), landmarks=reference)

    print("STAR_BENCH " + json.dumps(report), flush=True)
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
