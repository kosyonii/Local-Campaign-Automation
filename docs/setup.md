# 설치와 설정

[← README](../README.md) · [실행 방법](usage.md) · [문제 해결](troubleshooting.md) · [구조와 모듈](modules.md) · [클라우드 자동 실행](cloud.md)

로컬 PC에서 처음 세팅하는 순서입니다. 위에서부터 차례대로 진행합니다.

예상 소요: 최초 세팅 30~60분 (계정/권한 발급 대기 시간 제외). Windows와 PowerShell 기준이며, macOS·Linux는 별도 검증이 필요합니다.

**바로가기:** [시작 전에 받아 둘 것](#시작-전에-받아-둘-것) · [프로그램 설치](#프로그램-설치) · [최초 1회 세팅](#최초-1회-세팅) · [설치 확인 (처음 한 번)](#설치-확인-처음-한-번) · [업데이트 받기 (코드가 바뀌었을 때)](#업데이트-받기-코드가-바뀌었을-때) · [환경변수](#환경변수) · [Gemini와 YouTube 인증](#gemini와-youtube-인증) · [설정 파일 (config.yaml)](#설정-파일-configyaml) · [보안 수칙](#보안-수칙)

## 시작 전에 받아 둘 것

아래는 담당자에게 요청해서 받아야 합니다. 직접 만들 수 없습니다.

| 항목 | 용도 | 받는 곳 |
|---|---|---|
| GitHub 레포 접근 권한 | 코드 다운로드 | 레포 담당자 |
| Sprinklr API Key, Access Token | 1단계 데이터 추출 | 레포 담당자 |
| Gemini Developer API 키 | 4단계 Gemini 분석 | 레포 담당자 |
| (선택) Instagram `cookies.txt` | IG 미디어 다운로드 성공률 향상 | [Instagram cookies.txt](#선택-instagram-cookiestxt) 참고 |

## 프로그램 설치

| 프로그램 | 필요 버전 | 설치 확인 명령 |
|---|---|---|
| Git | 최신 | `git --version` |
| Python | **3.14 이상** (`pyproject.toml` 기준) | `python --version` |
| Microsoft Edge | 최신 (Windows 기본 포함, Facebook 댓글 수집에 사용) | 시작 메뉴에서 확인 |
| VS Code | 선택 | |
| uv | 선택, 권장 (패키지 설치가 빠르고 버전이 고정됨) | `uv --version` |

### Git 설치

```powershell
winget install --id Git.Git -e
```

### Python 설치

```powershell
winget install --id Python.Python.3.14 -e
```

### uv 설치 (권장)

```powershell
winget install --id astral-sh.uv -e
```

설치 후 PowerShell을 **새로 열어서** 위 명령으로 확인합니다.

## 최초 1회 세팅

### 코드 받기

본인 상황에 맞는 방법 하나만 진행합니다. 어느 쪽이든 검증이 끝난 버전만 올라가는 `main` 브랜치를 사용합니다.

**방법 A. 처음 받는 경우**

```powershell
cd "$HOME\Desktop"    # 레포를 둘 폴더로 이동 (원하는 폴더면 어디든 됨)
git clone https://github.com/kosyonii/Local-Campaign-Automation.git
cd Local-Campaign-Automation
```

**방법 B. 기존 레포(`dkyng11-25/Local-Campaign-Automation`)를 이미 받아 둔 경우**

새로 받을 필요 없이 기존 폴더에서 아래만 실행합니다. `.env`, `.venv`, 브라우저 로그인 세션, `.instagram_cookies.txt`는 git에 올라가지 않는 파일이라 그대로 쓰고, `.env` 만들기부터 Instagram cookies까지의 단계는 다시 하지 않아도 됩니다.

```powershell
cd "기존_레포_폴더_경로"
git status                  # 직접 수정한 파일이 있는지 확인 (아래 주의 참고)
git remote add seoyeon https://github.com/kosyonii/Local-Campaign-Automation.git
git fetch seoyeon
git checkout -b seoyeon-main seoyeon/main
```

이후 업데이트는 이 브랜치(`seoyeon-main`)에서 `git pull`만 하면 됩니다.

> **주의:** `git status`에 수정된 파일이 보이면(특히 `sprinklr_payloads\*.json`) `git checkout`이 막힐 수 있습니다. 직접 수정한 내용이 필요 없다면 `git stash`로 잠시 치워 두고, 필요한 수정이었다면 담당자에게 먼저 문의하세요.
> 기존 레포의 `main` 브랜치는 그대로 두므로 언제든 `git checkout main`으로 돌아갈 수 있습니다.

### 가상환경 만들고 패키지 설치

**방법 A. uv 사용 (권장)**

```powershell
uv sync
```

`uv.lock` 기준으로 `.venv`가 만들어지고 필요한 패키지가 모두 설치됩니다.

**방법 B. pip 사용**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

> `requirements.txt`에 필요한 패키지가 모두 들어 있어서 이 한 줄이면 됩니다.
> `Activate.ps1` 실행이 막히면 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`를 한 번 실행합니다.

VS Code를 쓰는 경우: 폴더를 연 뒤 `Ctrl+Shift+P` → `Python: Select Interpreter` → `.venv`를 선택합니다. 터미널은 VS Code의 PowerShell을 그대로 쓰면 됩니다.

### `.env` 파일 만들기

프로젝트 루트(`run_pipeline.py`와 같은 폴더)에 `.env` 파일을 만들고 받은 값을 넣습니다.

```env
SPRINKLR_API_KEY=여기에_키
SPRINKLR_ACCESS_TOKEN=여기에_토큰
```

선택 설정(기본값이 있어서 보통은 필요 없음): `GEMINI_MODEL`, `GEMINI_MAX_WORKERS`(기본 3).

`.env`는 `.gitignore`에 들어 있어서 git에 올라가지 않습니다.

### Gemini API 키 설정

`.env.example`을 참고해 프로젝트 루트 `.env`에 `GEMINI_API_KEY`를 설정합니다. Google AI Studio의 Gemini Developer API 키를 사용합니다. YouTube 댓글 링크가 필요하면 `YOUTUBE_DATA_API_KEY`도 함께 설정합니다. API 키 대신 Vertex AI를 쓰려면 [Vertex AI 사용](#vertex-ai-사용)을 봅니다.

### 소셜 채널 로그인 (최초 1회)

Facebook 댓글 수집은 이 PC 전용 Edge 프로필(`.fb_browser_profile`)에 로그인한 세션을 씁니다. 이 폴더는 PC마다 따로 만들어지며 git으로 공유되지 않습니다. X 댓글 링크는 로컬과 Cloud Run 모두 Sprinklr API로 조회하므로 Edge 로그인이 필요 없습니다.

1. 파이프라인 실행 중 로그인이 필요하면 Edge 창이 **자동으로 열립니다.**
2. 열린 창에서 해당 계정으로 로그인합니다.
3. 로그인을 마치면 **그 Edge 창을 직접 닫습니다.** 이후 실행부터는 세션을 재사용합니다.
4. 세션이 만료되면 같은 창이 다시 열립니다. 제한 시간은 10분입니다.

사용할 계정은 담당자에게 확인합니다. TikTok 댓글은 Sprinklr Listening API에서 영상 ID로 조회합니다. 위젯의 `COMMENTS_COUNT`가 0인 영상도 조회하며, 영상 작성자 본인의 댓글은 제외합니다.

### (선택) Instagram cookies.txt

IG 미디어 다운로드는 `.instagram_cookies.txt` 파일이 있으면 로그인 쿠키를 사용합니다. 파일이 없으면 쿠키 없이 시도하므로 일부 게시물이 실패할 수 있습니다.

1. Edge/Chrome에 Instagram 로그인
2. 쿠키를 Netscape 형식 `cookies.txt`로 내보내는 확장 프로그램으로 내보내기
3. 프로젝트 루트에 `.instagram_cookies.txt`라는 이름으로 저장 (git에 올라가지 않음)

## 설치 확인 (처음 한 번)

프로젝트 루트에서 실행해서 오류가 없는지 봅니다.

```powershell
uv run python -c "import pandas, openpyxl, requests, playwright, yt_dlp, gallery_dl, streamlit, google.genai; print('OK')"
```

`OK`가 출력되면 설치가 끝난 것입니다. pip 방식이면 `.venv`를 활성화한 상태에서 `uv run`을 빼고 `python -c "..."`로 실행합니다.

## 업데이트 받기 (코드가 바뀌었을 때)

실행 중인 작업이 없을 때 진행합니다.

```powershell
git pull
uv sync
```

([코드 받기](#코드-받기) 방법 B로 받았다면 `seoyeon-main` 브랜치에 있는 상태에서 실행합니다. `git branch`로 확인할 수 있습니다.)

pip 방식은 `git pull` 후 `pyproject.toml`/`requirements.txt`가 바뀌었을 때만 `python -m pip install -r requirements.txt`를 다시 실행합니다.

`git pull`이 "local changes would be overwritten"으로 막히면, 직접 수정한 파일이 있다는 뜻입니다. 특히 `sprinklr_payloads\*.json`은 git이 추적하므로 임의로 수정하지 않습니다. 수정했다면 담당자에게 문의하세요.

## 환경변수

프로젝트에서 `.env` 파일을 사용하는 경우 프로젝트 루트에 `.env` 파일을 생성합니다.

환경변수는 다음과 같습니다.

```env
SPRINKLR_API_KEY=
SPRINKLR_ACCESS_TOKEN=
GEMINI_API_KEY=
YOUTUBE_DATA_API_KEY=

# 선택
# GEMINI_MODEL=
# GEMINI_MAX_WORKERS=3

# 클라우드 자동 실행에서만 사용
CAMPAIGN_RESULT_BUCKET=
SLACK_BOT_TOKEN=
SLACK_RECIPIENT_ID=
```

`.env.example`을 복사해 사용할 수 있습니다.

## Gemini와 YouTube 인증

일반 실행과 누락건 LLM 분석은 기본적으로 `GEMINI_API_KEY`로 인증합니다. 배포 시에는 같은 이름으로 Secret Manager 값을 주입합니다. 버킷 접근에는 Cloud Run Job의 서비스 계정 권한을 사용합니다.

### Vertex AI 사용

아래 환경변수를 설정하면 API 키 대신 Vertex AI를 사용합니다. 플래깅, LLM 분석, 누락건 분석에 모두 적용됩니다. Vertex AI 호출이 실패해도 API 키 방식으로 자동 전환하지 않습니다.

| 환경변수 | 값 |
|---|---|
| `GOOGLE_GENAI_USE_ENTERPRISE` | `true`면 Vertex AI 사용 |
| `GOOGLE_CLOUD_PROJECT` | 호출 비용이 청구되는 GCP 프로젝트 ID (필수) |
| `GOOGLE_CLOUD_LOCATION` | 모델 위치 (기본값 `global`) |

실행 계정에는 `roles/aiplatform.user` 권한이 필요합니다. Cloud Run Job은 서비스 계정 `local-campaign-weekly`를 사용하고, 내 PC에서는 `gcloud auth application-default login`으로 로그인한 계정을 사용합니다. Streamlit 화면은 Vertex AI를 쓰는 경우에도 `GEMINI_API_KEY` 설정을 요구합니다.

Cloud Run Job에 적용하는 방법은 [클라우드 자동 실행](cloud.md#vertex-ai-설정)을 봅니다.

YouTube 댓글 수집은 로컬과 Cloud Run에서 모두 YouTube Data API v3를 사용합니다. 로컬은 프로젝트 루트 `.env`에 `YOUTUBE_DATA_API_KEY`를 설정하고, Cloud Run은 같은 환경 변수 이름으로 Secret Manager 값을 주입합니다. API가 반환한 최상위 댓글 최대 50개 중 영상 게시자와 채널 ID가 다른 첫 댓글의 링크를 저장합니다.

## 설정 파일 (config.yaml)

공용 설정은 `config.yaml`에서 관리합니다. 국가·법인 매핑, 플래깅 규칙, 타이밍 CSV 설정도 같은 파일에 있습니다.

```yaml
gemini:
  model: gemini-helium

sprinklr:
  start_datetime: null
  end_datetime: null

cloud:
  max_retries: 2
  task_timeout_seconds: 7200
```

- 모델 선택 우선순위는 CLI의 `--model`, 환경변수 또는 `.env`의 `GEMINI_MODEL`, YAML의 `gemini.model` 순서입니다.
- `cloud` 값은 자동 실행과 배포 스크립트가 함께 사용합니다. 바꾼 뒤에는 다시 배포해야 Job에 적용됩니다.
- Sprinklr 기간은 한국시간 기준입니다. 두 값을 `null`로 두면 기존 방식으로 날짜를 입력합니다. 기간을 설정하면 Streamlit의 기본값이 되며, 직접 실행에서는 날짜 입력란을 비워 사용할 수 있습니다. 직접 입력한 날짜가 우선합니다. Streamlit은 시작 분의 00초와 종료 분의 59초를 사용합니다.
- 일반 수집과 누락건 수집은 실행 날짜를 API 요청을 만들 때 적용합니다. 조회 날짜가 바뀌어도 원본 payload JSON의 날짜는 바뀌지 않습니다.

## 보안 수칙

공유하거나 커밋하지 않습니다: `.env`, Sprinklr Key/Token, 서비스 계정 JSON, `.instagram_cookies.txt`, 브라우저 프로필 폴더, 고객 데이터가 담긴 Excel(`output\`)과 미디어(`media_output\`).
위 항목들은 `.gitignore`에 들어 있지만, 새 파일을 만들 때는 `git status`로 한 번 더 확인합니다.

다음도 Git, 메일, 메신저로 공유하지 않습니다.

* Google Cloud 서비스 계정 JSON Key
* 인증 토큰이 포함된 로그

제외 대상은 [.gitignore](../.gitignore)에서 관리합니다.

JSON Schema 가 제외되지 않도록 `*.json` 전체를 `.gitignore`에 등록하지 않는 것을 권장합니다. 따라서 `prompts/response_schema.json`처럼 프로젝트 실행에 필요한 JSON 파일은 Git에서 관리할 수 있습니다.
