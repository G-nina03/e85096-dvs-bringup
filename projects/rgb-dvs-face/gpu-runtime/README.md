# STAR on the E850 Mali GPU

**Later investigation on the same day:** a private matching Mali driver now enables OpenCL and Vulkan. Full STAR OpenCL GPU inference passes at approximately 1.06 seconds, with all 514 traced operators on GPU. The detailed comparisons below describe the earlier GLES-only experiment. See [GPU cause analysis](GPU-cause-analysis.md) for the current results, precision controls and paper comparison.

Validated on 2026-12-18 after both boards were power-cycled. All board access used PC COM5 → original BusyBox E850 → wlan0 SSH → the project Debian E850. No direct PC SSH was used.

The private runtime is MNN 3.0.4 with OpenGL ES compute, using the Debian board's existing Mesa/Panfrost kbase shim. Hardware reports `Mali-G52 1 cores r0p0 0x7212`. `/dev/mali0` is accessible. The model and runtime persist in `~/.e850-star` on Debian. The original board's `/tmp/ondevice-ssh` needs restoration after reboot.

## Verified full-model results

Same fixed repository image 89.jpg crop, float input [1,3,256,256], 98 landmarks. One warm-up and five timed repetitions. Timing includes refreshing input and copying output, excludes model/session construction and SSH/file transfer. Every repetition must meet maximum Euclidean error 0.25 pixels in the 256×256 crop relative to the PyTorch reference. This is numerical verification on one sample, not dataset-level accuracy evaluation or a live GPU deployment.

| Configuration | Median per inference | Maximum crop error | Result |
| --- | ---: | ---: | --- |
| Board MNN CPU FP32, 4 threads | 1341.274 ms | 0.000393857 px | Passed |
| Board MNN GLES FP32 | 3903.950 ms | 0.000084700 px | Passed |
| Board MNN GLES FP16 | 3573.865 ms | 0.046395314 px | Passed |
| Board MNN GLES FP16, stride-1 im2col | 4161.036 ms | 0.039555806 px | Passed, slower |

Prior same-sample benchmarks are in `OpenFace-3.0/results/star-benchmark/report.json` and `board-report.json`: PC ONNX CPU, 4 threads/20 runs, 121.892 ms; board ONNX CPU, 4 threads/20 runs, 1922.584 ms. These were earlier sessions and use a different number of repetitions.

All 213 convolutions execute on backend 6 (OpenGL), verified by execution tracing. The graph also uses CPU for Scale (59), LayerNorm (4), rank-3 activations and coordinate operations. There are 77 GPU→CPU and 77 CPU→GPU copy operations in the traced pass. Shader profiling identifies convolution work as a substantial cost, including approximately 80–109 ms for several large layers in the baseline FP16 diagnostic pass. Profiling runs synchronize each observed operation and are separate from the five timed repetitions.

FP16 improves the validated GPU baseline by approximately 8.5%. It remains approximately 2.66 times slower than board MNN CPU and 29.3 times slower than the earlier PC ONNX CPU benchmark. Live OpenFace therefore continues using the existing PC ONNX path. The two camera previews remain on the dual HDMI compositor.

## Runtime fixes

`board-ssh/build-mnn-gles.sh` applies repeatable patches for Linux EGL/GLES linking, shared EGL context lifetime, graph lowering with CPU fallbacks, explicit std430 SSBO layout, proper high precision sampler access for FP32, shader memory barriers and initialized padding. Unsupported tensor ranks use CPU because the legacy GLES copy path misinterprets STAR's [1,98,4096] tensors. Refreshing input before each inference is required for repeated-run parity. FP16 support accepts the advertised full float color-buffer extension as well as the half-float extension. Optional `E850_MNN_IM2COL=1` enables the tested alternative convolution path with explicit zero padding.

Builds and extracted cross compiler/dependencies reside within this project. No system package installation was performed. The GLES backend is a legacy runtime path selected for the currently working driver; this measurement is not a hardware ceiling for a modern optimized runtime.

## Reproduce

From the PC project folder, build through WSL Ubuntu:

```powershell
wsl.exe -d Ubuntu --cd /mnt/c/Users/DESKTOP/Desktop/ondevice --exec sh -lc 'sh board-ssh/build-mnn-gles.sh && sh board-ssh/package-mnn-gles.sh'
pwsh -NoProfile -File board-ssh/Send-StarArtifact.ps1 -Path gpu-runtime/mnn-gles-runtime.tar.gz
```

After using the existing board's COM5 shell to SSH into the verified Debian board as ina, run there:

```sh
cd ~/.e850-star
tar -xzf mnn-gles-runtime.tar.gz -C mnn-runtime
sh run-star-mnn.sh 6 1  # GPU FP16
sh run-star-mnn.sh 6 0  # GPU FP32
sh run-star-mnn.sh 0 0  # CPU FP32, 4 threads
```

The script enforces a 240-second timeout and writes `mnn-BACKEND-PRECISION.log` and `.exit`. Extra diagnostics use `E850_MNN_PROFILE=1` or `E850_MNN_STATS=1`. The optional stride-1 im2col trial uses `E850_MNN_IM2COL=1`; it was slower, so it is not enabled by default. Keep benchmarks sequential.

Verified board logs are `mnn-0-0-fp32-verified.log`, `mnn-6-0-fp32-verified.log`, `mnn-6-1-fp16-verified.log`, and `mnn-6-1-im2col-verified.log`. A captured summary is in `logs/mnn-board-resume-20261218.txt` in this project.

## NPU status

The official E850 schematic identifies U18 as SPR5801S/GTI. After reboot, Linux enumerates the LAN9514 USB hub (0424:9514), its Ethernet function (0424:ec00) and host roots. No NPU USB function is enumerated, and no compatible GTI SDK was found in the inspected runtime locations. Absence from enumeration does not establish whether the package is physically populated. NPU inference is not available in the verified Linux environment. No unknown GPIOs, power controls or shared USB hub resets were changed.

Design references: [E850 hardware manual](https://www.96boards.org/documentation/consumer/e850-96b/hardware-docs/files/e850-96b-hardware-user-manual.pdf), [schematic, page 16](https://www.96boards.org/documentation/consumer/e850-96b/hardware-docs/files/e850-96b-schematics.pdf#page=16).

## Live system restored after the experiment

PC ONNX OpenFace was restarted at 14:33 on 2026-12-18 with two CPU threads and no duration limit. At the 60-sample checkpoint, faces were detected, new coordinate updates had a median interval of 0.22 seconds, STAR took a median 187 ms, and the Debian compositor reported 97–98 reliable landmark points with tracking between anchors. HDMI drawing was approximately 24–27 per second and incoming OV previews approximately 12.5 per second. These are distinct rates. Logs are `logs/openface-onnx-resumed-20261218-143308.log` and the corresponding `.stderr.log`. All standalone MNN benchmark processes had exited before the live restart.
