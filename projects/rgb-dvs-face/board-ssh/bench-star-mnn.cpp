#include <MNN/Interpreter.hpp>
#include <MNN/Tensor.hpp>
#include "core/TensorUtils.hpp"
#include <GLES3/gl31.h>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <csignal>
#include <cstdlib>
#include <execinfo.h>
#include <fstream>
#include <map>
#include <memory>
#include <stdexcept>
#include <vector>
#include <string>
#include <unistd.h>
#include <dlfcn.h>

void reportCrash(int) {
    void* frames[40];
    int count = backtrace(frames, 40);
    backtrace_symbols_fd(frames, count, STDERR_FILENO);
    _exit(139);
}

std::vector<float> readFloats(const char* name, size_t count) {
    std::ifstream file(name, std::ios::binary);
    std::vector<float> values(count);
    if (!file.read(reinterpret_cast<char*>(values.data()), count * sizeof(float)))
        throw std::runtime_error("Cannot read benchmark tensor");
    return values;
}

int main(int argc, char** argv) {
    setvbuf(stdout, nullptr, _IONBF, 0);
    std::signal(SIGSEGV, reportCrash);
    if (argc != 7) {
        std::fprintf(stderr, "Usage: bench-star-mnn MODEL INPUT REFERENCE BACKEND RUNS PRECISION\n");
        return 2;
    }
    try {
        auto inputValues = readFloats(argv[2], 3 * 256 * 256);
        auto reference = readFloats(argv[3], 98 * 2);
        int backend = std::atoi(argv[4]), runs = std::atoi(argv[5]);
        if (runs < 1 || (backend != 0 && backend != 3 && backend != 6)) return 2;
        if (backend == 3 && !dlopen("libMNN_CL.so", RTLD_NOW | RTLD_GLOBAL))
            throw std::runtime_error(dlerror());
        std::unique_ptr<MNN::Interpreter> model(MNN::Interpreter::createFromFile(argv[1]));
        if (!model) throw std::runtime_error("Cannot load MNN model");
        model->setSessionMode(MNN::Interpreter::Session_Debug);
        MNN::BackendConfig config;
        int precision = std::atoi(argv[6]);
        config.precision = precision == 0 ? MNN::BackendConfig::Precision_High :
            (precision == 2 ? MNN::BackendConfig::Precision_Low : MNN::BackendConfig::Precision_Normal);
        MNN::ScheduleConfig schedule;
        schedule.type = static_cast<MNNForwardType>(backend);
        schedule.numThread = 4;
        if (backend == 3) {
            const char* mode = std::getenv("E850_OPENCL_MODE");
            const char* tune = std::getenv("E850_OPENCL_TUNE");
            schedule.numThread = (mode && std::string(mode) == "buffer" ? MNN_GPU_MEMORY_BUFFER : MNN_GPU_MEMORY_IMAGE)
                | (tune && std::string(tune) == "wide" ? MNN_GPU_TUNING_WIDE : MNN_GPU_TUNING_FAST);
        }
        schedule.backendConfig = &config;
        auto* session = model->createSession(schedule);
        if (!session) throw std::runtime_error("Cannot create MNN session");
        auto* input = model->getSessionInput(session, nullptr);
        auto* output = model->getSessionOutput(session, nullptr);
        MNN::Tensor hostInput(input, MNN::Tensor::CAFFE);
        if (hostInput.elementSize() != static_cast<int>(inputValues.size()))
            throw std::runtime_error("Unexpected model input shape");
        std::copy(inputValues.begin(), inputValues.end(), hostInput.host<float>());
        input->copyFromHostTensor(&hostInput);
        if (std::getenv("E850_MNN_DETAIL")) {
            unsetenv("E850_MNN_TRACE");
            for (int warm = 0; warm < 2; ++warm) {
                input->copyFromHostTensor(&hostInput);
                if (model->runSession(session) != MNN::NO_ERROR) throw std::runtime_error("Warmup failed");
            }
            input->copyFromHostTensor(&hostInput);
        }
        MNN::Tensor hostOutput(output, MNN::Tensor::CAFFE);
        if (hostOutput.elementSize() != 196) throw std::runtime_error("Unexpected landmark output size");

        std::map<int, int> operations, convolutions;
        double convolutionMFlops = 0;
        bool dumpStats = std::getenv("E850_MNN_STATS") != nullptr;
        bool profile = backend == 6 && std::getenv("E850_MNN_PROFILE") != nullptr;
        std::chrono::steady_clock::time_point layerStart;
        std::vector<std::pair<double, std::string>> profileRows;
        auto before = [&](const std::vector<MNN::Tensor*>& tensors, const MNN::OperatorInfo* info) {
            if (profile) { glFinish(); layerStart = std::chrono::steady_clock::now(); }
            if (dumpStats && info->name().find("heatmap_act") != std::string::npos) {
                for (auto* tensor : tensors) {
                    std::printf("E850_INPUT %s format=%d device=%llu shape=", info->name().c_str(),
                        (int)MNN::TensorUtils::getDescribe(tensor)->dimensionFormat,
                        (unsigned long long)tensor->deviceId());
                    for (int dim = 0; dim < tensor->dimensions(); ++dim) std::printf("%d,", tensor->length(dim));
                    std::printf("\n");
                }
            }
            return true;
        };
        auto after = [&](const std::vector<MNN::Tensor*>& tensors, const MNN::OperatorInfo* info) {
            if (profile) {
                glFinish();
                double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - layerStart).count();
                profileRows.emplace_back(ms, info->type() + " " + info->name());
            }
            if (tensors.empty()) return true;
            auto* device = MNN::TensorUtils::getDescribeOrigin(tensors[0])->getBackend();
            int type = device ? static_cast<int>(device->type()) : -1;
            operations[type]++;
            if (info->type().find("Convolution") != std::string::npos) {
                convolutions[type]++;
                convolutionMFlops += info->flops();
            }
            if (dumpStats && tensors[0]->getType().code == halide_type_float) {
                MNN::Tensor host(tensors[0], MNN::Tensor::CAFFE);
                tensors[0]->copyToHostTensor(&host);
                int count = host.elementSize();
                double sum = 0, minimum = INFINITY, maximum = -INFINITY;
                for (int i = 0; i < count; ++i) {
                    double value = host.host<float>()[i];
                    sum += value;
                    minimum = std::min(minimum, value);
                    maximum = std::max(maximum, value);
                }
                std::printf("E850_STAT %s %s %d %.9g %.9g %.9g\n", info->name().c_str(),
                            info->type().c_str(), count, minimum, maximum, sum / std::max(1, count));
            }
            return true;
        };
        if (model->runSessionWithCallBackInfo(session, before, after, true) != MNN::NO_ERROR)
            throw std::runtime_error("Instrumented inference failed");
        output->copyToHostTensor(&hostOutput);
        if (profile) {
            std::sort(profileRows.rbegin(), profileRows.rend());
            for (size_t i = 0; i < std::min<size_t>(20, profileRows.size()); ++i)
                std::printf("E850_PROFILE %.3f %s\n", profileRows[i].first, profileRows[i].second.c_str());
        }
        if (backend == 6) {
            auto* renderer = glGetString(GL_RENDERER);
            std::printf("GL_RENDERER %s\n", renderer ? reinterpret_cast<const char*>(renderer) : "unavailable");
        }
        for (auto item : operations)
            std::printf("BACKEND_STORAGE type=%d tensors=%d convolution_outputs=%d\n", item.first, item.second, convolutions[item.first]);
        std::printf("MNN_WORK convolution_mflops=%.6f\n", convolutionMFlops);
        double maxPixelError = 0;
        for (size_t i = 0; i < reference.size(); i += 2) {
            double dx = (hostOutput.host<float>()[i] - reference[i]) * 128.0;
            double dy = (hostOutput.host<float>()[i + 1] - reference[i + 1]) * 128.0;
            if (!std::isfinite(dx) || !std::isfinite(dy)) throw std::runtime_error("Nonfinite landmarks");
            maxPixelError = std::max(maxPixelError, std::hypot(dx, dy));
        }
        std::printf("LANDMARK_ERROR max_crop_pixels=%.9f\n", maxPixelError);
        std::fflush(stdout);
        if (maxPixelError > 0.25) throw std::runtime_error("Landmark parity check failed");
        std::vector<double> times;
        for (int run = -1; run < runs; ++run) {
            auto start = std::chrono::steady_clock::now();
            input->copyFromHostTensor(&hostInput);
            if (model->runSession(session) != MNN::NO_ERROR) throw std::runtime_error("Inference failed");
            output->copyToHostTensor(&hostOutput);
            double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
            double runPixelError = 0;
            for (size_t i = 0; i < reference.size(); i += 2) {
                double dx = (hostOutput.host<float>()[i] - reference[i]) * 128.0;
                double dy = (hostOutput.host<float>()[i + 1] - reference[i + 1]) * 128.0;
                runPixelError = std::max(runPixelError, std::hypot(dx, dy));
                if (!std::isfinite(dx) || !std::isfinite(dy))
                    throw std::runtime_error("Landmark parity failed during timing");
            }
            std::printf("RUN_CHECK %d ms=%.3f max_crop_pixels=%.9f\n", run, ms, runPixelError);
            maxPixelError = std::max(maxPixelError, runPixelError);
            if (runPixelError > 0.25) throw std::runtime_error("Landmark parity failed during timing");
            if (run >= 0) times.push_back(ms);
            std::printf("RUN %d ms=%.3f\n", run, ms);
            std::fflush(stdout);
        }
        std::sort(times.begin(), times.end());
        std::printf("MNN_RESULT backend=%d runs=%d median_ms=%.3f max_crop_pixel_error=%.9f gpu_output_tensors=%d gpu_convolution_outputs=%d\n",
                    backend, runs, times[times.size()/2], maxPixelError,
                    backend == 0 ? 0 : operations[backend], backend == 0 ? 0 : convolutions[backend]);
    } catch (const std::exception& error) {
        std::fprintf(stderr, "STAR_MNN_FAILED %s\n", error.what());
        return 1;
    }
    return 0;
}
