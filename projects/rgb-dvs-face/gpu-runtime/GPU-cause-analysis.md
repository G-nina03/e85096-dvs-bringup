# STAR GPU performance investigation — 2026-12-18

한국어 요약: STAR 전체의 GPU 실행에 성공했다. 기존 GLES 경로의 지연에는 드라이버·런타임 구현의 영향이 컸다. 같은 FP32에서 3.90초 → 2.46초, FP16 최적 경로는 약 1.06초다. 다만 보드 CPU FP32는 1.34초이므로 정밀도를 맞추면 CPU가 여전히 빠르다. 공식 논문의 38ms는 CPU-only 값이며, 현재 전체 STAR와 측정 범위를 먼저 맞춰야 비교할 수 있다. 하드웨어의 최종 성능 한계는 이번 실험만으로 확정할 수 없다.

The initial slow GPU result was not evidence that STAR is CPU-only, or a measurement of the hardware's performance ceiling. Both the execution backend and the Mali userspace driver materially affected performance. The original weights and model input remained unchanged in this investigation.

## Controlled runtime comparisons

Same Debian E850, HDMI cameras running, same 256×256 face crop from repository image 89.jpg, 98 output landmarks. Five timed repetitions except the new detailed GLES baseline (three repetitions). Refreshing input and reading back landmarks are included. Driver/session initialization, tuning and SSH transport are excluded. Every timed repetition is checked against the PyTorch reference with a 0.25-pixel maximum Euclidean error limit in the face crop. This is one-sample numerical validation, not a dataset accuracy test or a live on-board OpenFace deployment.

| Path | MNN precision setting | Median | Maximum observed crop error | Outcome |
| --- | --- | ---: | ---: | --- |
| Board CPU, 4 threads | High / FP32 | 1341.274 ms | 0.000393857 px | Passed |
| Original Mesa GLES | High / FP32 | 3903.950 ms | 0.000084700 px | Passed |
| Original Mesa GLES | Normal / FP16 path | 3573.865 ms | 0.046395314 px | Passed |
| Detailed Mesa GLES baseline | Normal | 3590.119 ms | 0.046395314 px | Passed |
| GLES with project GPU Scale operator | Normal | 2953.963 ms | 0.036217527 px | Passed |
| Vendor OpenCL IMAGE | Normal | 1353.752 ms | 0.101550457 px | Passed |
| Vendor OpenCL BUFFER | Normal, half storage / float compute | 1263.964 ms | 0.178975459 px | Passed |
| Vendor OpenCL IMAGE | Low, half arithmetic | Not timed after accuracy rejection | 0.296485357 px | Failed the selected limit |
| Vendor OpenCL BUFFER | Low, half arithmetic, Fast tuning | 1069.636 ms | 0.172119956 px | Passed |
| Vendor OpenCL BUFFER | Low, half arithmetic, Wide tuning | **1063.043 ms** | 0.172119956 px | Passed |
| Vendor OpenCL BUFFER | High / FP32 | 2456.252 ms | 0.015656585 px across all checks | Passed |

The benchmark source now reports the maximum over all repetitions. In the captured older FP32 log its final summary still contains only the initial 0.004469307-pixel error; the RUN_CHECK lines show the larger value reported in this table. Two early OpenCL logs also print zero in generic GPU counters because that summary initially only read backend 6 counters. Their `BACKEND_STORAGE type=3` and actual `E850_EXEC backend=3` records establish GPU execution; the summary code was corrected for subsequent trials.

At matched FP32 settings the software-path change improves 3903.950 → 2456.252 ms, approximately **1.59×**, while the board CPU remains faster. The best validated half-arithmetic GPU path improves approximately **3.36×** over the initial GLES half path and is approximately **1.26×** the speed of board CPU FP32. The latter comparison includes a precision change relative to CPU and must not be presented as an equal-precision comparison. Wide tuning improves less than 1% over Fast on this sample; Fast remains the practical default to reduce startup tuning time.

## Where time goes

Command-level GLES profiling synchronizes the GPU before and after every command after two warm-up passes. It includes anonymous CPU/GPU copy commands omitted by ordinary model callbacks. These fences alter scheduling, so percentages describe the instrumented pass, not an exact decomposition of the unsynchronized production latency.

| Instrumented GLES pass | Convolution | Copy operations | Synchronized command total |
| --- | ---: | ---: | ---: |
| Baseline | 84.1% | 7.8% | 4300.469 ms |
| GPU Scale enabled | 87.7% | 2.8% | 3774.174 ms |

`board-ssh/GLScaleE850.cpp` implements inference-time channel scaling and bias on the GPU. It moves 59 normalization operations from CPU to GLES without retraining or modifying weights. Copies fall from 77 in each direction to 18 in each direction. Its measured whole-model improvement is approximately 18%. The remaining dominant cost is convolution execution, so removing copies alone does not solve the old GLES path.

OpenCL executes all **514 traced operators**, including **213 convolutions**, Scale, LayerNorm, reductions, coordinate operations and layout operations, on backend 3. No CPU execution commands appear in the traced inference. Initialization, compilation and command submission still involve the CPU. This directly establishes that this STAR inference graph can run entirely on the GPU.

## Driver and alternative runtime findings

Hardware reports `Mali-G52 1 cores r0p0 0x7212`. Kernel driver reports `r38p1-01eac0 (UK version 11.35)`.

Rockchip G52 g13p0 and g24p0 userspace candidates target a different GPU hardware revision. They fail compatibility checks on this board; the g24p0 process crashes. An OpenCL platform name alone does not establish a usable GPU. No compatibility checks or permissions were bypassed.

The official Khadas VIM3 package `linux-gpu-mali-wayland_1.4-r44p0-202311_arm64.deb` contains a matching `libMali.so`. Extracting only that binary into the project and loading it privately successfully creates an OpenCL context for `Mali-G52 r0p0` and runs the full STAR graph. The same library also exposes a working Vulkan instance and integrated Mali-G52 physical device (API 1.3.231). The system GPU libraries, global ICD files, boot image and kernel were not replaced.

* Package source: https://dl.khadas.com/repos/vim3-5.15/pool/main/l/linux-gpu-mali-wayland/linux-gpu-mali-wayland_1.4-r44p0-202311_arm64.deb
* Package SHA256: `e94f0c1f7ced40b3b2916c5c861646739546cafa9607912f5aca3ad358d580ef`
* Extracted library SHA256: `538a958259968287aeeaf504f5953bb8371302e9cf4178e119e24269ba336461`

MNN OpenCL is now a measured alternative. ncnn Vulkan is an available next candidate because its required Vulkan API is now verified, but ncnn STAR speed has not been measured. Arm NN / Arm Compute Library and LiteRT GPU are other possibilities requiring their own model conversion and validation; installing their framework alone is not proof of acceleration. [ncnn Vulkan requirements](https://github.com/Tencent/ncnn/wiki/FAQ-ncnn-vulkan), [MNN runtime options](https://github.com/alibaba/MNN/wiki/engine), [Khadas OpenCL documentation](https://docs.khadas.com/products/sbc/vim3/applications/opencl).

## Comparison with official OpenFace

The [OpenFace 3.0 paper](https://arxiv.org/html/2506.02891v1) specifies a Ryzen Threadripper 1920X @3.5GHz and GTX1080Ti experimental machine, but **Table IV explicitly reports CPU-only speed: 38 ms/frame**, 29.4M parameters and 4.2 GFLOPs. The GTX1080Ti is also explicitly identified for training. The reported CPU-only timing cannot be explained by a difference between that GPU and the E850 GPU. The input dimensions, thread count, timed module boundaries and implementation/counting conventions need to match before treating 38 ms as the equivalent end-to-end target for this deployment.

The current STAR has four hourglass stacks. An independent PyTorch forward-hook count in `OpenFace-3.0/analyze_star_work.py` measures **17,337,155,584 convolution MACs** from 212 `nn.Conv2d` calls at [1,3,256,256], equivalent to approximately 34.67 billion operations if multiply and add count separately. MNN reports **17,340.769 million convolution multiply-accumulates** for 213 converted convolution operators. The small difference includes functional convolution outside the PyTorch module hooks. The source of MNN's count is `source/shape/ShapeConvolution.cpp`; it counts one multiply-accumulate as one unit. This is a substantial mismatch with the paper's aggregate table and warrants scope/configuration verification; it does not establish an error in the paper.

The [official API](https://github.com/CMU-MultiComp-Lab/OpenFace-3.0) supports both CPU and CUDA. [STAR](https://github.com/ZhenglinZhou/STAR) describes a loss for training heatmap-based landmark models; the inference workload here is a CNN plus normalization and coordinate decoding. GPU-friendly implementation is possible, as the full OpenCL execution demonstrates.

The physical GPU remains a small MP1 device, and in our validated FP32 comparison it remains slower than the four-thread board CPU. These trials do not establish a hardware ceiling or a percentage of the remaining gap attributable solely to hardware. Reducing hourglass stacks, channel counts or input size could reduce work further but changes model behavior and requires accuracy evaluation and usually fine-tuning/distillation. Runtime/operator changes preserve the trained model; architecture changes are a separate experiment.

## Reproduce and retained state

Build the separate OpenCL module against the existing project MNN using `sh board-ssh/build-mnn-opencl.sh` in the project WSL directory. This builds `gpu-runtime/mnn-opencl-runtime.tar.gz` without installing system packages. All PC/WSL writes remain in this project, and board access uses COM5 → existing board → Wi-Fi SSH → the verified Debian board.

On Debian, the persistent files are in `~/.e850-star/mnn-opencl-runtime` and `~/.e850-star/vendor-probe`. The private `libOpenCL.so` link and `mali.icd` point to the extracted driver. `sh ~/.e850-star/run-star-opencl.sh buffer 2 fast` runs the recommended benchmark; `buffer 0 fast` selects FP32 and `buffer 2 wide` selects the slightly faster, slower-starting tuning option. Keep runs sequential. Model/session initialization can take much longer than the per-inference times; a live implementation must reuse its session.

Raw summaries are in `logs/gpu-cause-profile-20261218.txt`, `logs/opencl-star-comparison-20261218.txt`, and `logs/vulkan-private-probe-20261218.txt`. Per-module PyTorch counts are in `OpenFace-3.0/results/star-benchmark/star-work-analysis.json`.

Live HDMI and OpenFace continue using the existing PC ONNX CPU path because its measured STAR latency is approximately 187 ms and its whole-loop coordinate update interval approximately 0.22 seconds. The board GPU path has been validated as a benchmark and has not replaced the live pipeline.

Final retained-script check passed with exit 0, five repetitions, median 1072.690 ms and maximum error 0.172119956 px. All GPU benchmark processes exited. OpenFace was restarted afterward; `logs/openface-after-opencl-20261218-150856.log` reports faces, 97–98 reliable landmark points, intermediate tracking and a median 0.23-second coordinate update interval at the 110-sample checkpoint. Its STAR stage is approximately 187 ms. Both HDMI previews remain active.
