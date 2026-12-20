// Project GLES implementation of inference-time channel affine normalization.
#include "backend/opengl/GLBackend.hpp"
#include "core/Execution.hpp"
#include "core/Macro.h"
#include <cstdlib>
#include <cstring>
#include <memory>

namespace MNN { namespace OpenGL {
static const char* scaleShader = R"(
layout(FORMAT, binding=0) writeonly uniform PRECISION image3D dst;
layout(location=1) uniform PRECISION sampler3D src;
layout(std430, binding=2) readonly buffer Scales { vec4 scale[]; };
layout(std430, binding=3) readonly buffer Biases { vec4 bias[]; };
layout(location=4) uniform ivec3 size;
layout(local_size_x=XLOCAL, local_size_y=YLOCAL, local_size_z=ZLOCAL) in;
void main() {
    ivec3 p = ivec3(gl_GlobalInvocationID);
    if (all(lessThan(p, size))) {
        vec4 value = texelFetch(src, p, 0);
        imageStore(dst, p, value * scale[p.z] + bias[p.z]);
    }
}
)";

class GLScaleE850 : public Execution {
    std::shared_ptr<GLProgram> program;
    std::shared_ptr<GLSSBOBuffer> scales, biases;
    int local[3];
public:
    GLScaleE850(const Op* op, Backend* bn) : Execution(bn) {
        const auto* data = op->main_as_Scale();
        int count = data->scaleData()->size();
        size_t bytes = UP_DIV(count, 4) * 4 * sizeof(float);
        scales.reset(new GLSSBOBuffer(bytes));
        biases.reset(new GLSSBOBuffer(bytes));
        auto* s = static_cast<float*>(scales->map(GL_MAP_WRITE_BIT | GL_MAP_INVALIDATE_BUFFER_BIT));
        if (s) { std::memset(s, 0, bytes); std::memcpy(s, data->scaleData()->data(), count * sizeof(float)); }
        scales->unmap();
        auto* b = static_cast<float*>(biases->map(GL_MAP_WRITE_BIT | GL_MAP_INVALIDATE_BUFFER_BIT));
        if (b) {
            std::memset(b, 0, bytes);
            if (data->biasData()) std::memcpy(b, data->biasData()->data(), count * sizeof(float));
        }
        biases->unmap();
    }
    ErrorCode onResize(const std::vector<Tensor*>&, const std::vector<Tensor*>&) override {
        std::vector<std::string> prefix;
        setLocalSize(prefix, local, 8, 8, 1);
        program = static_cast<GLBackend*>(backend())->getProgram("e850_channel_scale", scaleShader, prefix);
        return NO_ERROR;
    }
    ErrorCode onExecute(const std::vector<Tensor*>& inputs, const std::vector<Tensor*>& outputs) override {
        auto* gpu = static_cast<GLBackend*>(backend());
        const auto* src = inputs[0];
        const auto* dst = outputs[0];
        program->useProgram();
        glBindImageTexture(0, dst->deviceId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, gpu->getTextrueFormat());
        glActiveTexture(GL_TEXTURE0);
        glBindTexture(GL_TEXTURE_3D, src->deviceId());
        glUniform1i(1, 0);
        glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 2, scales->getId());
        glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 3, biases->getId());
        int w = src->width(), h = src->height(), c4 = UP_DIV(src->channel(), 4);
        glUniform3i(4, w, h, c4);
        gpu->compute(UP_DIV(w, local[0]), UP_DIV(h, local[1]), UP_DIV(c4, local[2]));
        return NO_ERROR;
    }
};

class ScaleCreatorE850 : public GLBackend::Creator {
public:
    Execution* onCreate(const std::vector<Tensor*>& inputs, const std::vector<Tensor*>& outputs,
                        const Op* op, Backend* bn) const override {
        if (!std::getenv("E850_MNN_GPU_SCALE")) return nullptr;
        auto* data = op->main_as_Scale();
        if (inputs.size() != 1 || outputs.size() != 1 || !data || !data->scaleData() ||
            data->scaleData()->size() != inputs[0]->channel() ||
            (data->biasData() && data->biasData()->size() != data->scaleData()->size())) return nullptr;
        return new GLScaleE850(op, bn);
    }
};
GLCreatorRegister<ScaleCreatorE850> registerScaleE850(OpType_Scale);
} }
