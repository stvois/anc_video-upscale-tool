# Claude·Codex 외부 제어: CLI와 MCP

기존 `VideoUpscaler.exe`는 GUI로 그대로 사용합니다. 자동화에는 같은 폴더의 **`VideoUpscalerCLI.exe`**를 사용하세요. 별도 Python·Node.js·MCP 패키지 설치 없이 포터블에서 실행됩니다. 영상·이미지 확대, 영상·이미지 노이즈 제거, 생성용 이미지 보정을 기존 처리 엔진으로 실행합니다. 비교 창은 기존 GUI에서 사용합니다.

CLI/MCP 실행만으로 엔진을 다운로드하거나 클라이언트 설정을 변경하지 않습니다. 필요한 엔진은 GUI에서 먼저 준비하세요. 일반 AI에는 Real-ESRGAN, 고정밀 AI/CUDA 필터에는 고정밀 엔진이 필요합니다. 배포 폴더의 `tools`, `ffmpeg`도 함께 옮겨야 합니다.

## CLI로 바로 실행

PowerShell에서 포터블 폴더를 연 뒤 실행합니다. 한글·공백 경로는 따옴표로 감싸세요.

```powershell
./VideoUpscalerCLI.exe doctor
./VideoUpscalerCLI.exe options
./VideoUpscalerCLI.exe probe "D:/VideoWork/원본.mp4"

./VideoUpscalerCLI.exe upscale-video --input "D:/VideoWork/원본.mp4" --output "D:/VideoWork/결과.mov" --model anime --scale 2 --denoise none --preserve 70 --format prores-lt --quality high
```

위 예시는 GUI의 영상 시작값과 같습니다. `upscale`은 `upscale-video`의 별칭입니다. ProRes LT는 10비트 4:2:2 출력이며 최종 인코딩은 CPU입니다. 일반 AI 중간 처리의 8비트 제한은 GUI와 같습니다. ProRes의 `high/balanced/small`은 각각 Q2/Q3/Q4입니다. 원본 이상 비트레이트 유지는 ProRes에 적용하지 않습니다.

```powershell
# 영상 노이즈 제거: 암부+발광 통합, NVIDIA 필터, ProRes LT
./VideoUpscalerCLI.exe denoise-video --input "D:/VideoWork/원본.mp4" --output "D:/VideoWork/클린.mov" --mode combined --filter-device cuda --quality high

# 이미지 확대 / 이미지 노이즈 제거 / 이미지 보정
./VideoUpscalerCLI.exe upscale-image --input "D:/VideoWork/원본.png" --output "D:/VideoWork/확대.png"
./VideoUpscalerCLI.exe denoise-image --input "D:/VideoWork/원본.png" --output "D:/VideoWork/클린.png" --device nvidia --strength high --saturation-regions low --brightness-regions dark
./VideoUpscalerCLI.exe prepare-image --input "D:/VideoWork/원본.png" --output "D:/VideoWork/보정.png" --adjustments '{"gamma":1.08,"highlights":-10,"saturation":110,"shadow_lift":8}'
```

이미지 작업은 `--input`에 폴더를, `--output`에 **새 결과 폴더**를 지정해 일괄 처리할 수 있습니다. 개별 이미지는 형식과 확장자를 맞추세요. 이미지 확대는 알파 제거 PNG가 기본이고 `--alpha preserve`로 투명도를 유지할 수 있습니다. 보정에서 `--format png16`은 16비트 PNG 저장입니다. 이미지 노이즈 제거의 `--device cpu`는 CUDA/Vulkan 없이 CPU로 처리합니다.

Windows PowerShell 5에서 JSON 문자열의 따옴표가 잘못 전달되면 `--options-file` 또는 `run --job`의 JSON 파일 방식을 사용하세요.

전체 옵션은 `options`의 JSON 스키마 또는 각 명령의 `--help`에서 확인합니다. 불리언은 `--hardware-encode` / `--no-hardware-encode`처럼 선택합니다. `--options-file options.json`은 옵션 객체를 읽으며 개별 CLI 옵션이 그 값을 덮어씁니다.

| 작업 명령 | 주요 옵션 |
|---|---|
| `upscale-video` | `backend`: ai/lanczos/precision/precision_fp16/precision_stream, `model`: anime/real, `scale`: 2/4, `preserve`: 0~100 |
| `upscale-image` | `backend`: ai/lanczos, `model`, `scale`, `preserve`, `alpha`: remove/preserve |
| `denoise-video` | `strength`: none/light/balanced/strong, `mode`: general/shadow/glow/combined, `filter_device`: auto/cpu/cuda, `glow_color` |
| `denoise-image` | `strength`: low/medium/high, `device`: nvidia/cpu, `preserve`, `alpha` |
| `prepare-image` | `adjustments`: 노출·명도·대비·감마·하이라이트 등 12개 보정값, `format`: png/png16/jpg/webp |

영상 형식은 `prores-lt`, `mp4-h264`, `mp4-h265`, `mp4-h265-10`, `mkv-h265`, `mkv-h265-10`입니다. 영상 노이즈 제거는 기존 GUI와 같이 MOV/MP4를 지원하며 HEVC는 `mp4-h265-10`을 사용합니다. 고정밀 AI는 10비트 출력만 받으며 FP16/스트리밍은 NVIDIA CUDA를 사용하고 노이즈 제거/RIFE를 끈 상태로 실행합니다. 스트리밍의 캐시는 꺼집니다. GPU 필터와 하드웨어 인코딩은 서로 다른 옵션입니다.

## 이미지 노이즈 제거의 채도·밝기 영역 선택

GUI에서 **채도 영역(고채도·중채도·저채도)**과 **밝기 영역(밝음·중간·어두움)**을 체크합니다. 기본은 모두 체크되어 전체에 적용됩니다. 그룹마다 최소 한 개를 선택하며, 그룹 안 여러 체크는 합집합(OR), 채도와 밝기 그룹 사이는 교집합(AND)입니다. 예를 들어 저채도+어두움은 어둡고 채도가 낮은 영역에만 적용합니다. 이는 노이즈를 제거할 영역이며, 선택 밖은 원본 처리 픽셀을 유지합니다. 8비트 PNG 기준으로 확인했으며 JPG/WebP는 최종 저장 압축 때문에 선택 밖 픽셀도 바뀔 수 있습니다. 기존 이미지 노이즈 제거와 같이 중간 처리는 8비트입니다.

```powershell
./VideoUpscalerCLI.exe denoise-image --input "D:/VideoWork/원본.png" --output "D:/VideoWork/클린.png" --device nvidia --strength high --saturation-regions low medium --brightness-regions dark
```

```json
{
  "action": "denoise-image",
  "input": "D:/VideoWork/원본.png",
  "output": "D:/VideoWork/클린.png",
  "options": {
    "strength": "high", "device": "nvidia", "preserve": 0,
    "saturation_regions": ["low", "medium"],
    "brightness_regions": ["dark"]
  }
}
```

채도는 원본 RGB의 HSV 채도이며 기준은 25%/65%, 밝기는 RGB 가중 표시 밝기(0.2126R+0.7152G+0.0722B)이며 기준은 25%/70%입니다. 각 경계 앞뒤 5%p에서는 부드럽게 섞어 갑작스러운 이음매를 줄입니다. 따라서 경계에 걸친 색·밝기는 부분적으로 처리됩니다. 선·광택을 인식하는 기능은 아니므로 선택한 영역 안의 세부 표현은 여전히 부드러워질 수 있습니다.

원본 유지는 선택 영역 안의 제거 강도를 조절하는 기존 혼합 옵션입니다. 원본 유지 100%는 전체 원본과 같고, 원본 유지 0%는 선택 영역에 제거 결과를 그대로 반영합니다. NVIDIA 모드의 노이즈 필터는 Vulkan GPU, 영역 계산·합성은 CPU에서 실행합니다. 전체 이미지의 노이즈 결과를 계산한 뒤 영역을 합성하므로 작은 영역 선택이 처리 시간 단축을 보장하지는 않습니다. 추가 모델 다운로드는 없습니다. 단일 파일·폴더 작업 모두 지원합니다.

MCP 서버 버전은 1.4.0입니다. 이전 선·광택 보호 옵션은 삭제되었습니다. 기존 클라이언트를 재연결한 뒤 `upscaler_options`에서 두 영역 배열을 확인하세요.

## 가는 선 보호 굵기

이미지 노이즈 제거의 **가는 선 보호 굵기**에서 **1~8 px** 또는 사용 안 함을 선택하며 기본은 **2 px**를 선택합니다. 원본 이미지 해상도의 픽셀 기준이며, 비교 창 확대 배율과 무관합니다. 1~3 px부터 비교하세요. 선택한 굵기까지의 좁고 이어진 어두운 선·밝은 선 후보를 찾아 해당 부분의 노이즈 제거를 줄입니다. 선 자체를 새로 그리거나 두껍게 만드는 기능은 아닙니다.

```powershell
./VideoUpscalerCLI.exe denoise-image --input "D:/VideoWork/원본.png" --output "D:/VideoWork/클린.png" --strength high --device nvidia --saturation-regions low --brightness-regions dark --protect-line-width 2
```

MCP/JSON은 `options.protect_line_width: 2`이며 0은 끔입니다. 채도·밝기 영역 선택과 함께 사용하며, 영역 밖은 원본을 유지하고 영역 안에서 가는 선을 추가로 보호합니다. 원본 유지 옵션도 기존대로 사용할 수 있습니다.

8방향의 반대쪽 명암과 선의 연속성을 검사해 작은 점 노이즈·한쪽 경계·넓은 명암을 제외하는 방식입니다. 굵기는 검색 기준이며 모든 곡선이나 흐릿하고 끊어진 선의 실제 폭을 정확히 측정하지는 않습니다. 보호 영역 안의 노이즈나 비슷한 무늬도 남을 수 있습니다. 이전 선·광택 보호와 달리 넓은 명암을 복원하지 않습니다.

NVIDIA에서는 노이즈 필터는 Vulkan GPU, 영역·가는 선 마스크 계산과 합성은 CPU입니다. 추가 모델·CUDA/PyTorch 설치는 필요 없습니다. 보호를 켜면 계산량이 늘어납니다.

## JSON 설정과 작업 관리

`examples/jobs`에 다섯 가지 작업 예시가 있습니다. 입력·출력 경로를 실제 파일에 맞게 고치세요.

```json
{
  "action": "upscale-video",
  "input": "D:/VideoWork/원본.mp4",
  "output": "D:/VideoWork/결과.mov",
  "options": {"model": "anime", "scale": 2, "preserve": 70, "format": "prores-lt", "quality": "high"},
  "overwrite": false
}
```

```powershell
./VideoUpscalerCLI.exe run --job "작업.json"
./VideoUpscalerCLI.exe submit --job "작업.json"
./VideoUpscalerCLI.exe status "반환된_job_id"
./VideoUpscalerCLI.exe list-jobs --limit 20
./VideoUpscalerCLI.exe cancel "반환된_job_id"
```

`run`은 완료까지 기다리고, `submit` 또는 작업 명령의 `--background`는 작업 ID를 즉시 반환합니다. JSON 파일의 상대 경로는 그 파일이 있는 폴더 기준이고 직접 CLI에 쓴 상대 경로는 현재 작업 폴더 기준입니다. 파일 경로를 명시해 주세요. 자동으로 현재 GUI 입력을 가져오지는 않습니다.

표준 출력은 JSON입니다. 기본 동기 실행은 최종 결과 한 개, `--events`는 진행 이벤트와 최종 결과를 한 줄씩 출력하는 NDJSON입니다. 진행률은 0~1이고 상태는 `queued`, `running`, `completed`, `failed`, `cancelled`입니다. 결과에 `outputs`, 실패 시 `error`, 최근 로그와 `log_path`가 있습니다. 시각은 UTC ISO 8601입니다. 동기 실행 종료 코드는 성공 0, 작업 실패 1, 잘못된 입력/제출 실패 2, 취소 130입니다. 제출 명령의 0은 제출 성공이며 처리 성공 여부는 반드시 `status`로 확인합니다.

Ctrl+C는 동기 실행 작업에 취소를 요청합니다. `cancel`도 즉시 강제 완료를 뜻하지 않으므로 최종 상태를 다시 확인하세요. 작업은 별도 프로세스가 처리하며 정상적인 CLI/MCP 연결 종료 뒤에도 상태를 조회할 수 있습니다. 클라이언트가 프로세스 트리 전체를 강제 종료하거나 PC를 끈 경우에는 작업이 중단될 수 있으며 재조회 시 실패로 표시됩니다. 자동 재시작하지 않습니다.

GUI와 외부 작업은 같은 사용자 데이터 폴더에서 **한 번에 하나만 처리**합니다. 실행 중 새 작업은 거절하며 대기열에 몰래 쌓지 않습니다. 기존 입력 파일은 덮어쓸 수 없고, 기존 결과를 교체하려면 단일 파일에 한해 `--overwrite` 또는 JSON `overwrite: true`가 필요합니다. 결과는 별도 임시 위치에서 완성한 뒤 게시하므로 실패·취소 시 기존 출력 파일을 보존합니다. 입력 폴더와 결과 폴더는 서로 포함되지 않는 별도 폴더로 지정합니다.

작업 기록은 기본적으로 사용자 데이터 폴더의 `external_jobs`에 남습니다. `VIDEO_UPSCALER_DATA_DIR`로 엔진/캐시/처리 잠금의 기준 폴더를 바꿀 수 있고 `VIDEO_UPSCALER_JOB_DIR`로 외부 작업 기록 위치만 바꿀 수 있습니다. 서로 연동할 클라이언트에는 같은 환경변수를 사용하세요. 입력 영상·이미지는 네트워크로 업로드하지 않습니다.

## MCP 연결

로컬 **stdio MCP**입니다. 서버 주소나 포트·토큰이 필요하지 않습니다. MCP 클라이언트가 다음 명령을 자식 프로세스로 실행하게 설정합니다.

```text
C:/VideoUpscaler/VideoUpscalerCLI.exe mcp
```

### Claude Code

포터블이 있는 실제 경로로 바꿔 등록합니다. 등록 명령은 사용자가 실행하며 이 프로그램이 기존 Claude 설정을 덮어쓰지 않습니다.

```powershell
claude mcp add --transport stdio --scope user video-upscaler -- "C:/VideoUpscaler/VideoUpscalerCLI.exe" mcp
claude mcp list
```

Claude Desktop은 `examples/mcp/claude_desktop_config.example.json`의 `mcpServers.video-upscaler` 항목을 기존 설정에 **병합**합니다. `command`는 실제 EXE 절대 경로, `args`는 `["mcp"]`입니다. 기존 `mcpServers`의 다른 항목을 지우지 마세요. 앱을 다시 연결한 뒤 도구 목록을 확인합니다. [Claude Code 공식 MCP 안내](https://code.claude.com/docs/en/mcp).

### Codex

로컬 Codex CLI가 설치되어 있다면 다음과 같이 등록합니다.

```powershell
codex mcp add video-upscaler -- "C:/VideoUpscaler/VideoUpscalerCLI.exe" mcp
codex mcp list
```

설정 파일을 직접 편집할 때는 `examples/mcp/codex.example.toml`의 `[mcp_servers.video-upscaler]` 항목을 기존 Codex 설정에 병합합니다. 기존 설정 파일 전체를 교체하지 마세요. 등록 후 클라이언트의 MCP 연결 상태와 도구 목록을 확인하세요. 위 명령 형식은 이 컴퓨터의 `codex mcp add --help`로 확인했습니다.

현재 설치 경로를 반영한 설정 조각은 다음 명령으로도 얻을 수 있습니다. 명령은 설정을 출력하기만 합니다. 포터블을 다른 폴더로 옮기면 경로를 다시 등록합니다.

```powershell
./VideoUpscalerCLI.exe mcp-config --client claude-desktop
./VideoUpscalerCLI.exe mcp-config --client codex
```

| MCP 도구 | 역할 |
|---|---|
| `upscaler_options` | 기능·옵션·기본값 조회 |
| `upscaler_doctor` | FFmpeg·AI 엔진·GPU 준비 확인 |
| `upscaler_probe` | 입력 파일의 코덱·해상도·비트 정보 조회 |
| `upscaler_submit` | 작업 제출, ID 즉시 반환 |
| `upscaler_status` | 진행·완료·오류·로그 조회 |
| `upscaler_list_jobs` | 최근 작업 목록 |
| `upscaler_cancel` | 취소 요청 |

MCP에는 **절대 경로**를 전달합니다. 예를 들어 “`D:/VideoWork/원본.mp4`를 애니메이션 2배, 원본 70%, ProRes LT 고화질로 `D:/VideoWork/결과.mov`에 저장하고 완료 여부까지 확인해줘”라고 요청할 수 있습니다. 에이전트는 옵션/엔진 확인 → 작업 제출 → 상태 조회 → 실제 완료 후 결과 보고 순서로 사용합니다.

브라우저의 원격 Claude 채팅만으로 로컬 stdio EXE에 직접 연결되지는 않습니다. 로컬 프로세스 실행을 지원하는 Claude Desktop/Claude Code/Codex 등에서 설정하세요. 이 구현은 원격 HTTP MCP 서버를 열지 않습니다. [MCP stdio 규격](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports).

## 소스로 실행·빌드

```powershell
py -3 upscaler_cli.py options
py -3 upscaler_cli.py mcp
powershell -ExecutionPolicy Bypass -File ./build_exe.ps1
```

기존 전체 빌드는 GUI EXE와 CLI EXE를 함께 만듭니다. CLI만 다시 빌드하려면 PyInstaller/Pillow가 있는 Python으로 `build_cli.ps1`을 실행합니다. 런타임 MCP 처리는 Python 표준 라이브러리만 사용합니다. 공식 MCP Python SDK는 개발 검증에만 사용하며 배포 파일의 의존성이 아닙니다.


## 여러 이미지 선택 일괄 처리 / 영상 선 보호 (1.4.0)

이미지 노이즈 제거의 시작 기본값은 **강하게(high) + 가는 선 보호 2 px**입니다.
영상 노이즈 제거에도 `--protect-line-width 2` / `options.protect_line_width: 2`를 사용할 수 있습니다(기본 2, 0 끔, 최대 8).
일반·암부·발광부·통합에서 CPU/NVIDIA 필터 모두 지원합니다. 선 마스크와 16비트 합성은 CPU이며, 출력 비트 깊이를 8비트로 낮추지 않습니다. 형식만 변환(strength none)에서는 보호를 적용하지 않습니다. 선 후보를 매 프레임 검사하므로 처리 시간이 늘고 깜빡임이나 일부 노이즈 잔류가 생길 수 있습니다. 짧은 구간부터 비교하세요.

이미지 업스케일·노이즈 제거·생성용 보정은 파일 선택창에서 Ctrl/Shift 다중 선택 또는 여러 파일 드래그를 지원합니다. 선택 개수와 첫 파일이 표시되고 같은 설정을 모든 파일에 적용합니다. 결과는 폴더에 저장하며 이름 충돌은 번호로 구분합니다. 입력란을 직접 바꾸거나 단일 파일·폴더를 새로 선택하면 이전 선택 목록이 해제됩니다.

CLI의 이미지 작업 `--input` 뒤에 여러 경로를 나열하세요. MCP/JSON의 `input`에는 배열을 지정합니다. 기존 단일 경로/폴더 입력도 유지됩니다. 배열 입력은 단 한 장이어도 결과 폴더를 사용합니다. 외부 제어는 새 출력 폴더만 허용하며 전체 성공 후 게시합니다.

```powershell
./VideoUpscalerCLI.exe denoise-image --input "D:/Images/a.png" "D:/Images/b.png" --output "D:/Images/clean_batch"
```

```json
{"action":"denoise-image","input":["D:/Images/a.png","D:/Images/b.png"],"output":"D:/Images/new_clean_batch","options":{"strength":"high","protect_line_width":2}}
```

GUI 작업 목록: 영상 확대·영상 노이즈 제거·이미지 확대·이미지 노이즈 제거·보정 모두 입력/출력/상태 표와 파일 추가·선택 삭제·전체 비우기를 제공합니다. 여러 파일 드래그는 목록에 추가됩니다. 같은 입력은 중복 등록하지 않고 같은 출력 이름은 번호로 구분합니다. 선택 삭제는 원본을 삭제하지 않습니다. 공통 설정으로 순서대로 처리하며 대기·처리 중·완료·건너뜀·오류·중지를 표시합니다. 오류/중지 시 이후 파일은 미처리로 남습니다. 작은 창에서는 설정 영역을 스크롤하며 하단 처리 시작·중지 버튼은 유지됩니다. 영상 일괄 출력은 기존 결과가 없는 폴더를 선택하세요. 영상 일괄 목록은 GUI 기능이며 MCP의 영상 입력은 기존대로 단일 파일입니다.
