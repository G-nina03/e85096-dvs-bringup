"""Test the first RetinaFace convolution on the E850's actual GLES GPU."""

import argparse
import ctypes as ct
import json
from statistics import median
from time import perf_counter

import numpy as np


def bind(library, name, result, *args):
    fn = getattr(library, name)
    fn.restype = result
    fn.argtypes = args
    return fn


def initialize_egl():
    egl = ct.CDLL("libEGL.so.1")
    ptr, integer = ct.c_void_p, ct.c_int
    int_pointer = ct.POINTER(integer)
    get_display = bind(egl, "eglGetDisplay", ptr, ptr)
    initialize = bind(egl, "eglInitialize", ct.c_uint, ptr, int_pointer, int_pointer)
    error = bind(egl, "eglGetError", integer)
    bind_api = bind(egl, "eglBindAPI", ct.c_uint, ct.c_uint)
    choose = bind(egl, "eglChooseConfig", ct.c_uint, ptr, int_pointer,
                  ct.POINTER(ptr), integer, int_pointer)
    surface = bind(egl, "eglCreatePbufferSurface", ptr, ptr, ptr, int_pointer)
    context = bind(egl, "eglCreateContext", ptr, ptr, ptr, ptr, int_pointer)
    make_current = bind(egl, "eglMakeCurrent", ct.c_uint, ptr, ptr, ptr, ptr)
    display = get_display(None)
    major, minor, count = integer(), integer(), integer()
    config = ptr()
    config_args = (integer * 5)(0x3033, 1, 0x3040, 0x40, 0x3038)
    surface_args = (integer * 5)(0x3057, 8, 0x3056, 8, 0x3038)
    context_args = (integer * 3)(0x3098, 3, 0x3038)
    if not display or not initialize(display, ct.byref(major), ct.byref(minor)):
        raise RuntimeError(f"eglInitialize failed: 0x{error():04x}")
    if not bind_api(0x30A0) or not choose(display, config_args, ct.byref(config), 1, ct.byref(count)) or not count.value:
        raise RuntimeError(f"No GLES 3 pbuffer configuration: 0x{error():04x}")
    target = surface(display, config, surface_args)
    device = context(display, config, None, context_args)
    if not device or not target or not make_current(display, target, target, device):
        raise RuntimeError(f"eglMakeCurrent failed: 0x{error():04x}")


SOURCE = """#version 310 es
layout(local_size_x=8, local_size_y=8, local_size_z=1) in;
layout(std430, binding=0) readonly buffer Input { float input_data[]; };
layout(std430, binding=1) readonly buffer Weights { float weights[]; };
layout(std430, binding=2) writeonly buffer Output { float output_data[]; };
void main() {
    int x = int(gl_GlobalInvocationID.x), y = int(gl_GlobalInvocationID.y);
    int n = int(gl_GlobalInvocationID.z);
    if (x >= OUT_WIDTH || y >= OUT_HEIGHT || n >= 8) return;
    float v = 0.0;
    for (int j = 0; j < 3; ++j) {
        int iy = y * 2 + j - 1;
        if (iy < 0 || iy >= HEIGHT) continue;
        for (int i = 0; i < 3; ++i) {
            int ix = x * 2 + i - 1;
            if (ix < 0 || ix >= WIDTH) continue;
            int p = (iy * WIDTH + ix) * 3;
            int k = (n * 9 + j * 3 + i) * 3;
            for (int c = 0; c < 3; ++c) v += input_data[p + c] * weights[k + c];
        }
    }
    output_data[(y * OUT_WIDTH + x) * 8 + n] = v;
}
"""


VECTOR_SOURCE = """#version 310 es
layout(local_size_x=8, local_size_y=8, local_size_z=1) in;
layout(std430, binding=0) readonly buffer Input { float input_data[]; };
layout(std430, binding=1) readonly buffer Weights { vec4 weights[]; };
layout(std430, binding=2) writeonly buffer Output { vec4 output_data[]; };
void main() {
    int x = int(gl_GlobalInvocationID.x), y = int(gl_GlobalInvocationID.y);
    int block = int(gl_GlobalInvocationID.z);
    if (x >= OUT_WIDTH || y >= OUT_HEIGHT || block >= 2) return;
    vec4 v = vec4(0.0);
    for (int j = 0; j < 3; ++j) {
        int iy = y * 2 + j - 1;
        if (iy < 0 || iy >= HEIGHT) continue;
        for (int i = 0; i < 3; ++i) {
            int ix = x * 2 + i - 1;
            if (ix < 0 || ix >= WIDTH) continue;
            int p = (iy * WIDTH + ix) * 3;
            int k = (j * 3 + i) * 6 + block;
            v += input_data[p] * weights[k];
            v += input_data[p + 1] * weights[k + 2];
            v += input_data[p + 2] * weights[k + 4];
        }
    }
    output_data[(y * OUT_WIDTH + x) * 2 + block] = v;
}
"""


class MaliComputeConvolution:
    def __init__(self, source, input_bytes, weights, output_shape, groups):
        initialize_egl()
        gl = ct.CDLL("libGLESv2.so.2")
        uint, integer, ptr = ct.c_uint, ct.c_int, ct.c_void_p
        get_string = bind(gl, "glGetString", ct.c_char_p, uint)
        self.renderer = get_string(0x1F01).decode()
        self.version = get_string(0x1F02).decode()
        print(f"GPU renderer: {self.renderer}; {self.version}", flush=True)
        if "mali" not in self.renderer.lower():
            raise RuntimeError("This context is not running on the Mali GPU")
        self.groups = groups
        create_shader = bind(gl, "glCreateShader", uint, uint)
        shader_source = bind(gl, "glShaderSource", None, uint, integer,
                             ct.POINTER(ct.c_char_p), ct.POINTER(integer))
        compile_shader = bind(gl, "glCompileShader", None, uint)
        create_program = bind(gl, "glCreateProgram", uint)
        attach = bind(gl, "glAttachShader", None, uint, uint)
        link = bind(gl, "glLinkProgram", None, uint)
        use = bind(gl, "glUseProgram", None, uint)
        get_error = bind(gl, "glGetError", uint)
        self.get_error = get_error

        def check(obj, kind, flag):
            get_iv = bind(gl, f"glGet{kind}iv", None, uint, uint, ct.POINTER(integer))
            info = bind(gl, f"glGet{kind}InfoLog", None, uint, integer, ptr, ptr)
            ok = integer()
            get_iv(obj, flag, ct.byref(ok))
            if not ok.value:
                message = ct.create_string_buffer(4096)
                info(obj, len(message), None, message)
                raise RuntimeError(message.value.decode(errors="replace"))

        shader = create_shader(0x91B9)
        encoded = ct.c_char_p(source.encode())
        shader_source(shader, 1, ct.byref(encoded), None)
        compile_shader(shader)
        check(shader, "Shader", 0x8B81)
        program = create_program()
        attach(program, shader)
        link(program)
        check(program, "Program", 0x8B82)
        use(program)
        self.output = np.empty(output_shape, dtype=np.float32)
        self.ssbo = 0x90D2
        handles = (uint * 3)()
        bind(gl, "glGenBuffers", None, integer, ct.POINTER(uint))(3, handles)
        self.handles = handles
        self.bind_buffer = bind(gl, "glBindBuffer", None, uint, uint)
        allocate = bind(gl, "glBufferData", None, uint, ct.c_ssize_t, ptr, uint)
        base = bind(gl, "glBindBufferBase", None, uint, uint, uint)
        self.upload = bind(gl, "glBufferSubData", None, uint, ct.c_ssize_t, ct.c_ssize_t, ptr)
        for index, (size, data) in enumerate(((input_bytes, None),
                                               (weights.nbytes, weights.ctypes.data),
                                               (self.output.nbytes, None))):
            self.bind_buffer(self.ssbo, handles[index])
            allocate(self.ssbo, size, data, 0x88E8)
            base(self.ssbo, index, handles[index])
        self.dispatch = bind(gl, "glDispatchCompute", None, uint, uint, uint)
        self.barrier = bind(gl, "glMemoryBarrier", None, uint)
        self.finish = bind(gl, "glFinish", None)
        self.map = bind(gl, "glMapBufferRange", ptr, uint, ct.c_ssize_t, ct.c_ssize_t, uint)
        self.unmap = bind(gl, "glUnmapBuffer", ct.c_ubyte, uint)

    def run(self, image):
        self.bind_buffer(self.ssbo, self.handles[0])
        self.upload(self.ssbo, 0, image.nbytes, image.ctypes.data)
        self.dispatch_resident()
        self.bind_buffer(self.ssbo, self.handles[2])
        source = self.map(self.ssbo, 0, self.output.nbytes, 1)
        if not source:
            raise RuntimeError(f"Output readback failed: GLES error 0x{self.get_error():04x}")
        ct.memmove(self.output.ctypes.data, source, self.output.nbytes)
        if not self.unmap(self.ssbo):
            raise RuntimeError("GLES output buffer became invalid")
        return self.output

    def dispatch_resident(self):
        self.dispatch(*self.groups)
        self.barrier(0x2200)
        self.finish()


class MaliConvolution(MaliComputeConvolution):
    def __init__(self, height, width, weights, layout):
        source = VECTOR_SOURCE if layout == "vec4" else SOURCE
        if layout == "vec4":
            weights = np.ascontiguousarray(weights.transpose(1, 2, 3, 0))
        for name, value in (("OUT_WIDTH", width // 2), ("OUT_HEIGHT", height // 2),
                            ("WIDTH", width), ("HEIGHT", height)):
            source = source.replace(name, str(value))
        groups = ((width // 2 + 7) // 8, (height // 2 + 7) // 8, 2 if layout == "vec4" else 8)
        super().__init__(source, height * width * 12, weights, (height // 2, width // 2, 8), groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights")
    parser.add_argument("--layout", choices=("scalar", "vec4"), default="vec4")
    args = parser.parse_args()
    raw = np.load(args.weights, allow_pickle=False)
    if raw.shape != (8, 3, 3, 3):
        parser.error("Expected eight RetinaFace 3×3 filters with three input channels")
    weights = np.ascontiguousarray(raw.transpose(0, 2, 3, 1), dtype=np.float32)
    image = np.random.default_rng(850).uniform(-60, 60, (240, 320, 3)).astype(np.float32)
    height, width = image.shape[:2]

    def reference():
        padded = np.pad(image, ((1, 1), (1, 1), (0, 0)))
        patches = np.lib.stride_tricks.sliding_window_view(padded, (3, 3), axis=(0, 1))[::2, ::2]
        cols = np.ascontiguousarray(patches.transpose(0, 1, 3, 4, 2)).reshape(-1, 27)
        return (cols @ weights.reshape(8, 27).T).reshape(height // 2, width // 2, 8)

    gpu = MaliConvolution(height, width, weights, args.layout)
    reference_output = reference()
    np.testing.assert_allclose(gpu.run(image), reference_output, rtol=1e-4, atol=2e-4)
    deltas = np.abs(gpu.output - reference_output)
    for _ in range(8):
        gpu.run(image)
    cpu_times, gpu_times, resident_times = [], [], []
    for _ in range(30):
        start = perf_counter()
        reference()
        cpu_times.append((perf_counter() - start) * 1000)
        start = perf_counter()
        gpu.run(image)
        gpu_times.append((perf_counter() - start) * 1000)
        start = perf_counter()
        gpu.dispatch_resident()
        resident_times.append((perf_counter() - start) * 1000)
    print(json.dumps({
        "renderer": gpu.renderer, "gles": gpu.version, "input": list(image.shape),
        "tested_layer": "RetinaFace MobileNet stage1.0.0, 3x3 stride 2",
        "shader_layout": args.layout,
        "output": list(gpu.output.shape), "runs": len(gpu_times),
        "max_abs_error": float(deltas.max()),
        "cpu_median_ms": round(median(cpu_times), 3),
        "gpu_with_upload_and_readback_median_ms": round(median(gpu_times), 3),
        "gpu_resident_buffers_median_ms": round(median(resident_times), 3),
    }), flush=True)


if __name__ == "__main__":
    main()
