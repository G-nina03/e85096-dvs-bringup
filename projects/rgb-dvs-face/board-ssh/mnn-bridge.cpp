#include <MNN/Interpreter.hpp>
#include <MNN/Tensor.hpp>
#include <algorithm>
#include <memory>
#include <vector>
#include <string>
#include <stdexcept>
#include <cstring>
#include <dlfcn.h>

namespace {
thread_local std::string error;
struct Context {
    std::unique_ptr<MNN::Interpreter> model;
    MNN::Session* session=nullptr;
    MNN::Tensor* input=nullptr;
    std::unique_ptr<MNN::Tensor> host;
    std::vector<std::string> names;
    std::vector<MNN::Tensor*> outputs;
    std::vector<std::unique_ptr<MNN::Tensor>> buffers;
};
}
extern "C" {
const char* e850_error() { return error.c_str(); }
void* e850_create(const char* path,int backend,int threads,int precision) {
    try {
        if (backend!=0 && backend!=3) throw std::runtime_error("CPU or OpenCL backend required");
        if (backend==3 && !dlopen("libMNN_CL.so",RTLD_NOW|RTLD_GLOBAL)) throw std::runtime_error(dlerror());
        auto ctx=std::unique_ptr<Context>(new Context);
        ctx->model.reset(MNN::Interpreter::createFromFile(path));
        if (!ctx->model) throw std::runtime_error("Cannot load model");
        MNN::BackendConfig config;
        config.precision=precision==0?MNN::BackendConfig::Precision_High:
            precision==2?MNN::BackendConfig::Precision_Low:MNN::BackendConfig::Precision_Normal;
        MNN::ScheduleConfig schedule;
        schedule.type=static_cast<MNNForwardType>(backend);
        schedule.numThread=backend==3?(MNN_GPU_MEMORY_BUFFER|MNN_GPU_TUNING_FAST):threads;
        schedule.backendConfig=&config;
        ctx->session=ctx->model->createSession(schedule);
        if (!ctx->session) throw std::runtime_error("Cannot create model session");
        ctx->input=ctx->model->getSessionInput(ctx->session,nullptr);
        ctx->host.reset(new MNN::Tensor(ctx->input,MNN::Tensor::CAFFE));
        for (const auto& pair:ctx->model->getSessionOutputAll(ctx->session)) {
            ctx->names.push_back(pair.first); ctx->outputs.push_back(pair.second);
            ctx->buffers.emplace_back(new MNN::Tensor(pair.second,MNN::Tensor::CAFFE));
        }
        return ctx.release();
    } catch(const std::exception& e) {error=e.what();return nullptr;}
}
int e850_inputs(void* p) {return static_cast<Context*>(p)->host->elementSize();}
int e850_outputs(void* p) {return static_cast<Context*>(p)->outputs.size();}
const char* e850_name(void* p,int i) {return static_cast<Context*>(p)->names.at(i).c_str();}
int e850_size(void* p,int i) {return static_cast<Context*>(p)->buffers.at(i)->elementSize();}
int e850_run(void* p,const float* input,int n) {
    try {
        auto& c=*static_cast<Context*>(p);
        if (n!=c.host->elementSize()) throw std::runtime_error("Input size mismatch");
        std::copy(input,input+n,c.host->host<float>());
        c.input->copyFromHostTensor(c.host.get());
        if (c.model->runSession(c.session)!=MNN::NO_ERROR) throw std::runtime_error("Inference failed");
        for(size_t i=0;i<c.outputs.size();i++) c.outputs[i]->copyToHostTensor(c.buffers[i].get());
        return 0;
    } catch(const std::exception& e) {error=e.what();return -1;}
}
int e850_read(void* p,int i,float* output,int n) {
    auto& c=*static_cast<Context*>(p);
    if (i<0 || i>=int(c.buffers.size()) || n!=c.buffers[i]->elementSize()) return -1;
    std::copy(c.buffers[i]->host<float>(),c.buffers[i]->host<float>()+n,output);
    return 0;
}
void e850_close(void* p) {delete static_cast<Context*>(p);}
}
