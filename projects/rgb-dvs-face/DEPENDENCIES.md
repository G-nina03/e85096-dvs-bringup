# Dependency and reproducibility boundary

The final public bundle contains application source and recorded aggregate metrics, not a disk image or the original private datasets. Boards were already stopped when this source release was prepared. No hardware was restarted for publication.

| Component | Preserved / obtained from | Status |
|---|---|---|
| PC wrappers, ORT STAR export, transport | `OpenFace-3.0/*.py`, `*.ps1` in this bundle | Source included |
| OpenFace model implementation | `openface-test==0.1.26`; official CMU repository | Download separately under its license; no bundled vendor model code/weights |
| Model files | `model-manifest.json`, official upstream weight links | SHA256 and names recorded; binaries excluded |
| OV capture entry | `native/ov5647-cap.py` from the local preboot archive | Source included; same guarded anchors expected by `ov-stream.py` |
| Board Python/NumPy, Dropbear, JPEG | Existing boot runtime and Debian packages | Binary packages excluded; runtime paths documented |
| DVS extended native decoder | Installed Debian `/usr/local/lib/libdvsview.so` | Required `dvs_act_bin`, `dvs_surface`, `dvs_frame` ABI. Exact extended implementation was not present in the PC/WSL source saved for this release. Baseline repository decoder alone is insufficient. Must recover the matching source or obtain the compatible installed runtime before a clean hardware reproduction |
| ROI module | `sensor-roi/driver`, patch and build scripts | Source included; exact vendor kernel build outputs/CFI toolchain are external prerequisites |
| Native activity / renderer kernels | `board-ssh/dvs-fast.c`, `resize-xrgb.c` | Included and independently buildable; not the sensor decoder |
| Rig calibration | `calibration/stereo-tablet-20261219/stereo-candidate.json` | Dot-target geometry only; remeasure a different rig |
| MNN GPU experiment | Build scripts, bridge, CMake, MNN tag 3.0.4 | Optional future work; compatible Mali userspace runtime is external |
| Face pictures/video/raw events/authentication | Owner's local project only | Intentionally excluded |

Do not claim a complete fresh-board reproduction from this release until the DVS decoder dependency and matching kernel/runtime preparation have been satisfied. `native/check-decoder-abi.py` checks symbols only; passing it is not a functional camera or ABI-layout proof. `native/decoder-abi.h` records the interface used by the Python code, not a replacement implementation.

`source-manifest.json` identifies this public bundle. `copied-sources.json` in the local publication preparation folder maps the initially selected files to their working originals; public launcher/document edits are reflected by the final manifest. No secret recovery archive is needed to review the algorithms or run the selected synthetic checks.
