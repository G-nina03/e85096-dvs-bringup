"""Benchmark all 98 STAR landmarks against the Windows PyTorch reference."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import onnxruntime as ort


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    if args.runs < 1 or args.threads < 1:
        parser.error("runs and threads must be positive")

    with np.load(args.directory / "star-reference.npz", allow_pickle=False) as sample:
        face_crop = sample["face_crop"]
        landmarks = sample["landmarks"]
    options = ort.SessionOptions()
    options.intra_op_num_threads = args.threads
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(args.directory / "star-wflw-98-fp32.onnx"),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    inputs = {session.get_inputs()[0].name: face_crop}
    for _ in range(2):
        result, = session.run(None, inputs)
    np.testing.assert_allclose(result, landmarks, atol=1e-5, rtol=1e-5)
    error = np.abs(result - landmarks)
    crop_error = error * (np.array([face_crop.shape[3], face_crop.shape[2]]) / 2)

    ms = []
    for _ in range(args.runs):
        start = perf_counter()
        session.run(None, inputs)
        ms.append((perf_counter() - start) * 1000)
    print(json.dumps({
        "onnxruntime": ort.__version__,
        "provider": session.get_providers()[0],
        "threads": args.threads,
        "runs": args.runs,
        "landmarks": result.shape[-2],
        "median_ms": round(float(np.median(ms)), 3),
        "p95_ms": round(float(np.percentile(ms, 95)), 3),
        "max_input_crop_pixel_error": float(crop_error.max()),
    }), flush=True)


if __name__ == "__main__":
    main()
