# 재현 절차와 환경 구분

이 문서는 소스 검토·PC 단독 추론 준비·이미 bring-up 된 두 보드에서의 재실행을 구분한다. 빈 보드의 부팅/드라이버 설치를 한 명령으로 수행하는 설치기는 아니다.

## 1. PC 준비

확인한 PC 실행 환경은 Windows PowerShell, Python 3.12.16, PyTorch 2.7.1 CPU, torchvision 0.22.1 CPU, ONNX Runtime 1.22.1, NumPy 1.26.4, OpenCV 4.11.0.86, `openface-test` 0.1.26이다. 전체 보존 환경 목록은 `environment-observed.json`에 있다. 패키지 자체가 요구하는 옛 의존성과 실제 설치 환경은 다르므로 공식 패키지는 `--no-deps`로 설치하고 이 환경에 맞췄다.

명령 위치는 **PC PowerShell, 이 디렉터리**다. 전용 가상환경·캐시도 이 안에 만든다. 공식 OpenFace 사용 조건을 먼저 확인한다.

```powershell
$env:TMP = "$PWD\cache"
$env:TEMP = $env:TMP
New-Item -ItemType Directory -Force cache | Out-Null
py -3.12 -m venv .venv
$py = "$PWD\.venv\Scripts\python.exe"
& $py -m pip install --cache-dir cache torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cpu
& $py -m pip install --cache-dir cache -r requirements-pc.txt
& $py -m pip install --cache-dir cache --no-deps openface-test==0.1.26
& $py -B prepare-openface-runtime.py
```

`prepare-openface-runtime.py`는 이 디렉터리 안에 설치된 패키지만 허용하며 MTL의 추가 백본 다운로드를 비활성화한다. 최종 체크포인트를 전부 로드하므로 가중치 변경/재학습은 아니다. SciPy `simps` 호환 처리는 `reproduce_image.py`에 있다. 라이브 실행 래퍼는 공개본에서 `-Python` 기본값을 `python`으로 바꿨다. 기존 패키지 경로 `.runtime` 등을 반드시 사용할 필요는 없다.

공식 [가중치 안내](https://github.com/CMU-MultiComp-Lab/OpenFace-3.0#installation)에서 파일을 받아 `OpenFace-3.0/weights`에 둔다. 공식 예제 `images/89.jpg`도 해당 체크아웃에서 `OpenFace-3.0/images/89.jpg`로 복사하면 ONNX 내보내기 입력을 그대로 맞출 수 있다. 모델 이름·SHA256은 `model-manifest.json`에 있다. 개인 촬영 영상은 필요 없다.

```powershell
& $py -B OpenFace-3.0/benchmark_star.py --export --runs 5 --threads 2
& $py -B OpenFace-3.0/reproduce_image.py OpenFace-3.0/images/89.jpg OpenFace-3.0/results/sample-89
```

첫 명령은 전체 STAR를 `results/star-benchmark/star-wflw-98-fp32.onnx`로 내보내고 PyTorch와 좌표 오차를 확인한다. 두 번째는 공식 PyTorch 경로의 정지 영상 재현이다. 공식 이미지·가중치의 배포 조건에 따라 사용자가 직접 준비하며 공개 소스에 복제하지 않았다.

## 2. 보드 전제

**OV E850:** Linux 5.10.157 BusyBox/initramfs, OV5647 CSI 수신, `/opt/e850-hdmi-runtime/python-arm64.sh`, NumPy와 캡처 소스, `/tmp/ondevice-ssh`의 Dropbear와 라이브러리·본인 SSH 키가 필요하다. 부팅과 센서 bring-up은 상위 저장소 `docs/E85096-LINUX510-BOOT.md`, `modules/ov5647-pablo`, `modules/e850-hdmi`를 참고한다.

**DVS E850:** Debian 12 arm64, 사용한 커널 `5.10.157-00010-g3b6b9ca51034-dirty`, S5KRC1S·fimc-is, `/dev/fb0`, `/usr/local/bin/ov5647-cap.py`, NumPy/OpenCV, SSH 서버·ina 사용자/sudo가 필요하다. 카메라 입력을 8192×127 RAW8 DMA 버퍼로 받고 디코더가 960×720 이벤트 좌표를 만든다. DMA 버퍼 크기는 센서의 공간 해상도가 아니다.

최종 DVS 확장 디코더는 `dvs_act_bin`, `dvs_surface`, `dvs_frame`을 제공해야 한다. **정확한 구현 소스가 이번 PC 보존 자료에 없으므로**, 기본 `tools/linux510/dvsview.c`를 빌드하기만 하면 이 조건이 충족된다고 가정하면 안 된다. `DEPENDENCIES.md` 및 `native/check-decoder-abi.py`로 먼저 확인한다. 해당 의존성이 확보되기 전에는 깨끗한 DVS 보드의 실기 재현은 미완료다.

## 3. 자체 라이브러리·소스 배치

준비된 arm64 컴파일러에서 `board-ssh/build-native.sh`로 `libdvs-fast.so`, `libresize-xrgb.so`를 빌드한다. 이는 디코더를 대체하지 않는 작은 부위 연산·확대 라이브러리다. JPEG는 Debian arm64 `libturbojpeg0` 2.1.5-2의 `libturbojpeg.so.0`을 사용했다. 라이브러리는 ABI가 맞는 환경에서 준비한다.

배치 위치:

| OV `/tmp/ondevice-ssh/` | DVS Debian |
|---|---|
| `start-dual-hdmi.sh`, `face-com5.sh`, `ov-stream.py`, `dual-hdmi.py`, `libturbojpeg.so.0` | `~/.e850-dual/dual-hdmi.py` (시작 스크립트가 전송) |
| `ov-roi-control.py`, `load-roi-driver.sh`, `is-cis-ov5647-roi.ko`, `ov-roi.json` | `~/.e850-star/fusion-pipe.py`, `libdvs-fast.so`, `libresize-xrgb.so`, `libturbojpeg.so.0` |
| 본인 Dropbear 실행기·라이브러리·키 | `~/.e850-dual/fusion-stereo.json` 보정 설정 |

기존 전송 도구 `Send-StarArtifact.ps1`는 PC→COM5→OV→DVS의 제한된 경로만 사용한다. 파일명 보존 옵션 목록을 확인하고, 실행할 소스와 라이브러리만 보낸다. `recover-com5.ps1`는 소유자의 DPAPI 인증 백업과 runtime 압축 파일이 필요하므로 새 사용자의 설치기로 사용할 수 없다. 개인 백업은 공개하지 않는다.

시작 스크립트와 통신 도구에는 **실험한 보드의 ina 사용자·wlan0 링크 로컬 주소·MAC 검증값**이 남아 있다. 다른 거치대/보드는 본인 대상에 맞게 명시적으로 바꾸고 신뢰할 호스트 키와 SSH 공개키를 별도로 설정한다. 자동 포트 검색은 없다. COM5를 PuTTY와 동시에 열 수 없다.

센서 ROI 모듈은 보드와 일치하는 kernel source/config/generated headers/Module.symvers 및 Clang 14 CFI/ThinLTO 빌드 자료가 필요하다. `sensor-roi/build-module.py`의 입력 경로는 실험 당시 WSL의 읽기 전용 자료 경로다. 새 환경에서는 실제 자료 경로로 변경해야 하며 단순히 헤더 하나로 빌드할 수 없다. 기존 모듈을 보존하고 카메라를 닫은 상태에서 로드한다. 상세 변경은 `driver-change.patch`와 `ov5647-roi-control.inc`다.

## 4. 공간 보정

예제 `calibration/stereo-tablet-20261219/stereo-candidate.json`은 **현재 고정 거치대에만** 해당한다. 사용하려면 DVS의 `~/.e850-dual/fusion-stereo.json`으로 복사한다. 카메라의 상대 위치·렌즈·ROI·반전이 달라지면 재보정한다. 원 무늬는 `target-a4.svg` 또는 `target-flash.html`, 계산은 `solve.py`다. 원 영상·얼굴 데이터는 제외했다. 원 무늬 보류 위치 RMS가 약 2.77–4.00px(DVS 480×360 기준)였으며 모든 얼굴 깊이의 정확도를 뜻하지 않는다.

## 5. 최종 실행과 종료

**PC PuTTY → COM5 → OV `/ #`**에서:

```sh
sh /tmp/ondevice-ssh/start-dual-hdmi.sh preview
```

DVS 보드 sudo 암호는 PuTTY에 직접 입력한다. 시작 후 PuTTY를 닫는다. `preview`는 900초이며 `keep`은 명시 종료까지 실행한다. `onboard`는 후속 실험이므로 최종 PC 경로에서는 쓰지 않는다.

**PC PowerShell**에서:

```powershell
& powershell -NoProfile -ExecutionPolicy Bypass -File OpenFace-3.0/Run-OpenFace-Sample.ps1 -Python "$PWD\.venv\Scripts\python.exe" -Live -FusionPipe -DisplayStatus -Seconds 600 -StarBackend onnx -Threads 2
```

`Start-AuthenticatedDemo.ps1`는 선택적인 로컬 저장 인증 방식이다. 사용하려면 PC에서 `Get-Credential -UserName ina | Export-Clixml .secrets/debian-ina.credential.xml`을 본인이 실행한다. 암호·출력 파일은 공개하지 않는다. 기본 자동 실행은 120초, `-Keep`은 지속 실행이다. 사진/녹화 요청 파일은 촬영할 때 별도의 새 사용자 동의를 받은 뒤에만 만든다.

PC 추론은 `Run-OpenFace-Sample.ps1 -Stop`으로 중단하고, COM5 셸에서 `sh /tmp/ondevice-ssh/start-dual-hdmi.sh stop`으로 프로젝트 서비스를 종료한다. 완료를 확인하고 각 보드에서 `sync` 후 정상 OS 종료를 요청한다. 이 공개 정리는 보드를 다시 켜서 검증한 작업이 아니다.

## 6. 얼굴 없는 검사

```sh
# Linux 또는 WSL, NumPy와 OpenCV가 준비된 Python에서
python3 -B verify-source.py
```

구문·기밀 패턴·선별된 합성 이벤트/레이아웃 검사를 수행한다. 개인 NPZ가 필요한 과거 검사들은 `checks-requiring-private-data.txt`에 별도 표시했으며 개인 자료를 만들어낸 것처럼 대체하지 않았다. 얼굴 없는 검사는 실제 카메라 정확도·물리적 지연 검증을 대신하지 않는다.
