"""Run the first convolution of the exported STAR model on Mali GLES."""

import argparse
import json
import runpy
from pathlib import Path
from time import perf_counter

import numpy as np


SHADER = """
layout(local_size_x=8, local_size_y=8, local_size_z=1) in;
layout(std430, binding=0) readonly buffer Input { float input_data[]; };
layout(std430, binding=1) readonly buffer Weight { vec4 weights[]; };
layout(std430, binding=2) writeonly buffer Output { vec4 output_data[]; };
void main() {
    int x = int(gl_GlobalInvocationID.x), y = int(gl_GlobalInvocationID.y);
    int block = int(gl_GlobalInvocationID.z);
    if (x >= OUT_W || y >= OUT_H) return;
    vec4 value = weights[KH * KW * CIN * BLOCKS + block];
    for (int j = 0; j < KH; ++j) {
        int iy = y * STRIDE_H + j - PAD_H;
        if (iy < 0 || iy >= IN_H) continue;
        for (int i = 0; i < KW; ++i) {
            int ix = x * STRIDE_W + i - PAD_W;
            if (ix < 0 || ix >= IN_W) continue;
            int pixel = (iy * IN_W + ix) * CIN;
            int weight = (j * KW + i) * CIN * BLOCKS + block;
            for (int c = 0; c < CIN; ++c)
                value += input_data[pixel + c] * weights[weight + c * BLOCKS];
        }
    }
    output_data[(y * OUT_W + x) * BLOCKS + block] = value;
}
"""


TILED_SHADER = """
layout(local_size_x=8, local_size_y=8, local_size_z=1) in;
layout(std430, binding=0) readonly buffer Input { float input_data[]; };
layout(std430, binding=1) readonly buffer Weight { vec4 weights[]; };
layout(std430, binding=2) writeonly buffer Output { vec4 output_data[]; };
shared float pixels[16][17];
shared vec4 filters[16][8];
const int K = KH * KW * CIN;

float load_pixel(int pixel, int k) {
    if (pixel >= OUT_W * OUT_H || k >= K) return 0.0;
    int x = (pixel % OUT_W) * STRIDE_W + (k / CIN) % KW - PAD_W;
    int y = (pixel / OUT_W) * STRIDE_H + (k / CIN) / KW - PAD_H;
    if (x < 0 || y < 0 || x >= IN_W || y >= IN_H) return 0.0;
    return input_data[(y * IN_W + x) * CIN + k % CIN];
}

void main() {
    int lx = int(gl_LocalInvocationID.x), ly = int(gl_LocalInvocationID.y);
    int p = int(gl_WorkGroupID.x) * 16 + ly;
    int block = int(gl_WorkGroupID.y) * 8 + lx;
    vec4 first = block < BLOCKS ? weights[K * BLOCKS + block] : vec4(0.0);
    vec4 second = first;
    for (int tile = 0; tile < K; tile += 16) {
        pixels[ly][lx] = load_pixel(p, tile + lx);
        pixels[ly][lx + 8] = load_pixel(p, tile + lx + 8);
        pixels[ly + 8][lx] = load_pixel(p + 8, tile + lx);
        pixels[ly + 8][lx + 8] = load_pixel(p + 8, tile + lx + 8);
        filters[ly][lx] = block < BLOCKS && tile + ly < K ?
            weights[(tile + ly) * BLOCKS + block] : vec4(0.0);
        filters[ly + 8][lx] = block < BLOCKS && tile + ly + 8 < K ?
            weights[(tile + ly + 8) * BLOCKS + block] : vec4(0.0);
        barrier();
        for (int k = 0; k < 16; ++k) {
            first += pixels[ly][k] * filters[k][lx];
            second += pixels[ly + 8][k] * filters[k][lx];
        }
        barrier();
    }
    if (block >= BLOCKS) return;
    if (p < OUT_W * OUT_H) output_data[p * BLOCKS + block] = first;
    if (p + 8 < OUT_W * OUT_H) output_data[(p + 8) * BLOCKS + block] = second;
}
"""


def measure(run, runs):
    samples = []
    for _ in range(runs):
        start = perf_counter()
        run()
        samples.append((perf_counter() - start) * 1000)
    return round(float(np.median(samples)), 3)


def benchmark_cpu(image, weights, bias, expected, strides, pads, runs):
    import onnxruntime as ort
    from onnx import TensorProto, helper, numpy_helper

    sample = np.ascontiguousarray(image.transpose(2, 0, 1)[None])
    reference = expected.transpose(2, 0, 1)[None]
    conv = helper.make_node("Conv", ["image", "weights", "bias"], ["output"],
                            strides=strides.tolist(), pads=pads.tolist())
    graph = helper.make_graph(
        [conv], "STAR first convolution",
        [helper.make_tensor_value_info("image", TensorProto.FLOAT, sample.shape)],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, reference.shape)],
        [numpy_helper.from_array(weights, "weights"), numpy_helper.from_array(bias, "bias")],
    )
    model = helper.make_model(graph, ir_version=9, opset_imports=[helper.make_opsetid("", 17)])
    options = ort.SessionOptions()
    options.intra_op_num_threads, options.inter_op_num_threads = 4, 1
    session = ort.InferenceSession(model.SerializeToString(), options, providers=["CPUExecutionProvider"])
    feed = {"image": sample}
    for _ in range(4):
        actual, = session.run(None, feed)
    np.testing.assert_allclose(actual, reference, atol=2e-4, rtol=1e-4)
    print(json.dumps({"provider": session.get_providers()[0], "threads": 4, "runs": runs,
                      "max_abs_error": float(np.abs(actual - reference).max()),
                      "median_ms": measure(lambda: session.run(None, feed), runs)}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--engine", choices=("gpu-direct", "gpu-tiled", "cpu"), default="gpu-direct")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("runs must be positive")

    with np.load(args.sample, allow_pickle=False) as sample:
        image = np.ascontiguousarray(sample["x"], dtype=np.float32)
        weights = sample["weights"]
        expected = sample["y"]
        bias = sample["bias"]
        strides, pads = sample["strides"], sample["pads"]
    if args.engine == "cpu":
        benchmark_cpu(image, weights, bias, expected, strides, pads, args.runs)
        return
    out_h, out_w, out_channels = expected.shape
    in_h, in_w, in_channels = image.shape
    _, _, kernel_h, kernel_w = weights.shape
    blocks = (out_channels + 3) // 4
    packed_weights = np.zeros((kernel_h * kernel_w * in_channels + 1, blocks * 4), np.float32)
    packed_weights[:-1, :out_channels] = weights.transpose(2, 3, 1, 0).reshape(-1, out_channels)
    packed_weights[-1, :out_channels] = bias
    constants = {
        "IN_H": in_h, "IN_W": in_w, "OUT_H": out_h, "OUT_W": out_w,
        "KH": kernel_h, "KW": kernel_w, "CIN": in_channels, "BLOCKS": blocks,
        "STRIDE_H": strides[0], "STRIDE_W": strides[1], "PAD_H": pads[0], "PAD_W": pads[1],
    }
    source = "#version 310 es\nprecision highp float;\nprecision highp int;\n"
    source += "".join(f"#define {key} {value}\n" for key, value in constants.items())
    if args.engine == "gpu-tiled":
        source += TILED_SHADER
        groups = ((out_h * out_w + 15) // 16, (blocks + 7) // 8, 1)
    else:
        source += SHADER
        groups = ((out_w + 7) // 8, (out_h + 7) // 8, blocks)
    compute = runpy.run_path(str(Path(__file__).with_name("bench-retinaface-gpu.py")))["MaliComputeConvolution"]
    gpu = compute(source, image.nbytes, packed_weights, (out_h, out_w, blocks * 4), groups)
    for _ in range(2):
        actual = gpu.run(image)[..., :out_channels]
    np.testing.assert_allclose(actual, expected, atol=2e-4, rtol=1e-4)
    error = float(np.abs(actual - expected).max())

    print(json.dumps({
        "renderer": gpu.renderer, "gles": gpu.version, "engine": args.engine,
        "input_hwc": list(image.shape), "output_hwc": list(expected.shape),
        "weights_oihw": list(weights.shape), "runs": args.runs,
        "max_abs_error": error,
        "gpu_with_upload_and_readback_median_ms": measure(lambda: gpu.run(image), args.runs),
        "gpu_resident_buffers_median_ms": measure(gpu.dispatch_resident, args.runs),
    }), flush=True)


if __name__ == "__main__":
    main()
