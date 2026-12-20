> 최종 선택: PC CPU/ONNX 경로. 아래 두 보드 전용 구성은 보존된 후속 실험이며 최종 시연 경로가 아니다.

# 두 보드만의 OpenFace·DVS·HDMI 실행

2026-12-21 진행 기록. PC 추론을 제외한 두 보드 경로를 구현하고, 같은 저장 RGB 입력으로 기존 PC 방식과 비교했다. 이어 실제 OV5647 미리보기에서도 98점 결과와 HDMI 반영을 확인했다. 새 사진·동영상 기록은 요청하지 않았다.

## 실행 배치

CPU 번호는 각 보드의 0~7이다. 다른 프로그램이나 커널 IRQ의 배정은 변경하지 않았다.

| 보드·자원 | 담당 작업 |
|---|---|
| OV CPU 0 | RAW 전처리 |
| OV CPU 1 | JPEG 압축·영상 전송 |
| OV CPU 2~5 | RetinaFace 검출·시선/AU 다중작업 모델, MNN 4스레드 |
| OV CPU 6~7 | 카메라 수신 프로세스 |
| Debian CPU 0~1 | DVS 수신·디코더 및 보드 간 수신 |
| Debian CPU 2·3 | DVS 두 준비 작업자, 고정 공유 메모리·순서 유지 |
| Debian CPU 4 | HDMI 합성 |
| Debian CPU 5 | RGB 랜드마크 중간 프레임 추적 |
| Debian CPU 6 | DVS 부위 분석 |
| Debian CPU 7 | STAR 전처리 및 GPU 제출 |
| Debian Mali GPU | STAR 전체 신경망, MNN OpenCL BUFFER 경로 |

OV CPU에서 검출한 박스·시선/AU·원본 프레임 순번을 보드 간 SSH로 보낸다. Debian은 해당 순번의 JPEG를 짧은 처리 캐시에서 찾아 STAR를 실행하고 `face.json`을 로컬로 갱신한다. RGB 추적기는 늦게 도착한 좌표를 현재 프레임까지 추적해 반영한다. DVS 분석과 화면 그리기는 신경망 결과를 기다리는 반복문에 넣지 않았다. PC가 영상이나 좌표를 받아 추론·반송하는 과정은 없다.

OV의 JPEG와 원본 프레임 번호가 실제 Debian 수신 프레임과 같으므로, 서로 다른 시점의 RGB에 박스를 잘못 적용하지 않도록 했다. 두 보드의 단조 시각을 직접 빼서 노출 지연으로 주장하지 않는다.

## 사용할 수 있었던 가속기

두 보드 모두 CPU 0~7이 온라인이었다. Debian에는 `/dev/mali0`과 검증된 사설 Mali OpenCL 런타임이 있다. OV의 현재 BusyBox 커널에는 GPU 장치가 노출되지 않았다.

이번 점검에서도 추론에 사용할 GTI NPU 장치와 SDK 실행 경로는 확인하지 못했다. Debian의 `/dev/npu_throughput*` 이름만으로는 모델을 실행할 수 없다. OV USB 목록은 호스트 루트만 보였고, Debian USB 목록에서도 GTI 모델 실행을 확인할 장치를 찾지 못했다. NPU에는 할당하지 않았으며, GPIO·허브 리셋·전원 제어·권한 변경을 시도하지 않았다.

하드웨어의 공개 사양은 [96Boards 공식 페이지](https://www.96boards.org/product/e850-96b/)를 참고했다. 실제 사용 가능 상태는 위 Linux 장치·실행 점검 결과를 기준으로 한다. MNN CPU/GPU 스케줄 선택은 [공식 Session API](https://mnn-docs.readthedocs.io/en/latest/inference/session.html)를 따랐다.

## 동일 입력 비교

OpenFace 공개 예제 이미지 한 장과 기존 승인된 눈/입 사진 두 장을 동일한 JPEG 전송 경로로 반복 재생했다. RGB 카메라는 이 비교에 사용하지 않았다. DVS는 두 시험에서 계속 실시간 수신했으므로 두 시험의 이벤트 스트림까지 동일한 것은 아니다. 초기화·GPU 튜닝은 정상 구간의 갱신 간격에서 제외했다.

| 항목 | 기존 PC CPU 추론 | 두 보드 CPU/GPU 추론 |
|---|---:|---:|
| 새 신경망 얼굴 좌표 간격 | 0.266초 | 1.325초 |
| 새 좌표 갱신률 | 3.76회/초 | 0.755회/초 |
| HDMI 그리기 | 49.6회/초 | 47.2회/초 |
| RGB 추적·영상 갱신 | 20.1회/초 | 18.3회/초 |
| STAR 실행 | 203ms | 1,252ms |

새 좌표 갱신 간격은 약4.98배 길어졌다. 화면이 47fps라는 것은 STAR가 47fps로 실행된다는 의미가 아니다. 느린 신경망 사이의 추적·DVS 표시가 독립적으로 계속된 결과다. 물리적인 얼굴 동작에서 모니터 주사까지의 총 지연은 측정하지 않았다.

단독 고정 텐서 시험에서 OV CPU4스레드는 검출 신경망 약22.3ms, 다중작업 신경망 약105.9ms였다. 실제 OV 추론 전체는 NumPy 전후처리를 포함해 약222ms였다. Debian GPU STAR 단독은 약1,073ms였으나 동시 DVS·HDMI 시험에서는 약1,252ms였다. 단독/동시 실행과 전후처리 포함 범위를 구분한다.

숫자 원본: `onboard-comparison.json`. 재생성: `python3 -B calibration/summarize-onboard.py`.

## 출력 동등성·정밀도

가중치가 다른 작은 모델로 바꾸지 않았다. 기존 RetinaFace·STAR·다중작업 모델을 그대로 내보냈다. RetinaFace는 FP32 경로, 다중작업 모델은 FP16 저장 가중치/CPU FP32 실행, STAR는 검증된 GPU half 경로다. PC의 FP32와 완전히 같은 정밀도 비교는 아니다.

고정 텐서에서 RetinaFace 최대 출력 절대차는 약0.00162, 다중작업 출력은 약0.00334였다. GPU STAR의 기존 같은 입력 검증과 이번 재측정도 수치 범위 안이었다. 이 검증은 모델 재현의 수치 검사이며 눈 깜빡임 분류 정확도 검증이 아니다.

NumPy 전처리는 저장된 세 입력에서 검사했다. STAR 입력은 공식 OpenCV 전처리와 정확히 일치했고, 다중작업 입력의 최대 절대차는 0.000026 이하였다. 98점 연결선과 별도 RGB 프로세스 검사도 통과했다.

현재 눈·입 OPEN/CLOSED 상태는 이전과 같은 RGB 랜드마크 간격 판정이다. 이번 작업은 연산 위치와 워크로드 분배를 바꾼 것이며 DVS 네 상태 학습 모델을 새로 만든 것이 아니다.

## 실행과 지속성

PC의 COM5 셸에서 다음을 실행한다.

```sh
sh /tmp/ondevice-ssh/start-dual-hdmi.sh onboard
```

현재는 900초 제한 미리보기다. 실행 후 PC OpenFace 프로그램은 필요 없다. 시작 시 Debian 관리자 인증은 기존 저장 인증 방식으로 처리했다. 시작 직후 모델 로드·GPU 준비 동안 좌표가 늦게 나타날 수 있다.

종료:

```sh
sh /tmp/ondevice-ssh/start-dual-hdmi.sh stop
```

OV 모델·새 사설 런타임은 RAM의 `/tmp/ondevice-ssh/onboard`에 있어 재부팅 후 재배치가 필요하다. Debian 모델은 `~/.e850-star/onboard`에 있다. 이번에 부팅 이미지나 자동 부팅 설정을 바꾸지 않았다.

실제 카메라 확인 세션: `/run/e850-dual.dWKPMPjx`, OV 로그 `/tmp/e850-hdmi.VZVZ2K`. `logs/onboard-live-check.txt`에 98점·GPU 실행 시간·HDMI 반영과 녹화 요청 없음이 기록돼 있다.

최종 연속 확인에서는 새 좌표133회, 갱신 간격 중앙값1.317초를 기록했다. 당시 HDMI43~44회/초, RGB15회/초였다. GPU 작업 PID37378의 CPU 허용 목록은7이고 열린 파일 descriptor에서 `/dev/mali0` 사용을 직접 확인했다. 새 녹화 요청은 없었다. 원본: `logs/onboard-live-final.txt`. 실제 입력의 마지막 수치는 위 동일 저장 입력 비교 표와 구분한다.

주요 소스: `board-ssh/onboard-models.py`, `ov-onboard.py`, `onboard-gpu.py`, `mnn-bridge.cpp`, `python-onboard.sh`, `start-dual-hdmi.sh`. 모델 변환과 CPU 빌드는 프로젝트 내부 경로만 사용했다.
