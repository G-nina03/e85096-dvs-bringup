#!/bin/sh
set -eu
cd /mnt/c/Users/DESKTOP/Desktop/ondevice
export TMPDIR="$PWD/gpu-runtime/tmp"
mkdir -p "$TMPDIR"
python3 -B - <<'PY'
from pathlib import Path
root = Path('gpu-runtime/MNN-3.0.4')
def update(path, text):
    if path.read_text() != text:
        path.write_text(text)
gpu_scale = root/'source/backend/opengl/GLScaleE850.cpp'
if not gpu_scale.exists() or gpu_scale.read_text() != Path('board-ssh/GLScaleE850.cpp').read_text():
    gpu_scale.write_text(Path('board-ssh/GLScaleE850.cpp').read_text())
head = root/'source/backend/opengl/GLHead.hpp'
text = head.read_text().replace('#ifdef __ANDROID__', '#if defined(__ANDROID__) || defined(__linux__)')
update(head, text)
program = root/'source/backend/opengl/GLProgram.cpp'
update(program, program.read_text().replace(
    'headOs << "#define PRECISION mediump\\n";',
    'headOs << "#define PRECISION " << (imageFormat == "rgba32f" ? "highp" : "mediump") << "\\n";'))
update(program, program.read_text().replace(
    '    headOs << "precision PRECISION float;\\n";',
    '    headOs << "precision PRECISION float;\\n";\n    headOs << "layout(std430) buffer;\\n";' if 'layout(std430) buffer' not in program.read_text()
    else '    headOs << "precision PRECISION float;\\n";'))
text = program.read_text()
if 'E850 high precision shader' not in text:
    text = text.replace('    const char* _ver[1];', '''    // E850 high precision shader: sampler precision also controls texelFetch.
    std::string shaderSource = computeShader;
    if (shaderSource.find("#define PRECISION highp") != std::string::npos) {
        size_t at = 0;
        while ((at = shaderSource.find("mediump", at)) != std::string::npos) {
            shaderSource.replace(at, 7, "highp");
            at += 5;
        }
    }
    const char* _ver[1];''').replace('_ver[0] = computeShader.c_str();', '_ver[0] = shaderSource.c_str();')
update(program, text)
backend = root/'source/backend/opengl/GLBackend.cpp'
update(backend, backend.read_text().replace(
    'mIsSupportHalf = getOpenGLExtensions("GL_EXT_color_buffer_half_float");',
    'mIsSupportHalf = getOpenGLExtensions("GL_EXT_color_buffer_half_float") || getOpenGLExtensions("GL_EXT_color_buffer_float");'))
update(backend, backend.read_text().replace(
    '    if(mContext != nullptr){\n        mContext.reset(nullptr);\n    }',
    '    // Keep the shared context through the capability probe and session lifetime.'))
update(backend, backend.read_text().replace('return Compiler_Origin;', 'return Compiler_Loop;'))
text = backend.read_text()
if 'E850 reject unsupported tensor ranks' not in text:
    anchor = '    auto map  = gCreator();'
    guard = '''    // E850 reject unsupported tensor ranks: this GLES backend assumes NCHW rank 4.
    // Its legacy rank-3 copy helper instead treats [N,C,H] as [H,W,C].
    for (const auto* tensor : inputs) {
        if (tensor->dimensions() != 4 || tensor->batch() != 1) return nullptr;
    }
    for (const auto* tensor : outputs) {
        if (tensor->dimensions() != 4 || tensor->batch() != 1) return nullptr;
    }
'''
    text = text.replace(anchor, guard + anchor)
update(backend, text)
update(backend, backend.read_text().replace(
    '    glDispatchCompute(dim1, dim2, dim3);\n}',
    '    glDispatchCompute(dim1, dim2, dim3);\n    glMemoryBarrier(GL_ALL_BARRIER_BITS);\n}'))
convolution = root/'source/backend/opengl/GLConvolution.cpp'
update(convolution, convolution.read_text().replace(
    '::memset(dest, 0, alignedWeightSize * sizeof(float));',
    '::memset(dest, 0, totalWeightSize * sizeof(float));'))
text = convolution.read_text()
if 'E850_MNN_IM2COL' not in text:
    text = text.replace('#include <sstream>', '#include <sstream>\n#include <cstdlib>')
    text = text.replace('        //TODO: bugfix', '''        if (::getenv("E850_MNN_IM2COL") && common->strideX() == 1 && common->strideY() == 1) {
            return new GLConvolutionIm2col(inputs, op, backend);
        }
        //TODO: bugfix''')
update(convolution, text)
shaders = root/'source/backend/opengl/AllShader.cpp'
text = shaders.read_text()
old = 'vec4 color = texelFetch(uInput, ivec3(sx, sy, index.z), 0);'
new = 'vec4 color = (sx >= 0 && sy >= 0 && sx < inputSize.x && sy < inputSize.y) ? texelFetch(uInput, ivec3(sx, sy, index.z), 0) : vec4(0.0);'
update(shaders, text.replace(old, new))
im2col = root/'source/backend/opengl/glsl/im2col.glsl'
update(im2col, im2col.read_text().replace(old, new))
text = backend.read_text()
text = text.replace('        ::memcpy(gpuoutput, inputData, channel*height*width * sizeof(float));',
    '        ::memset(gpuoutput, 0, size);\n        ::memcpy(gpuoutput, inputData, channel*height*width * sizeof(float));' if '::memset(gpuoutput, 0, size);' not in text
    else '        ::memcpy(gpuoutput, inputData, channel*height*width * sizeof(float));')
update(backend, text)
pipeline = root/'source/core/Pipeline.cpp'
text = pipeline.read_text()
if 'struct E850CommandTimer' not in text:
    text = text.replace('#include <cstdlib>', '#include <cstdlib>\n#include <chrono>\n#include <dlfcn.h>')
    text = text.replace('namespace MNN {', '''namespace MNN {
struct E850CommandTimer {
    bool active;
    int type;
    const char* op;
    void (*finish)();
    std::chrono::steady_clock::time_point start;
    E850CommandTimer(int backendType, const char* opType) : active(::getenv("E850_MNN_DETAIL") != nullptr), type(backendType), op(opType), finish(nullptr) {
        if (active) {
            finish = reinterpret_cast<void(*)()>(::dlsym(RTLD_DEFAULT, "glFinish"));
            if (finish) finish();
            start = std::chrono::steady_clock::now();
        }
    }
    ~E850CommandTimer() {
        if (active) {
            if (finish) finish();
            double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
            MNN_PRINT("E850_CMD backend=%d op=%s ms=%.6f\\n", type, op, ms);
        }
    }
};''', 1)
timer_line = '            E850CommandTimer timer((int)cmd.execution->backend()->type(), EnumNameOpType(cmd.op->type()));\n'
text = text.replace(timer_line, '')
text = text.replace('            if (::getenv("E850_MNN_TRACE")) {', timer_line + '            if (::getenv("E850_MNN_TRACE")) {', 1)
if 'E850_EXEC backend=' not in text:
    text = text.replace('#include <string.h>', '#include <string.h>\n#include <cstdlib>')
    anchor = '            auto& cmd = *cmdP;'
    trace = '\n            if (::getenv("E850_MNN_TRACE")) {\n                MNN_PRINT("E850_EXEC backend=%d op=%s\\n", (int)cmd.execution->backend()->type(), EnumNameOpType(cmd.op->type()));\n            }'
    text = text.replace(anchor, anchor + trace, 1)
update(pipeline, text)
for path in (root/'CMakeLists.txt', root/'source/backend/opengl/CMakeLists.txt'):
    update(path, path.read_text().replace('GLESv3', 'GLESv2'))
PY
toolchain="$PWD/gpu-runtime/toolchain"
for pair in 'libEGL.so libEGL.so.1' 'libGLESv2.so libGLESv2.so.2'; do
    set -- $pair
    test -e "$toolchain/usr/lib/aarch64-linux-gnu/$1" || ln -s "$2" "$toolchain/usr/lib/aarch64-linux-gnu/$1"
done
export PATH="$toolchain/usr/bin:$PATH"
export LD_LIBRARY_PATH="$toolchain/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
cmake -S gpu-runtime/MNN-3.0.4 -B gpu-runtime/build-arm64 \
    -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
    -DCMAKE_C_COMPILER="$toolchain/usr/bin/aarch64-linux-gnu-gcc-12" \
    -DCMAKE_CXX_COMPILER="$toolchain/usr/bin/aarch64-linux-gnu-g++-12" \
    -DCMAKE_C_FLAGS="-I$toolchain/usr/include" \
    -DCMAKE_CXX_FLAGS="-I$toolchain/usr/include" \
    -DCMAKE_SHARED_LINKER_FLAGS="-L$toolchain/usr/lib/aarch64-linux-gnu -Wl,--allow-shlib-undefined" \
    -DMNN_OPENGL=ON -DMNN_OPENCL=OFF -DMNN_VULKAN=OFF \
    -DMNN_SEP_BUILD=OFF -DMNN_BUILD_TOOLS=OFF -DMNN_BUILD_CONVERTER=OFF \
    -DMNN_BUILD_BENCHMARK=OFF -DMNN_OPENMP=OFF
cmake --build gpu-runtime/build-arm64 --target MNN -j2
