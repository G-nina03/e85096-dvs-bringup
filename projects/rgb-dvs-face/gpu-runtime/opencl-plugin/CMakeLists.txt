cmake_minimum_required(VERSION 3.10)
project(E850_MNN_OpenCL CXX)
get_filename_component(MNN_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../MNN-3.0.4" ABSOLUTE)
file(GLOB_RECURSE CL_SOURCES "${MNN_ROOT}/source/backend/opencl/*.cpp")
add_library(MNN_CL SHARED ${CL_SOURCES} "${MNN_ROOT}/source/backend/opencl/execution/cl/opencl_program.cc")
target_compile_features(MNN_CL PRIVATE cxx_std_11)
target_compile_definitions(MNN_CL PRIVATE MNN_OPENCL_SEP_BUILD MNN_USE_LIB_WRAPPER MNN_OPENCL_SVM_ENABLE CL_HPP_TARGET_OPENCL_VERSION=110 MNN_SUPPORT_INTEL_SUBGROUP MNN_USE_NEON MNN_USE_THREAD_POOL)
target_compile_options(MNN_CL PRIVATE -O3 -fPIC -fvisibility=hidden -fvisibility-inlines-hidden -fno-rtti -fno-exceptions -ffast-math)
target_include_directories(MNN_CL PRIVATE
    "${MNN_ROOT}/include" "${MNN_ROOT}/source" "${MNN_ROOT}/express"
    "${MNN_ROOT}/schema/current" "${MNN_ROOT}/3rd_party"
    "${MNN_ROOT}/3rd_party/flatbuffers/include" "${MNN_ROOT}/3rd_party/half"
    "${MNN_ROOT}/3rd_party/OpenCLHeaders" "${MNN_ROOT}/source/backend/opencl/schema/current")
target_link_libraries(MNN_CL PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/../build-arm64/libMNN.so" dl pthread)
set_target_properties(MNN_CL PROPERTIES BUILD_RPATH "$ORIGIN" INSTALL_RPATH "$ORIGIN")
