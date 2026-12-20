# 최종 결과: PC 보조 RGB–DVS 얼굴 부위 분석

사용자 최종 선택에 따라 PC CPU/ONNX 추론 경로를 발표·평가의 최종 구현으로 삼는다. 두 보드만의 추론 배치는 별도 실험 및 후속 과제이며 최종 시연 경로로 사용하지 않는다.

## 최종 경로

OV E850에서 OV5647 수신·RAW 전처리·JPEG 전송 → Debian/DVS E850에서 RGB 중간 프레임 추적·DVS 수신/부위 분석·HDMI 합성. PC CPU는 COM5→OV→SSH 경로로 영상을 받아 RetinaFace·STAR/ONNX·시선/AU 추론을 수행하고 좌표를 돌려준다.

HDMI는 원본 RGB, OpenFace 98점 연결선, DVS 극성 영상과 큰 융합 결과 화면으로 구성된다. DVS는 상하반전, RGB는 좌우반전 설정이다. 눈·입 OPEN/CLOSED는 RGB 랜드마크 간격, 배수와 주황색 변화 강조는 DVS 지역 활동 기준이다. 주황색 조건을 눈 감음/입 열림으로 바꾼 버전은 적용하지 않았다.

신경망 좌표 사이에도 RGB 추적과 DVS 분석·표시는 계속된다. DVS가 눈의 감는 중/뜨는 중을 학습해 직접 분류하는 모델, 이상행동 판정, 자연 깜빡임 횟수 정확도는 최종 성과에 포함하지 않는다.

## 실행 소스

- PC 추론 진입점: `OpenFace-3.0/Run-OpenFace-Sample.ps1`, `live_com5.py`, `reproduce_image.py`.
- 보드 시작: `board-ssh/start-final-pc.sh` → `start-dual-hdmi.sh preview`.
- OV 수신·전송: `board-ssh/ov-stream.py`.
- DVS/HDMI: `board-ssh/dual-hdmi.py`, 생성 모듈 `fusion-runtime.py`, `stereo-event.py`, `fusion-process.py`, `dvs-parallel.py`, `rgb-process.py`, `hdmi-layout.py`.
- native 부위 계산과 합성: `board-ssh/dvs-fast.c`, `resize-xrgb.c`.
- 센서 ROI: `sensor-roi/driver/`, `driver-change.patch`, `ov-roi-control.py` 및 빌드·적용 스크립트.

보드 준비 후 PC에서:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File board-ssh/Start-AuthenticatedDemo.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File OpenFace-3.0/Run-OpenFace-Sample.ps1 -Live -FusionPipe -DisplayStatus -Seconds 600 -StarBackend onnx -Threads 2
```

첫 명령은 원래 PC 방식이며 `onboard` 인자를 주지 않는다. sudo 인증과 SSH 키는 각 사용자가 로컬에서 구성하며 공개 소스에 포함하지 않는다. 촬영 요청 파일은 별도의 새 사용자 `ㅇ` 뒤에만 생성한다.

## 비교와 후속 과제

같은 저장 RGB 입력을 사용한 최근 비교에서 PC 좌표 갱신은0.266초, 두 보드 전용은1.325초였다. HDMI는각49.6·47.2회/초였다. 이는 신경망 주기와 화면 주기가 서로 다른 결과다. DVS는 두 시험에서 실시간 입력이어서 완전히 동일한 이벤트 재생 비교는 아니다.

보드 전용 구현은 보존한다: `calibration/ONBOARD-DEPLOYMENT.md`, `onboard-comparison.json`, `board-ssh/onboard-*.py`, `ov-onboard.py`, `mnn-bridge.cpp`, `python-onboard.sh`. 후속 과제는 STAR 경량화/가속, NPU 실행 환경 확보, DVS 상태 모델 학습과 공간·시간 정합 검증이다.

PC 최종 시연 영상의 후반5초 파일은 `calibration/evidence/hdmi-demo-1797777698815569581-last5.mp4`에 보존돼 있다. 얼굴이 포함된 영상·사진 및 비밀번호·개인키는 재현 소스 업로드에서 제외한다.
