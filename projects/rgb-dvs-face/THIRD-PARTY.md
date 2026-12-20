# Source provenance and third-party terms

This release adds integration and experiment code to the existing E850 bring-up repository. It does not replace or relicense existing files. Original headers in kernel-derived source are retained.

- [OpenFace 3.0](https://github.com/CMU-MultiComp-Lab/OpenFace-3.0) model implementation and checkpoints are obtained separately. [Its license](https://github.com/CMU-MultiComp-Lab/OpenFace-3.0/blob/662a555a8566ae3aec8139cb8c72acf6d06e0eb3/LICENSE) is for academic/nonprofit noncommercial research and restricts redistribution. Upstream source, model weights, sample photos, and the installed package are therefore not copied into this public bundle. The local wrapper imports the user's separately obtained package. This is not a grant of rights to those components.
- [STAR](https://github.com/ZhenglinZhou/STAR) supplies the landmark model and WFLW graph convention; RetinaFace supplies face detection. Their own conditions and training-dataset conditions still apply.
- [MNN 3.0.4](https://github.com/alibaba/MNN/tree/3.0.4) is the optional board inference runtime. This bundle contains project build/bridge/patch tooling, not the downloaded MNN tree or Mali vendor libraries.
- PyTorch, torchvision, ONNX, ONNX Runtime, NumPy, SciPy, OpenCV, Pillow, libjpeg-turbo, Dropbear, Linux and Debian retain their respective terms. Dependency versions identify the observed environment, not a new license for any package.
- The two camera rig matrices describe the author's fixed hardware arrangement. Images, original face recordings and private credentials are excluded.

The existing repository has no blanket license recorded in its metadata. No new blanket license is imposed here; reuse permissions must be determined from each applicable source header and owner.
