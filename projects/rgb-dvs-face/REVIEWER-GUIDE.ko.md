# 교수님 검토용 소스 안내

## 구현한 내용

공개 OpenFace 3.0 사전학습 모델을 PC CPU에서 실행하고, E850 두 대의 OV5647·DVS 입력을 한 HDMI로 합성했다. 자체 기여는 모델 학습보다 **센서 수신, 전송, 공간 보정, 비동기 처리 및 표시 지연 감소**에 있다.

| 검토 대상 | 주요 파일 | 볼 부분 |
|---|---|---|
| PC 추론과 통신 | [live_com5.py](OpenFace-3.0/live_com5.py), [reproduce_image.py](OpenFace-3.0/reproduce_image.py) | COM5 바이너리 프레임, RetinaFace 입력, STAR ONNX CPU, 98점 좌표 반환 |
| 센서 ROI·전송량 | [ov-roi-control.inc](sensor-roi/driver/ov5647-roi-control.inc), [driver-change.patch](sensor-roi/driver-change.patch), [ov-stream.py](board-ssh/ov-stream.py) | 센서 ROI와 VC0 크기 동시 변경, RAW 전처리, JPEG, 프레임 순번 |
| RGB 추적 분리 | [rgb-process.py](board-ssh/rgb-process.py) | 늦은 신경망 좌표를 프레임 이력으로 추적, 최신 결과 전달 |
| DVS 수신·분석 분리 | [fusion-process.py](board-ssh/fusion-process.py), [dvs-parallel.py](board-ssh/dvs-parallel.py) | bounded 공유 메모리 ring, 순서 유지, overflow/reset 처리 |
| 부위 대응·활동 | [stereo-event.py](board-ssh/stereo-event.py), [fusion-runtime.py](board-ssh/fusion-runtime.py), [dvs-fast.c](board-ssh/dvs-fast.c) | 깊이 근사 투영, 눈·입·코 이벤트, 적응 기준, 작은 native 연산 |
| 4영역 화면·연결선 | [hdmi-layout.py](board-ssh/hdmi-layout.py), [resize-xrgb.c](board-ssh/resize-xrgb.c), [dual-hdmi.py](board-ssh/dual-hdmi.py) | dirty 영역·native 확대, 98점 중 공식 WFLW 93개 선, 큰 융합 화면 |
| 재생 비교·한계 | [onboard-comparison.json](calibration/onboard-comparison.json), [ONBOARD-DEPLOYMENT.md](calibration/ONBOARD-DEPLOYMENT.md) | PC 266ms와 보드 1,325ms의 새 좌표 간격, 처리 범위 차이 |
| GPU 후속 실험 | [GPU-cause-analysis.md](gpu-runtime/GPU-cause-analysis.md), [mnn-bridge.cpp](board-ssh/mnn-bridge.cpp) | GLES/OpenCL 비교, 전체 STAR GPU 실행, NPU 실행 미확인 |

`dual-hdmi.py`는 실제 배치용 통합 파일이다. 분리된 모듈을 수정한 뒤 `build-fusion.py`, `build-jpeg.py`로 다시 생성한다. 각 함수의 알고리즘을 읽을 때는 개별 모듈이 편하다.

## 발표에서 구분할 성과

1. **완료:** 두 보드 동시 수신·SSH·한 HDMI 합성, PC ONNX 추론, 공식 98점 연결선, 중간 RGB 추적, DVS 부위 활동과 우선 표시, 센서 ROI 변경.
2. **제한된 검증:** 거치대 스테레오 보정은 원 무늬의 보류 위치 재투영 검사다. 자연 얼굴의 참 좌표나 모든 깊이의 정확한 일치를 검증한 결과가 아니다. 이벤트 중심 방향은 근육·안구의 실제 운동 방향과 동일하다고 보장하지 않는다.
3. **후속 과제:** DVS만으로 눈 감는 중/감음/뜨는 중/뜸을 분류하는 학습 모델, 깜빡임 계수 정확도, 물리적 end-to-end 지연, NPU 실행, 보드 전용 실시간 신경망 최적화.

주황색 활동 강조가 눈 감음/입 열림의 정답을 뜻하지 않는다. OPEN/CLOSED 표시는 RGB 간격 규칙이다. 최종 개인 시연 MP4는 로컬에 보존했으며 이 공개 소스에는 넣지 않았다.

## 기반 코드

- 기존 E850 bring-up: 이 저장소의 기존 `tools/linux510`, `modules`, `docs`와 보존된 이전 커밋 `e9ae93c5841fa93e39ba4d031387750dc2349315`.
- 모델: [CMU OpenFace 3.0](https://github.com/CMU-MultiComp-Lab/OpenFace-3.0), 로컬 참고 체크아웃 `662a555a8566ae3aec8139cb8c72acf6d06e0eb3`, 실행 패키지 `openface-test==0.1.26`.
- 랜드마크 그래프: [STAR 공식 WFLW 설정](https://github.com/ZhenglinZhou/STAR/blob/master/conf/alignment.py). RetinaFace·STAR·다중작업 모델 가중치는 공개 사전학습 파일을 사용했다.
- GPU 런타임 실험: [MNN 3.0.4](https://github.com/alibaba/MNN/tree/3.0.4).

OpenFace 공식 모델·가중치를 우리 소유나 재학습 성과로 표기하지 않는다. OpenFace의 연구용 라이선스와 각 기반 구성요소의 조건은 [THIRD-PARTY.md](THIRD-PARTY.md)를 참고한다.
