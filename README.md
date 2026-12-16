# Local Campaign Analysis Automation Pipeline

## 설치 및 실행 가이드 (Windows, PowerShell / VS Code)

로컬 PC에서 이 파이프라인을 처음 세팅하고 실행하는 순서입니다.
세부 설정과 운영 방법은 아래 프로젝트 문서의 각 장을 참고합니다.

예상 소요: 최초 세팅 30~60분 (계정/권한 발급 대기 시간 제외)

---

### 0. 시작 전에 받아 둘 것

아래는 담당자에게 요청해서 받아야 합니다. 직접 만들 수 없습니다.

| 항목 | 용도 | 받는 곳 |
|---|---|---|
| GitHub 레포 접근 권한 | 코드 다운로드 | 레포 담당자 |
| Sprinklr API Key, Access Token | 1단계 데이터 추출 | 레포 담당자 |
| Gemini Developer API 키 | 4단계 Gemini 분석 | 레포 담당자 |
| (선택) Instagram `cookies.txt` | IG 미디어 다운로드 성공률 향상 | 2-6단계 참고 |

---

### 1. 프로그램 설치

| 프로그램 | 필요 버전 | 설치 확인 명령 |
|---|---|---|
| Git | 최신 | `git --version` |
| Python | **3.14 이상** (`pyproject.toml` 기준) | `python --version` |
| Microsoft Edge | 최신 (Windows 기본 포함, Facebook 댓글 수집에 사용) | 시작 메뉴에서 확인 |
| VS Code | 선택 | |
| uv | 선택, 권장 (패키지 설치가 빠르고 버전이 고정됨) | `uv --version` |

설치 후 PowerShell을 **새로 열어서** 위 명령으로 확인합니다.

---

### 2. 최초 1회 세팅

#### 2-1. 코드 받기

본인 상황에 맞는 방법 하나만 진행합니다. 어느 쪽이든 검증이 끝난 버전만 올라가는 `main` 브랜치를 사용합니다.

**방법 A. 처음 받는 경우**

```powershell
cd "$HOME\Desktop"    # 레포를 둘 폴더로 이동 (원하는 폴더면 어디든 됨)
git clone https://github.com/kosyonii/Local-Campaign-Automation.git
cd Local-Campaign-Automation
```

**방법 B. 기존 레포(`dkyng11-25/Local-Campaign-Automation`)를 이미 받아 둔 경우**

새로 받을 필요 없이 기존 폴더에서 아래만 실행합니다. `.env`, `.venv`, 브라우저 로그인 세션, `.instagram_cookies.txt`는 git에 올라가지 않는 파일이라 그대로 쓰고, 2-3~2-6단계는 다시 하지 않아도 됩니다.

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

#### 2-2. 가상환경 만들고 패키지 설치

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

#### 2-3. `.env` 파일 만들기

프로젝트 루트(`run_pipeline.py`와 같은 폴더)에 `.env` 파일을 만들고 받은 값을 넣습니다.

```env
SPRINKLR_API_KEY=여기에_키
SPRINKLR_ACCESS_TOKEN=여기에_토큰
```

선택 설정(기본값이 있어서 보통은 필요 없음): `GEMINI_MODEL`, `GEMINI_MAX_WORKERS`(기본 3).

`.env`는 `.gitignore`에 들어 있어서 git에 올라가지 않습니다.

#### 2-4. Gemini API 키 설정

`.env.example`을 참고해 프로젝트 루트 `.env`에 `GEMINI_API_KEY`를 설정합니다. Google AI Studio의 Gemini Developer API 키를 사용합니다.

#### 2-5. 소셜 채널 로그인 (최초 1회)

Facebook 댓글 수집은 이 PC 전용 Edge 프로필(`.fb_browser_profile`)에 로그인한 세션을 씁니다. 이 폴더는 PC마다 따로 만들어지며 git으로 공유되지 않습니다. X 댓글 링크는 로컬과 Cloud Run 모두 Sprinklr API로 조회하므로 Edge 로그인이 필요 없습니다.

1. 파이프라인 실행 중 로그인이 필요하면 Edge 창이 **자동으로 열립니다.**
2. 열린 창에서 해당 계정으로 로그인합니다.
3. 로그인을 마치면 **그 Edge 창을 직접 닫습니다.** 이후 실행부터는 세션을 재사용합니다.
4. 세션이 만료되면 같은 창이 다시 열립니다. 제한 시간은 10분입니다.

사용할 계정은 담당자에게 확인합니다. TikTok 댓글은 Sprinklr Listening API에서 영상 ID로 조회합니다. 위젯의 `COMMENTS_COUNT`가 0인 영상도 조회하며, 영상 작성자 본인의 댓글은 제외합니다.

#### 2-6. (선택) Instagram cookies.txt

IG 미디어 다운로드는 `.instagram_cookies.txt` 파일이 있으면 로그인 쿠키를 사용합니다. 파일이 없으면 쿠키 없이 시도하므로 일부 게시물이 실패할 수 있습니다.

1. Edge/Chrome에 Instagram 로그인
2. 쿠키를 Netscape 형식 `cookies.txt`로 내보내는 확장 프로그램으로 내보내기
3. 프로젝트 루트에 `.instagram_cookies.txt`라는 이름으로 저장 (git에 올라가지 않음)

---

### 3. 설치 확인 (처음 한 번)

프로젝트 루트에서 실행해서 오류가 없는지 봅니다.

```powershell
uv run python -c "import pandas, openpyxl, requests, playwright, yt_dlp, gallery_dl, streamlit, google.genai; print('OK')"
```

`OK`가 출력되면 설치가 끝난 것입니다. pip 방식이면 `.venv`를 활성화한 상태에서 `uv run`을 빼고 `python -c "..."`로 실행합니다.

---

### 4. 파이프라인 실행 (Streamlit 웹 화면)

현재 코드에서 `run_pipeline.py`는 단독 실행 파일이 아니라 Streamlit 화면이 불러 쓰는 모듈입니다. `python run_pipeline.py`로는 아무것도 실행되지 않으므로, 아래 방법으로 실행합니다.

#### 4-1. 화면 띄우기

```powershell
uv run streamlit run streamlit_app.py
```

pip 방식: `python -m streamlit run streamlit_app.py`

브라우저가 `http://localhost:8501`로 열립니다. `start_streamlit_server.bat`은 쓰지 않습니다. 이 파일은 다른 PC의 고정 경로를 가리킵니다.
화면을 띄운 PowerShell 창은 실행이 끝날 때까지 닫지 않습니다.

#### 4-2. 전체 실행 (1~4단계와 썸네일)

`Full Pipeline` 탭에서 조회 시작/종료 시각을 입력하고 실행 버튼을 누릅니다.

```text
조회 시작 시각: 2026-09-21 00:00:00
조회 종료 시각: 2026-09-27 23:59:59
```

> **종료 시각의 초는 반드시 `59`로 입력합니다.** `00`이면 해당 분의 데이터가 누락될 수 있습니다.

실행 로그에 표시되는 `Output 폴더` / `Media 폴더`(예: `output\260927`, `media_output\260927`)를 메모해 둡니다. 같은 날짜로 여러 번 실행하면 `_1차`, `_2차` 폴더가 만들어집니다.

단계별 역할:

| 단계 | 파일 | 하는 일 |
|---|---|---|
| 1 | `sprinklr_export_excel.py` | Sprinklr에서 Raw 데이터 추출 |
| 2a | `raw_to_processed.py` | Raw Excel 정제 |
| 2b | `consumer_reaction_url.py` | 게시물별 소비자 댓글·답글 링크를 정제본의 URL 컬럼에 추가 |
| 3 | `media_extractor.py` | 게시물 이미지·영상 다운로드 |
| 4 | `llm_analysis_pipeline.py` | Gemini 분석 |
| 썸네일 | `thumbnail_inserter.py` | `Campaign Image` 셀에 게시물 대표 이미지 삽입 |

2b와 3단계는 동시에 실행됩니다. 최종 결과는 실행 폴더의 `..._llm_completed_thumbnail.xlsx`입니다. 썸네일 삽입이 실패하면 이미지 없는 `..._llm_completed.xlsx`를 사용합니다.

다른 탭: `Missing Cases`(누락건 보완), `Individual Module`(단계별 재실행), `Buzz Volume`(별도 실행). 사용법은 이 문서 3.2~3.4절을 참고합니다.

---

### 5. 중간에 끊겼을 때 (이어서 실행)

1~4단계에는 체크포인트가 있어서, **끊겼던 실행 폴더에 같은 단계를 다시 실행하면 이어서 처리합니다.**

> `Full Pipeline`을 다시 실행하면 **새 차수 폴더**가 만들어져서 처음부터 시작합니다. 이어가려면 `Individual Module` 탭을 사용합니다.

#### 5-1. Streamlit에서 이어서 실행

1. `Individual Module` 탭을 엽니다.
2. `Module`에서 끊긴 단계를 고릅니다.
3. `Work Date`에 작업 날짜(조회 종료일, 예: 2026-09-27)를 고릅니다.
4. `Existing Run`에서 끊겼던 실행(`output\260927` 등)을 고릅니다.
5. 실행합니다.

#### 5-2. PowerShell에서 직접 이어서 실행 (화면이 안 뜰 때)

끊긴 단계 하나만 실행합니다. 예: `output\260927`, `media_output\260927`

```powershell
# 1단계 (조회 시작/종료 시각을 끊기기 전과 똑같이 입력)
uv run python -m data_collection.sprinklr_export_excel --output-dir "output\260927"

# 2a단계 (작업 날짜 260927 입력)
uv run python -m data_processing.raw_to_processed --output-dir "output\260927"

# 2b단계 (작업 날짜 260927 입력)
uv run python -m data_collection.consumer_reaction_url --output-dir "output\260927"

# 3단계 (작업 날짜 260927 입력)
uv run python -m data_collection.media_extractor --output-dir "output\260927" --media-dir "media_output\260927"

# 4단계 (작업 날짜 260927 입력)
uv run python -m data_processing.llm_analysis_pipeline --output-dir "output\260927"
```

- 1단계는 **끊기기 전과 같은 시각**을 입력해야 이어집니다(다르면 처음부터 시작).
- 체크포인트는 결과 파일 옆의 숨김 파일(`.xxx.checkpoint.json` 등)입니다. 정상 완료되면 자동 삭제되므로 직접 지우지 않습니다.
- 4단계는 성공한 Gemini 호출은 다시 하지 않고 실패한 행만 재시도합니다.
- 2b·3·4단계는 입력 파일의 내용이 바뀌었으면 옛 체크포인트를 자동으로 무시합니다. 수정 시각만 달라진 경우는 같은 입력으로 봅니다.
- 2a단계는 로컬에서 입력 변경을 확인하지 않습니다. 1단계를 다시 만든 뒤에는 `output` 실행 폴더의 `.…_v01_formatted.checkpoint.xlsx`, `.…_v01_formatted.checkpoint.json`을 지우고 실행합니다.
- 이미 완성된 결과를 일부러 다시 만들 때만 `--overwrite`(1~3단계), `--overwrite-results`(4단계)를 붙입니다.
- 썸네일 단계는 PowerShell 직접 실행을 지원하지 않습니다. `Individual Module` 탭에서 `Thumbnail`을 골라 실행합니다.

---

### 6. 업데이트 받기 (코드가 바뀌었을 때)

실행 중인 작업이 없을 때 진행합니다.

```powershell
git pull
uv sync
```

(2-1 방법 B로 받았다면 `seoyeon-main` 브랜치에 있는 상태에서 실행합니다. `git branch`로 확인할 수 있습니다.)

pip 방식은 `git pull` 후 `pyproject.toml`/`requirements.txt`가 바뀌었을 때만 `python -m pip install -r requirements.txt`를 다시 실행합니다.

`git pull`이 "local changes would be overwritten"으로 막히면, 직접 수정한 파일이 있다는 뜻입니다. 특히 `sprinklr_payloads\*.json`은 git이 추적하므로 임의로 수정하지 않습니다. 수정했다면 담당자에게 문의하세요.

---

### 7. 자주 나는 문제

| 증상 | 확인 |
|---|---|
| `python`이 인식되지 않음 | Python 설치 시 "Add to PATH" 체크 여부, PowerShell 재시작 |
| `requires-python >=3.14` 오류 | `python --version`이 3.14 이상인지 확인 |
| `.ps1` 실행 정책 오류 | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| Sprinklr 401/403 | `.env`의 키와 토큰 값, 만료 여부를 담당자에게 확인 |
| Gemini 401/403 | `GEMINI_API_KEY` 값과 해당 키의 API 사용 권한을 확인 |
| Facebook 댓글 수집이 계속 실패 | 열린 Edge에서 로그인 후 창을 닫았는지 확인. 같은 프로필의 Edge가 이미 열려 있으면 먼저 닫기 |
| IG 미디어 다운로드 실패가 많음 | `.instagram_cookies.txt` 유효 여부 확인 |
| 메모리 부족으로 프로세스가 종료됨 | Edge, VS Code 등을 정리하고 5장의 방법으로 이어서 실행 |

---

### 8. 보안 수칙

공유하거나 커밋하지 않습니다: `.env`, Sprinklr Key/Token, 서비스 계정 JSON, `.instagram_cookies.txt`, 브라우저 프로필 폴더, 고객 데이터가 담긴 Excel(`output\`)과 미디어(`media_output\`).
위 항목들은 `.gitignore`에 들어 있지만, 새 파일을 만들 때는 `git status`로 한 번 더 확인합니다.

## 1. 프로젝트 개요

본 프로젝트는 Sprinklr에서 Local Campaign 데이터를 추출하고, 데이터를 정제한 뒤 게시물의 이미지·영상 미디어를 확보하여 LLM 분석 결과까지 생성하는 자동화 파이프라인입니다.

`run_pipeline.py`는 다음 6개 모듈을 실행합니다. 2b와 3단계는 동시에 실행합니다. 사용자는 Sprinklr 조회 시작 시각과 종료 시각만 입력하며, 후속 모듈에서 사용하는 `YYMMDD` 작업 날짜는 종료 시각을 기준으로 자동 생성됩니다.

```text
run_pipeline.py
    │
    ├─ [1] sprinklr_export_excel.py
    ├─ [2a] raw_to_processed.py
    ├─ [2b] consumer_reaction_url.py   # 3단계와 동시 실행
    ├─ [3] media_extractor.py
    ├─ [4] llm_analysis_pipeline.py
    └─ [썸네일] thumbnail_inserter.py
```

각 단계의 주요 역할은 다음과 같습니다.

1. Sprinklr API에서 Local Campaign Raw 데이터 추출
2. Raw Excel을 분석 가능한 형태로 전처리(2a)하고 소비자 댓글·답글 링크를 추가(2b)
3. 게시물별 이미지 및 영상 파일 추출
4. 프롬프트와 미디어를 LLM에 전달하여 분석 결과 생성

썸네일 단계는 게시물의 대표 이미지를 `Campaign Image` 열의 셀 안에 넣고 `..._llm_completed_thumbnail.xlsx`를 만듭니다. `llm_completed` 파일은 그대로 둡니다.

- 이미지는 셀에 꽉 차게 잘라 넣습니다(행 높이 104.25, 열 너비 32).
- 수집하지 못한 행은 칸을 비우고 실행은 성공 처리합니다. 건수는 run_status의 썸네일 단계 결과에 남습니다.
- 삽입 단계 자체가 실패하면 이미지 없는 엑셀을 경고와 함께 발송합니다.
- URL 칸에 게시물 링크와 댓글(`/c/`) 링크가 함께 있으면 게시물 링크를 씁니다. `Campaign Name`이 빈 행은 건너뜁니다.
- 다른 방법으로 받지 못한 게시물의 URL은 thumbdownloader.com에 전달됩니다.
- **이 엑셀을 openpyxl로 다시 저장하면 셀 안 이미지가 사라집니다.**
- `Individual Module` 탭에서 `Thumbnail`만 다시 실행할 수 있습니다. 4단계 결과가 있어야 하며, 썸네일 결과가 이미 있으면 덮어쓰기를 허용해야 합니다.

수집 코드는 팀에서 배포한 썸네일 수집기(2026-12-16판)를 `thumbnail_collector/`에 복사한 것입니다. 위의 `/c/` 링크 처리(`campaign_profiles.py`)만 수정했습니다.

`buzz_volume_adaptor.py`는 위 1~4단계와 별도로 실행합니다. 1차·2차 등 여러 실행 결과를 통합하고 수동 정제까지 완료한 최종 Excel을 `output/Buzz_Volume` 폴더에 넣은 뒤 실행합니다.

```text
[5] buzz_volume_adaptor.py
    ├─ Daily 또는 Weekly 데이터 컷 설정
    ├─ 캠페인별 Query로 Sprinklr API 호출
    ├─ Buzz Volume 값 적재
    └─ output/Buzz_Volume/completed에 최종 결과 저장
```

정상 운영 시 1~4단계와 썸네일 단계는 Streamlit 화면의 `Full Pipeline` 탭으로 실행합니다(`run_pipeline.py`를 내부에서 호출). 개별 모듈 명령어는 특정 단계에서 오류가 발생했거나, 이미 만들어진 실행 차수 폴더에서 해당 단계만 다시 실행할 때 사용합니다.

### 반드시 확인해야 하는 운영 규칙

파이프라인을 실행하기 전에 다음 항목을 반드시 확인합니다.

1. **조회 종료 시각의 초는 반드시 `59`로 입력합니다.**
   - 예: `2026-07-27 16:30:59`
   - 종료 초를 `00`으로 입력하면 해당 종료 분의 데이터가 누락될 수 있습니다.

2. **개별 모듈을 다시 실행할 때는 `run_pipeline.py` 로그에 표시된 정확한 Output/Media 폴더를 사용합니다.**
   - 예: `output\260805_2차`
   - 예: `media_output\260805_2차`

3. **Buzz Volume 입력 파일은 날짜별 실행 폴더가 아니라 공용 폴더에 넣습니다.**
   - 입력: `output\Buzz_Volume`
   - 완료 결과: `output\Buzz_Volume\completed`

4. **중간에 끊긴 단계는 같은 명령으로 다시 실행하면 이어서 처리합니다.**
   - 1, 2a, 2b, 3, 4단계에 체크포인트가 있으며, 정상 완료되면 자동으로 삭제됩니다.
   - 저장 위치는 각 단계 결과 파일 옆의 숨김 파일(`.xxx.checkpoint.json` 등)입니다. 입력이 바뀌었을 때의 처리는 단계마다 다르며 위 "중간에 끊겼을 때" 장을 따릅니다.
   - 저장 단위: 1단계는 위젯 하나가 끝날 때마다, 2a/2b는 3분마다, 3단계는 단계 종료 시점과 다운로드 중 3분마다(TikTok·gallery-dl 단계는 단계 종료 시점만), 4단계는 성공한 Gemini 결과를 3분마다 저장합니다. 4단계는 성공한 행을 다시 호출하지 않고 실패한 행만 재시도합니다.

## 2. 전체 Workflow

```text
사용자 입력
├─ 조회 시작 시각: YYYY-MM-DD HH:MM:SS
└─ 조회 종료 시각: YYYY-MM-DD HH:MM:SS
        │
        ▼
run_pipeline.py
        │
        ├─ 종료 시각에서 YYMMDD 자동 생성
        ├─ 실행 차수별 output/media_output 폴더 확정
        └─ output/Buzz_Volume 및 completed 폴더 생성·확인
        │
        ▼
[1] sprinklr_export_excel.py
        │
        ├─ Sprinklr API 호출
        ├─ 원문 및 전략법인 데이터 조회
        ├─ 게시물 URL, 본문, 플랫폼, 미디어 URL 정리
        ├─ 게시 계정명, Screen Name, 위치, Bio, Website, 인증 정보, 팔로워 수 정리
        └─ Raw Excel 생성
        │
        ▼
[2a] raw_to_processed.py
        │
        ├─ 필요한 컬럼 선택 및 정리
        ├─ 데이터 형식 표준화
        ├─ 분석 대상 행 생성
        └─ Processed Excel 생성
        │
        ▼
[2b] consumer_reaction_url.py — 3단계와 동시 실행
        │
        ├─ 게시물별 소비자 댓글·답글 링크 조회
        └─ Processed Excel의 URL 컬럼 갱신
        │
        ▼
[3] media_extractor.py
        │
        ├─ 플랫폼별 미디어 추출 전략 적용
        ├─ 이미지 및 영상 다운로드
        ├─ 게시물과 로컬 미디어 파일 연결
        └─ Media Result Excel 생성
        │
        ▼
[4] llm_analysis_pipeline.py
        │
        ├─ 분석용 Input Set 생성
        ├─ Prompt 및 JSON Schema 로드
        ├─ 미디어와 게시물 정보를 LLM에 전달
        ├─ 게시자 유형·국가 판정 및 Country–Subsidiary 정확 매핑
        ├─ LLM 응답 검증 및 구조화
        └─ 분석 결과 저장
        │
        ▼
[썸네일] thumbnail_inserter.py
        │
        ├─ 게시물 대표 이미지 수집
        ├─ Campaign Image 셀 안에 삽입
        └─ ..._llm_completed_thumbnail.xlsx 생성
        │
        ▼
1차·2차 등 실행 결과 통합 및 사용자 최종 정제
        │
        ├─ Buzz Volume 이외 항목 완료
        └─ 지정 파일명으로 output/Buzz_Volume에 저장
        │
        ▼
[5] buzz_volume_adaptor.py — 별도 실행
        │
        ├─ 기준 날짜로 입력 파일명 자동 계산
        ├─ Daily 또는 Weekly 대상 행 선택
        ├─ 캠페인별 Query 병렬 API 호출
        ├─ Buzz Volume 적재
        └─ output/Buzz_Volume/completed에 결과 저장
```

1~4단계 중 앞 단계가 실패하면 `run_pipeline.py`는 즉시 중단됩니다. 마지막 썸네일 단계가 실패하면 중단하지 않고 경고를 남기며, 최종 결과는 이미지 없는 엑셀입니다. 이는 불완전하거나 이전에 생성된 파일을 후속 모듈이 잘못 처리하는 것을 방지하기 위한 동작입니다.

Buzz Volume 모듈은 1~4단계가 완료된 직후 자동 실행되지 않습니다. 여러 차수의 데이터를 통합하고 수동 정제한 최종 파일을 준비한 후 별도로 실행합니다.

## 3. 파이프라인 실행 방법

### 3.1 전체 파이프라인 실행 — 기본 권장 방식

> **주의:** 현재 `run_pipeline.py`는 단독 실행 파일이 아니라 Streamlit 화면이 불러 쓰는 모듈입니다. `python run_pipeline.py`로는 아무것도 실행되지 않습니다. 아래 Streamlit 화면으로 실행합니다. (누락건은 3.4절의 패키지 실행 명령을 사용합니다.)

프로젝트 루트에서 다음 명령어로 Streamlit 화면을 띄웁니다.

```powershell
uv run streamlit run streamlit_app.py
```

`pip`/가상환경 방식인 경우:

```powershell
python -m streamlit run streamlit_app.py
```

브라우저가 `http://localhost:8501`로 열리면 `Full Pipeline` 탭에서 다음 두 값을 한 번씩 입력합니다.

```text
조회 시작 시각: YYYY-MM-DD HH:MM:SS
조회 종료 시각: YYYY-MM-DD HH:MM:SS
```

> **중요:** 조회 종료 시각의 초는 반드시 `59`로 입력합니다.  
> 종료 초가 `00`이면 해당 종료 분에 생성된 데이터가 누락될 수 있습니다.

예시:

```text
조회 시작 시각: 2026-08-05 09:00:00
조회 종료 시각: 2026-08-05 12:00:59
```

후속 모듈에서 사용하는 작업 날짜는 종료 시각을 기준으로 자동 생성됩니다.

```text
2026-08-05 12:00:59 → 260805
```

`run_pipeline.py`는 파이프라인 전체에서 한 번만 실행 차수를 확정합니다. 같은 날짜의 실행이 반복되면 Output과 Media 폴더가 동일한 차수로 관리됩니다.

```text
첫 실행:
output\260805
media_output\260805

같은 날짜의 두 번째 실행을 시작한 이후:
output\260805_1차
media_output\260805_1차

새 실행:
output\260805_2차
media_output\260805_2차
```

실제 생성된 경로는 실행 로그의 다음 항목을 기준으로 확인합니다.

```text
실행 차수
Output 폴더
Media 폴더
```

### 3.2 개별 모듈 실행 — 오류 복구 및 단계별 재실행용

개별 실행 시에는 사용할 실행 차수의 디렉터리를 명령어에 직접 지정해야 합니다. 사용자는 폴더 이름을 추측하지 않고 `run_pipeline.py`가 출력한 실제 Output/Media 경로를 사용합니다.

아래 예시는 `260805_2차`를 다시 실행하는 경우입니다.

#### 1단계 단독 실행

```powershell
python -m data_collection.sprinklr_export_excel `
  --output-dir "output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_collection.sprinklr_export_excel `
  --output-dir "output\260805_2차"
```

실행 후 Sprinklr 조회 시작 시각과 종료 시각을 입력합니다.

#### 2단계 단독 실행

```powershell
python -m data_processing.raw_to_processed `
  --output-dir "output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_processing.raw_to_processed `
  --output-dir "output\260805_2차"
```

실행 후 작업 날짜를 `YYMMDD` 형식으로 입력합니다.

#### 2b단계(소비자 반응 링크) 단독 실행

2단계 결과인 Processed Excel의 URL 컬럼을 직접 갱신합니다.

```powershell
python -m data_collection.consumer_reaction_url `
  --output-dir "output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_collection.consumer_reaction_url `
  --output-dir "output\260805_2차"
```

실행 후 작업 날짜를 `YYMMDD` 형식으로 입력합니다.

#### 3단계 단독 실행

```powershell
python -m data_collection.media_extractor `
  --output-dir "output\260805_2차" `
  --media-dir "media_output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_collection.media_extractor `
  --output-dir "output\260805_2차" `
  --media-dir "media_output\260805_2차"
```

실행 후 작업 날짜를 `YYMMDD` 형식으로 입력합니다.

#### 4단계 단독 실행

```powershell
python -m data_processing.llm_analysis_pipeline `
  --output-dir "output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_processing.llm_analysis_pipeline `
  --output-dir "output\260805_2차"
```

실행 후 작업 날짜를 `YYMMDD` 형식으로 입력합니다.

#### 기존 결과를 의도적으로 다시 생성하는 경우

모듈이 기존 결과 파일을 보호하도록 구현된 경우 다음 옵션이 추가로 필요할 수 있습니다.

```powershell
# 1~3단계
\--overwrite

# 4단계
\--overwrite-results
```

예시:

```powershell
python -m data_collection.media_extractor `
  --output-dir "output\260805_2차" `
  --media-dir "media_output\260805_2차" `
  --overwrite
```

실행 옵션은 각 모듈의 도움말에서 확인할 수 있습니다.

```powershell
python -m data_collection.sprinklr_export_excel --help
python -m data_processing.raw_to_processed --help
python -m data_collection.media_extractor --help
python -m data_processing.llm_analysis_pipeline --help
```

개별 실행 시에도 반드시 앞 단계의 출력 파일이 정상인지 확인한 후 다음 단계를 실행합니다. 실패한 실행을 재개할 때는 새로운 차수 폴더를 만들지 않고, 실패했던 정확한 Output/Media 폴더를 재사용합니다.

### 3.3 Buzz Volume 별도 실행

`buzz_volume_adaptor.py`는 날짜별·차수별 Output 폴더를 직접 사용하지 않습니다. 여러 차수의 결과를 통합하고 수동 정제한 최종 Excel을 다음 위치에 넣습니다.

```text
output\Buzz_Volume\\
{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx
```

예시:

```text
output\Buzz_Volume\\
260805_SLCC_SOV_Local Campaign Tracking_8월_v01.xlsx
```

그다음 프로젝트 루트에서 실행합니다.

```powershell
python -m buzz_volume.buzz_volume_adaptor
```

`uv` 환경:

```powershell
uv run python -m buzz_volume.buzz_volume_adaptor
```

실행 시 다음 값을 입력합니다.

```text
데이터 컷 유형: daily 또는 weekly
기준 날짜: YYYY-MM-DD
```

예시:

```text
데이터 컷 유형: daily
기준 날짜: 2026-08-05
```

모듈은 기준 날짜를 이용해 입력 파일명을 자동으로 계산하므로 파일 경로나 파일명을 명령어로 지정하지 않습니다.

결과는 다음 위치에 저장됩니다.

```text
output\Buzz_Volume\completed\\
{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_mentions_updated.xlsx
```

### 3.4 누락건 별도 처리

기존 1~4단계 파이프라인 실행 이후 누락된 캠페인 건을 별도로 처리해야 하는 경우, `missing_cases` 패키지의 별도 파이프라인을 실행합니다.

누락건은 다음 순서로 처리합니다.

#### Step 1. 누락건 수기 검수 및 Query 준비

누락된 캠페인 건을 수기로 검수한 뒤, 처리 대상 Query들을 `OR` 조건으로 하나의 Query로 연결합니다.

예시:

```text
Query_A OR Query_B OR Query_C
```

연결한 Query를 프로젝트 루트의 다음 payload 파일에 반영합니다.

```text
sprinklr_payloads\payload_6_1_missing_cases.json
```

해당 JSON 파일의 `filters` 내부에서 누락건 조회에 사용하는 Query 필터의 `values` 값을 위에서 연결한 Query로 업데이트합니다.

```text
누락건 수기 검수
    ↓
대상 Query 확인
    ↓
Query들을 OR로 연결
    ↓
sprinklr_payloads\payload_6_1_missing_cases.json
    ↓
filters의 values 값을 연결된 Query로 업데이트
```

누락건 실행 전에는 반드시 `payload_6_1_missing_cases.json`에 이번 실행 대상 Query가 정확히 반영되었는지 확인합니다.

#### Step 2. 프로젝트 루트에서 누락 파이프라인 실행

Streamlit의 `Missing Cases` 탭에서도 실행할 수 있습니다.

- 조회 기간의 기본값은 한국시간 기준 직전 주 월요일 00:00부터 일요일 23:59까지입니다. `config.yaml`의 `sprinklr` 기간과 무관합니다.
- 같은 작업 날짜의 결과가 이미 있으면 실행이 중단됩니다. 다시 만들려면 `기존 결과가 있으면 덮어쓰기 허용`을 선택합니다. Sprinklr 재조회와 Gemini 전체 행 재호출이 발생합니다.

명령어로 실행하는 방법은 다음과 같습니다. 덮어쓰려면 끝에 `--overwrite`를 붙입니다.

```powershell
python -m missing_cases.run_pipeline
```

`uv`를 사용하는 경우

```powershell
uv run python -m missing_cases.run_pipeline
```

누락건 처리 순서를 요약하면 다음과 같습니다.

```text
[1] 누락건 수기 검수
        ↓
[2] 대상 Query들을 OR로 연결
        ↓
[3] sprinklr_payloads\payload_6_1_missing_cases.json
    filters의 values 업데이트
        ↓
[4] 프로젝트 루트에서 python -m missing_cases.run_pipeline 실행
```

### 3.5 클라우드 주간 배치

로컬 수동 실행은 Streamlit을 사용합니다. 클라우드에서는 `Dockerfile.cloud`를 빌드해 `python -m pipeline_management.weekly_batch`를 실행합니다. 이미지에는 배치 의존성을 설치하고 Streamlit은 제외합니다.

- 기본 조회 기간은 한국시간 기준 지난주 월요일 00:00:00부터 일요일 23:59:59까지입니다. 수동 실행에서 `--start`와 `--end`를 함께 지정할 수 있습니다.
- 버킷 경로는 한국시간 기준 `weekly/<시작일T시분초>--<종료일T시분초>/`입니다. 예를 들어 `weekly/2026-12-07T000000--2026-12-13T235959/`에 같은 조회 기간의 차수를 순서대로 저장합니다. 기존 조회 규칙에 따라 시작 초는 `00`, 종료 초는 `59`로 정규화합니다. 정규화한 시작·종료 시각 중 하나라도 다르면 별도 경로에서 1차부터 시작합니다.
- 예약은 Cloud Scheduler 두 개(`Asia/Seoul`)로 설정합니다. 월요일 01:00(`0 1 * * 1`)에 `--collect-only`로 수집해 GCS에 저장하고, 10:00(`0 10 * * 1`)에 `--deliver`로 마지막 성공 차수를 Slack DM으로 발송합니다. 성공한 차수가 없으면 그 사실을 알립니다. 옵션 없이 실행하면 수집 후 바로 발송합니다. `SLACK_RECIPIENT_ID`에 멤버 ID를 쉼표로 여러 개 넣으면 각자 DM으로 받습니다. `gcloud`로 설정할 때는 쉼표가 변수 구분자이므로 `--update-env-vars "^;^SLACK_RECIPIENT_ID=U111,U222"`처럼 구분자를 바꿉니다.
- `.env.example`의 환경변수를 Cloud Run Job에 설정합니다. `run_status`의 실행 상태 시트에 단계별 상태, 시도 횟수, 결과 건수, 시작·종료·소요 시간과 확인 사항을 기록합니다. 실패한 시도가 있으면 `재시도 기록` 표에 시도, 단계, 시작 시각, 실패 유형과 사유를 남깁니다. Cloud Run 자체의 실행 실패는 별도 모니터링에서 확인합니다.
- 실행이 중간에 죽으면 Cloud Run이 다시 시작하고, 같은 차수에서 끝난 단계를 건너뛴 뒤 남은 단계를 중간 저장 지점부터 이어서 실행합니다. 재시도 횟수와 시도당 제한 시간은 `config.yaml`의 `cloud.max_retries`(2회, 총 3번)와 `cloud.task_timeout_seconds`(7200초)입니다. 중간 시도의 실패는 로그와 시도 이력만 남기고, 마지막 시도까지 실패하면 상태 Excel을 저장하고 발송합니다(`--collect-only`는 저장만 합니다). 10:00에 성공한 차수가 없으면 "수집 결과 없음" 알림에 가장 최근 차수의 `run_status`를 첨부합니다.
- 차수 폴더의 구조는 다음과 같습니다. 같은 파일은 한 번만 저장하며, 다음 단계는 앞 단계 폴더에서 가져옵니다.

  ```text
  weekly/<조회 기간>/runs/01/
  ├─ status.json       단계별 완료 기록, 시도 이력
  ├─ 1_sprinklr/       각 단계의 결과와 중간 저장(checkpoint.tar)
  ├─ 2_raw/
  ├─ 3_reaction/
  ├─ 4_media/          내려받은 미디어 포함
  ├─ 5_llm/
  ├─ 6_thumbnail/      대표 이미지를 넣은 Excel
  ├─ report/           이미지 없는 최종 Excel, run_status Excel
  └─ delivery-*.json   Slack 발송 기록
  ```

- Slack으로는 썸네일 Excel을 보냅니다. 썸네일 단계가 실패했으면 이미지 없는 Excel을 경고와 함께 보냅니다.
- `YOUTUBE_DATA_API_KEY`가 없어도 실행은 계속하며, 로그·상태 표·Slack 요약에 YouTube 댓글 링크가 빠졌다는 경고를 표시합니다.
- Slack이 분명히 거절한 발송은 다시 보낼 수 있고, 전달 여부가 불확실한 실패는 중복 발송을 막기 위해 차단합니다.
- Slack 전송만 다시 시도할 때는 같은 조회 기간에 `--resend-run <차수>`를 사용합니다. 기록된 DM 스레드와 버킷의 산출물을 재사용합니다.
- 성공하지 못한 차수를 손으로 이어서 실행할 때는 `--resume-run <차수>`를 사용합니다. 남은 단계를 끝까지 실행하고 발송하며, `--collect-only`를 함께 주면 저장만 합니다. 반드시 Cloud Run Job에서 실행합니다(`gcloud run jobs execute slcc-local-campaign-weekly --project slcc-buzz-agent-dev --region us-central1 --args="--resume-run,<차수>"`). 내 PC에서 실행하면 저장된 미디어 경로가 맞지 않아 미디어가 있는 게시물의 LLM 분석이 빠진 결과가 성공으로 처리될 수 있습니다. 이미 성공한 차수에는 쓸 수 없으며, 다시 돌리려면 새 차수로 처음부터 실행합니다. 기존 기간을 지정할 때는 `--start "2026-12-07 00:00:00" --end "2026-12-13 23:59:59"`처럼 날짜와 시간 사이에 공백을 사용합니다.
- `status.json`이 없는 이전 구조의 차수는 재개하거나 재발송할 수 없습니다. 새 코드는 그 주 발송이 끝난 뒤에 배포합니다.
- 코드만 다시 배포할 때는 커밋한 뒤 Git Bash에서 `bash scripts/update_cloud_run.sh`를 실행합니다. 커밋된 코드로 이미지를 빌드해 Job의 이미지를 교체하고 `config.yaml`의 재시도 횟수와 제한 시간을 적용합니다. `--dry-run`으로 대상을 먼저 확인할 수 있습니다. GitHub에 push하거나 PR을 병합한 것만으로는 배포되지 않으므로 이 스크립트를 실행해야 합니다. 배포가 끝나면 직전 이미지로 되돌리는 명령이 출력됩니다.

## 4. 시스템 요구사항

### 4.1 운영체제

현재 프로젝트는 다음 환경을 기준으로 작성되었습니다.

```text
Operating System: Windows
Shell: PowerShell
```

macOS 및 Linux 환경에서의 실행은 별도 검증이 필요합니다.

### 4.2 필수 프로그램

다음 프로그램이 설치되어 있어야 합니다.

* Python
* uv — 선택 사항
* Google Cloud SDK(gcloud CLI) — 클라우드 배포와 Job 수동 실행에만 필요. 로컬 실행에는 불필요
* gallery-dl — `requirements.txt`를 통해 설치
* Git 또는 프로젝트 파일을 전달받을 수 있는 환경

설치 여부는 PowerShell에서 다음 명령어로 확인할 수 있습니다.

```powershell
python --version
uv --version
gcloud --version
gallery-dl --version
```

#### 필요한 Python 버전

```text
Python 3.14 이상
```

`pyproject.toml`의 `requires-python`과 Cloud Run 이미지 기준입니다.

---

## 5. 프로젝트 폴더 구조

아래는 현재 권장 프로젝트 구조입니다.

```text
Local_Campaign_Automation
│
├─ pipeline_management/  # Pipeline service, run paths, checkpoints, rate limiter, weekly cloud batch
├─ data_collection/      # Sprinklr, comments, reaction URLs, media
├─ data_processing/      # Raw data processing, transformation, LLM analysis
├─ buzz_volume/
├─ bigquery_upload/
├─ missing_cases/        # Missing-case modules and response samples
├─ flagging/             # Sprinklr 원본 수기 검수 보조
├─ thumbnail_collector/  # 썸네일 수집·삽입 (팀 배포본 복사)
├─ tests/
├─ scripts/              # Cloud Run Job 배포 스크립트
├─ Dockerfile.cloud      # 클라우드 배치 이미지
├─ logs/
├─ streamlit_app.py
├─ run_pipeline.py
├─ sprinklr_payloads/
│  └─ buzz_volume_base_payload.json
|  └─ payload_{}.json              # 필요한 sprinklr dashboard widget에서 다운로드한 payload 
│
├─ prompts/
│  ├─ user_prompt.txt
│  └─ response_schema.json
│
├─ config.yaml
│
├─ output/
│  ├─ YYMMDD/                      # 해당 날짜의 첫 실행 폴더
│  │  ├─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx
│  │  ├─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_formatted.xlsx
│  │  ├─ {YYMMDD}_campaign_media_result.xlsx
│  │  ├─ {YYMMDD}_campaign_media_result_llm_result.xlsx
│  │  ├─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_formatted_llm_completed.xlsx
│  │  ├─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_formatted_llm_completed_thumbnail.xlsx
│  │  └─ thumbnail_work/            # 썸네일 수집 작업 파일
│  │
│  ├─ YYMMDD_1차/                  # 같은 날짜에 추가 실행 시 기존 첫 실행 폴더
│  ├─ YYMMDD_2차/                  # 같은 날짜의 두 번째 실행 폴더
│  ├─ YYMMDD_3차/
│  │
│  └─ Buzz_Volume/                 # 차수와 독립적인 공용 Buzz Volume 작업 폴더
│     ├─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx
│     ├─ completed/
│     │  └─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_mentions_updated.xlsx
│     └─ artifacts/
│        ├─ failed_results/
│        └─ response_samples/
│
├─ media_output/
│  ├─ YYMMDD/
│  │  ├─ Raw Data_원문/
│  │  └─ Raw Data_전략법인/
│  ├─ YYMMDD_1차/
│  └─ YYMMDD_2차/
│
├─ logs/
├─ .env
├─ requirements.txt
├─ pyproject.toml                  # uv 프로젝트를 사용할 경우
├─ uv.lock                         # uv 프로젝트를 사용할 경우
└─ README.md
```

`YYMMDD`는 실행 대상 날짜를 의미합니다. 예를 들어 `2026-08-05`는 `260805`입니다.

같은 날짜에 파이프라인을 여러 번 실행하면 Output과 Media가 같은 실행 차수를 사용합니다.

```text
output\260805_2차
media_output\260805_2차
```

`output\Buzz_Volume`은 날짜별 실행 차수 폴더가 아닙니다. 1차·2차 등 여러 결과를 합치고 최종 정제한 파일을 사용자가 직접 넣는 공용 작업 폴더입니다.

## 6. 최초 1회 환경 설정

### 6.1 프로젝트 폴더로 이동

PowerShell에서 프로젝트가 저장된 폴더로 이동합니다.

```powershell
cd "C:\프로젝트가_저장된_경로"
```

예시:

```powershell
cd "C:\Users\사용자명\Desktop\Local_Campaign_Automation"
```

명령어를 실행하기 전에 현재 PowerShell 위치가 프로젝트 루트인지 확인합니다.

```powershell
pwd
```

### 6.2 Python 가상환경 생성 및 라이브러리 설치

배포받은 사용자는 아래 두 방법 중 하나를 선택합니다. `pip` 방식이 가장 보편적이며, `uv`는 선택 사항입니다.

#### 방법 A. Python + pip 사용 — 기본 권장

가상환경 생성:

```powershell
python -m venv .venv
```

가상환경 활성화:

```powershell
.\.venv\Scripts\Activate.ps1
```

필요한 패키지 일괄 설치:

```powershell
python -m pip install -r requirements.txt
```

`No module named pip` 오류가 발생하면:

```powershell
python -m ensurepip --upgrade
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

#### 방법 B. uv 사용 — 선택 사항

가상환경 생성:

```powershell
uv venv
```

`requirements.txt` 설치:

```powershell
uv pip install -r requirements.txt
```

가상환경을 활성화하지 않고 실행하려면:

```powershell
uv run streamlit run streamlit_app.py
```

### 6.3 requirements.txt

`requirements.txt`는 프로젝트 루트, 즉 `run_pipeline.py`와 같은 위치에 둡니다.

현재 파이프라인의 주요 외부 패키지는 다음과 같습니다.

```text
pandas
requests
openpyxl
python-dotenv
google-genai
gallery-dl
yt-dlp
playwright
pillow
streamlit
google-cloud-bigquery
pyyaml
google-cloud-storage
slack-sdk
XlsxWriter
pywin32   # Windows 전용
```

Python 기본 라이브러리인 `pathlib`, `datetime`, `json`, `subprocess`, `sys`, `re`, `os` 등은 `requirements.txt`에 작성하지 않습니다.

### 6.4 Gemini API 키

일반 실행과 누락건 LLM 분석은 기본적으로 `GEMINI_API_KEY`로 인증합니다. 배포 시에는 같은 이름으로 Secret Manager 값을 주입합니다. 버킷 접근에는 Cloud Run Job의 서비스 계정 권한을 사용합니다.

아래 환경변수를 설정하면 API 키 대신 Vertex AI를 사용합니다. 플래깅, LLM 분석, 누락건 분석에 모두 적용됩니다. Vertex AI 호출이 실패해도 API 키 방식으로 자동 전환하지 않습니다.

| 환경변수 | 값 |
|---|---|
| `GOOGLE_GENAI_USE_ENTERPRISE` | `true`면 Vertex AI 사용 |
| `GOOGLE_CLOUD_PROJECT` | 호출 비용이 청구되는 GCP 프로젝트 ID (필수) |
| `GOOGLE_CLOUD_LOCATION` | 모델 위치 (기본값 `global`) |

실행 계정에는 `roles/aiplatform.user` 권한이 필요합니다. Cloud Run Job은 서비스 계정 `local-campaign-weekly`를 사용하고, 내 PC에서는 `gcloud auth application-default login`으로 로그인한 계정을 사용합니다. Streamlit 화면은 Vertex AI를 쓰는 경우에도 `GEMINI_API_KEY` 설정을 요구합니다.

`scripts/update_cloud_run.sh`는 환경변수를 바꾸지 않으므로 Job에는 따로 설정합니다. 되돌릴 때는 `--remove-env-vars GOOGLE_GENAI_USE_ENTERPRISE`를 사용합니다.

```bash
gcloud run jobs update slcc-local-campaign-weekly \
  --project slcc-buzz-agent-dev --region us-central1 \
  --update-env-vars GOOGLE_GENAI_USE_ENTERPRISE=true,GOOGLE_CLOUD_PROJECT=slcc-buzz-agent-dev,GOOGLE_CLOUD_LOCATION=global
```

YouTube 댓글 수집은 로컬과 Cloud Run에서 모두 YouTube Data API v3를 사용합니다. 로컬은 프로젝트 루트 `.env`에 `YOUTUBE_DATA_API_KEY`를 설정하고, Cloud Run은 같은 환경 변수 이름으로 Secret Manager 값을 주입합니다. API가 반환한 최상위 댓글 최대 50개 중 영상 게시자와 채널 ID가 다른 첫 댓글의 링크를 저장합니다.

---

## 7. 환경변수 및 설정값

공용 설정은 `config.yaml`에서 관리합니다. 국가·법인 매핑, 플래깅 규칙, 타이밍 CSV 설정도 같은 파일에 있습니다.

```yaml
gemini:
  model: gemini-4-hydrogen

sprinklr:
  start_datetime: null
  end_datetime: null

cloud:
  max_retries: 2
  task_timeout_seconds: 7200
```

- 모델 선택 우선순위는 CLI의 `--model`, 환경변수 또는 `.env`의 `GEMINI_MODEL`, YAML의 `gemini.model` 순서입니다.
- `cloud` 값은 주간 배치와 배포 스크립트가 함께 사용합니다. 바꾼 뒤에는 다시 배포해야 Job에 적용됩니다.
- Sprinklr 기간은 한국시간 기준입니다. 두 값을 `null`로 두면 기존 방식으로 날짜를 입력합니다. 기간을 설정하면 Streamlit의 기본값이 되며, 직접 실행에서는 날짜 입력란을 비워 사용할 수 있습니다. 직접 입력한 날짜가 우선합니다. Streamlit은 시작 분의 00초와 종료 분의 59초를 사용합니다.
- 일반 수집과 누락건 수집은 실행 날짜를 API 요청을 만들 때 적용합니다. 조회 날짜가 바뀌어도 원본 payload JSON의 날짜는 바뀌지 않습니다.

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

# 클라우드 주간 배치에서만 사용
CAMPAIGN_RESULT_BUCKET=
SLACK_BOT_TOKEN=
SLACK_RECIPIENT_ID=
```

`.env.example`을 복사해 사용할 수 있습니다.

### 7.1 보안 주의사항

다음 파일과 정보는 Git, 메일 또는 메신저를 통해 공유하지 않습니다.

* `.env`
* Sprinklr API Key
* Sprinklr Access Token
* Google Cloud 서비스 계정 JSON Key
* 고객 데이터가 포함된 Excel
* 다운로드된 고객 캠페인 미디어
* 인증 토큰이 포함된 로그

권장 `.gitignore` 예시는 다음과 같습니다.

```gitignore
# Environment variables / secrets
.env
.env.*
!.env.example

# Browser profiles / local session data
.fb_browser_profile/
.tiktok_browser_profile/
.tiktok_edge_profile/

# Python
.venv/
venv/
__pycache__/
*.pyc
*.pyo

# Generated outputs
logs/
output/
media_output/

# Credentials
service-account*.json
credentials*.json

# IDE / OS
.vscode/
.idea/
.DS_Store
Thumbs.db
```

JSON Schema 가 제외되지 않도록 `*.json` 전체를 `.gitignore`에 등록하지 않는 것을 권장합니다. 따라서 `prompts/response_schema.json`처럼 프로젝트 실행에 필요한 JSON 파일은 Git에서 관리할 수 있습니다.

---

## 8. 실행 전 공통 확인사항

각 모듈을 실행하기 전에 다음 사항을 확인합니다.

* PowerShell의 현재 위치가 프로젝트 루트인지 확인
* Python 환경이 정상적으로 구성되어 있는지 확인
* `requirements.txt`의 패키지가 설치되어 있는지 확인
* 1절의 필수 운영 규칙을 완료했는지 확인
* 실행 대상 날짜가 올바른지 확인
* 입력 Excel 파일이 지정된 경로에 존재하는지 확인
* Prompt, JSON Schema 및 `config.yaml` 파일이 존재하는지 확인
* Gemini API 키가 설정돼 있는지 확인
* 기존 결과 파일이 있는 경우 덮어쓰기 여부 확인

---

## 9. 모듈별 실행 방법

### 9.1 `sprinklr_export_excel.py`

#### 목적

Sprinklr API를 호출하여 Local Campaign Raw 데이터를 조회하고 Raw Excel 파일로 저장합니다.

#### 주요 역할

* Sprinklr Reporting API 호출
* 원문 데이터 조회
* 전략법인 데이터 조회
* 게시물 본문 추출
* 게시물 URL 추출
* 생성 시간 추출
* 플랫폼 정보 추출
* 작성자와 Sender Profile의 Screen Name, 팔로워 수, 위치, Bio, Website, 인증 정보 및 Profile Tags 추출
* 미디어 URL 및 미디어 타입 추출
* Raw Excel 생성

#### 주요 출력 시트

```text
Raw Data_원문
Raw Data_전략법인
```

각 시트에서 사용되는 주요 컬럼은 다음과 같습니다.

```text
Conversation Stream
Campaign ID
Profile URL
User Name
Permalink
Created Time
snType column 
Media Type
Media URL
source_widget 
data_cut_start
data_cut_end 
extracted_at
Sender Profile Available
Sender Screen Name
Sender Follower Count
Sender Location
Sender Detailed Location
Sender Bio
Sender Website
Sender Verified
Sender Verified Type
Sender Profile Tags
```

`Sender SN ID`와 `Sender Universal Profile ID`는 현재 캠페인 분석 및 Country–Subsidiary 판정에 사용하지 않으므로 Raw Excel 추출 대상에서 제외합니다.

`Raw Data_전략법인` 시트에는 다음 컬럼이 추가로 포함될 수 있습니다.

```text
Author Screen Name
```

#### 실행 전 설정

입력 형식과 전체 실행 방법은 **3.1절**을 따릅니다. 조회 종료 시각의 초는 반드시 `59`로 입력합니다.

```text
예: 2026-07-24 18:00:59
```

#### 개별 실행 명령어 — 1단계 오류 복구용

사용할 실행 차수의 Output 폴더를 명시합니다.

```powershell
python -m data_collection.sprinklr_export_excel `
  --output-dir "output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_collection.sprinklr_export_excel `
  --output-dir "output\260805_2차"
```

#### 출력 결과

출력 구조:

```text
output/
└─ YYMMDD 또는 YYMMDD_N차/
   └─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx
```

#### 정상 실행 확인

모듈별 결과 검증 항목은 **15절 실행 완료 후 검증 체크리스트**를 확인합니다.

#### 주의사항

* Sprinklr Access Token이 만료된 경우 API 호출이 실패할 수 있습니다.
* 조회 기간이 너무 길면 API 응답 시간이 길어질 수 있습니다.
* Sprinklr 응답 구조가 변경되면 일부 컬럼이 비어 있을 수 있습니다.
* API 응답의 일부 미디어 URL은 일정 시간이 지나면 만료될 수 있습니다.

---

### 9.2 `raw_to_processed.py`

#### 목적

Sprinklr에서 생성된 Raw Excel을 읽고, 최종 Local Campaign 정리본에 필요한 컬럼 생성 및 1차 정제 후 데이터를 기입합니다.

#### 주요 역할

* Raw Excel 파일 읽기
* 필요한 Sheet 및 컬럼 검증
* 컬럼명 및 값 정규화
* Raw Data 기반으로 데이터 정제 (Hashtags, URL, Query 컬럼 생성)
* 불필요하거나 유효하지 않은 행 제외
* {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx에 새로운 Sheet (로컬 캠페인 리스트_QHB8) 생성 

#### 주요 입력

이전 단계에서 생성된 Raw Excel입니다.

```text
sprinklr_export_excel.py 결과 Excel:
{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx
```

#### 주요 출력 컬럼

```text
#
Campaign Date 
Campaign Image
Subsidiary (Country) / Influencer (Subsidiary)
Campaign Name
Product
CXP Product Feature 
Description
Buzz Volume
Channel
Giveaway 
Influencer 
HTR/DE
Conv.Card
Hashtags
URL
비고
Query 
```

이 단계에서 자동으로 값이 채워지는 컬럼은 다음과 같습니다.

```
#
Campaign Date
Channel
Influencer
Hashtags
URL
Query
```

#### 개별 실행 명령어 — 2단계 오류 복구용

사용할 실행 차수의 Output 폴더를 명시합니다.

```powershell
python -m data_processing.raw_to_processed `
  --output-dir "output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_processing.raw_to_processed `
  --output-dir "output\260805_2차"
```

#### 출력 결과

출력 구조:

```text
output/
└─ YYMMDD 또는 YYMMDD_N차/
   └─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_formatted.xlsx
```

#### 정상 실행 확인

모듈별 결과 검증 항목은 **15절 실행 완료 후 검증 체크리스트**를 확인합니다.

#### 주의사항

* Excel 시트명은 코드에서 사용하는 이름과 정확히 일치해야 합니다.
* 필수 컬럼의 공백이나 오탈자로 인해 실행이 실패할 수 있습니다.
* 이 단계에서 생성된 결과 파일은 다음 단계에서 직접 사용되므로 파일명을 임의로 변경하지 않는 것을 권장합니다.

---

### 9.2b `consumer_reaction_url.py`

#### 목적

2a단계가 만든 Processed Excel의 `로컬 캠페인 리스트_QHB8` 시트를 읽고, 게시물별 소비자 댓글·답글 링크를 찾아 URL 컬럼을 `게시물 URL` + 줄바꿈 + `댓글 URL` 형식으로 갱신합니다. 다른 컬럼은 바꾸지 않습니다.

#### 플랫폼별 조회 방법

| 플랫폼 | 조회 방법 |
|---|---|
| YouTube | YouTube Data API v3 (`YOUTUBE_DATA_API_KEY`) |
| Instagram | `yt-dlp` |
| X | Sprinklr API |
| Facebook | 로그인한 Edge 프로필(`.fb_browser_profile`) |
| TikTok | Sprinklr Listening API |

실행 명령은 **3.2절**을 따릅니다. 3분마다 중간 저장하며, 다시 실행하면 이어서 처리합니다.

---

### 9.3 `media_extractor.py`

#### 목적

Raw Excel에 저장된 게시물 URL과 미디어 정보를 이용하여 게시물별 이미지 및 영상 파일을 로컬 환경에 저장합니다.

#### 주요 역할

* Raw Excel 읽기
* 분석 대상 게시물 구조화
* 플랫폼 식별
* 미디어 타입 식별
* 미디어 URL 정규화
* 플랫폼별 추출 전략 선택
* 이미지 및 영상 다운로드
* 게시물과 로컬 파일 연결
* 다운로드 결과 및 실패 사유 기록

#### 지원 대상 플랫폼

현재 대상 플랫폼은 다음과 같습니다.

| 플랫폼       | 주요 처리 방식                             | 주요 제한사항                 |
| --------- | ------------------------------------ | ----------------------- |
| YouTube   | 게시물 URL 유지 또는 분석 단계 직접 전달            | 삭제·비공개 영상 처리 불가         |
| Instagram | Sprinklr Media URL 또는 Child Media 사용 | Media URL 만료 가능 (특히 Reels)         |
| Twitter/X | Media URL 또는 `gallery-dl` 사용         | 게시물 상태와 접근 권한에 따라 실패 가능 |
| Facebook  | 공개 게시물 및 Media URL 기반                | URL 구조와 권한에 따라 실패 가능    |

#### Twitter/X 처리 원칙

Twitter/X 게시물에서 기존 Media URL만으로 파일을 확보할 수 없는 경우 `gallery-dl`을 사용합니다.

설치 확인:

```powershell
gallery-dl --version
```

수동 테스트:

```powershell
gallery-dl -v "게시물_URL"
```

#### 미디어 저장 폴더 규칙

최상위 폴더는 사용자가 입력한 날짜로 생성됩니다.

예시:

```text
media_output/
└─ 260724/
```

날짜 폴더 내부에 원본 Sheet 이름을 기준으로 하위 폴더가 생성됩니다.

```text
media_output/
└─ 260724/
   ├─ Raw Data_원문/
   └─ Raw Data_전략법인/
```

#### 파일명 규칙

기본 파일명은 다음 형식을 사용합니다.

```text
{source_sheet_name}_{raw_row_number}.{extension}
```

예시:

```text
Raw Data_원문_15.mp4
Raw Data_전략법인_32.jpg
```

한 게시물에서 여러 개의 미디어가 추출되는 경우 첫 번째 미디어에는 별도의 번호를 붙이지 않고, 두 번째 미디어부터 `_02`, `_03` 순서로 번호를 붙입니다.

파일명 규칙:

```text
첫 번째 미디어:
{source_sheet_name}_{raw_row_number}.{extension}

두 번째 이후 미디어:
{source_sheet_name}_{raw_row_number}_{media_index_two_digit}.{extension}
```

예시:

```text
Raw Data_원문_15.jpg
Raw Data_원문_15_02.jpg
Raw Data_원문_15_03.mp4
```

#### 개별 실행 명령어 — 3단계 오류 복구용

Output과 Media에 동일한 실행 차수를 명시합니다.

```powershell
python -m data_collection.media_extractor `
  --output-dir "output\260805_2차" `
  --media-dir "media_output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_collection.media_extractor `
  --output-dir "output\260805_2차" `
  --media-dir "media_output\260805_2차"
```

#### 출력 결과

```text
media_output/
└─ YYMMDD 또는 YYMMDD_N차/
   ├─ Raw Data_원문/
   │  ├─ Raw Data_원문_행번호.jpg
   │  └─ Raw Data_원문_행번호.mp4
   │
   └─ Raw Data_전략법인/
      ├─ Raw Data_전략법인_행번호.jpg
      └─ Raw Data_전략법인_행번호.mp4
```

추출된 미디어와 결과 Excel은 명령어로 지정한 동일 실행 차수의 `media` 및 `output` 폴더에 생성됩니다.

파일 이름:

```text
{YYMMDD}_campaign_media_result.xlsx
```

#### 정상 실행 확인

모듈별 결과 검증 항목은 **15절 실행 완료 후 검증 체크리스트**를 확인합니다.

#### 주의사항

플랫폼별 접근 제한과 URL 만료 이슈는 **13절 플랫폼별 알려진 제한사항**을 참고합니다.

* 다운로드된 파일이 존재하더라도 실제 이미지 또는 영상 파일이 손상되었을 수 있습니다.
* 파일 크기가 지나치게 작은 경우 오류 응답이 파일로 저장된 것은 아닌지 확인해야 합니다.
* 같은 날짜와 같은 행 번호로 다시 실행할 경우 기존 파일이 덮어써질 수 있으므로 재실행 전에 기존 파일 처리 정책을 확인합니다.

---

### 9.4 `llm_analysis_pipeline.py`

#### 목적

Processed Excel과 로컬 미디어 파일을 연결하고, 사전에 정의된 Prompt 및 JSON Schema와 함께 LLM에 전달하여 구조화된 캠페인 분석 결과를 생성합니다 (Processed Excel에 비어있던 컬럼들이 다수 채워집니다).

#### 주요 역할

* Processed Excel 읽기
* 게시물별 LLM Input Set 생성
* 게시물과 미디어 파일 연결
* Prompt 파일 읽기
* JSON Schema 파일 읽기
* Gemini API 호출
* 응답 JSON 파싱
* 결과 Schema 검증
* 성공 및 실패 결과 정리
* 최종 분석 결과 저장

#### LLM Input Set 구조

```text
campaign_id
source_sheet_name
raw_row_number
platform
conversation_stream
profile_name
profile_url
sender_profile_available
sender_screen_name
sender_follower_count
sender_location
sender_detailed_location
sender_bio
sender_website
sender_verified
sender_verified_type
sender_profile_tags
original_post_url
media_paths
```

`sender_follower_count`는 **현재 게시 플랫폼에서 게시물을 업로드한 계정의 팔로워 수**입니다. 콘텐츠에 등장하는 배우나 인플루언서의 팔로워 수로 자동 사용하지 않습니다.

`sender_sn_id`와 `sender_universal_profile_id`는 LLM Input Set 및 Gemini 입력에서 제거합니다.

각 게시물의 미디어는 다음 조합을 기준으로 연결됩니다.

```text
campaign_id + source_sheet_name + raw_row_number
```

#### Prompt 파일

Prompt 경로:

```text
prompts/user_prompt.txt
```

#### JSON Schema 파일

Schema 경로:

```text
prompts/response_schema.json
```

LLM은 다음 9개 필드를 반환합니다.

```text
Campaign Name
Product
CXP Product Feature
Description
Publisher Type
Publisher Country
Publisher Classification Reason
Publisher Classification Confidence
Requires Manual Review
```

#### 게시자 및 Subsidiary 확정 규칙

게시자 유형은 콘텐츠에 등장하는 인물이 아니라 **게시물을 업로드한 계정**을 기준으로 판단합니다.

```text
SamsungGulf 계정
→ Publisher Type: OWNED
→ Publisher Country: Dubai
→ Subsidiary: SGE
→ URL 헤더: [당사 게시글]
→ Influencer: No

Samsung Korea / SamsungKorea / Samsung Korea 삼성전자 계정
→ Publisher Type: OWNED
→ Publisher Country: Korea
→ Subsidiary: KOREA
→ URL 헤더: [당사 게시글]
→ Influencer: No
```

Country–Subsidiary 매핑은 다음 파일의 정확한 Country 문자열을 기준으로 처리합니다.

```text
config.yaml
```

예:

```text
Dubai → SGE
Korea → KOREA
```

`South Korea`는 현재 매핑 key가 아니므로 사용하지 않으며, Samsung Korea 계정은 반드시 `Korea`를 반환합니다.

공식 Samsung 계정의 캠페인 미디어에 배우·가수·크리에이터·인플루언서가 등장하고 신원과 직업의 내부 판단 신뢰도가 99 이상이면 Description에 해당 인물 정보를 포함할 수 있습니다. 그러나 게시 계정이 공식 Samsung 계정이면 다음 결과는 변하지 않습니다.

```text
Publisher Type = OWNED
URL 헤더 = [당사 게시글]
Influencer = No
```

인물의 직업이 배우·가수·모델·스포츠 선수 등으로 확인되면 일반적인 `인플루언서`보다 구체적인 직업명을 우선합니다.

팔로워 수는 현재 게시 플랫폼과 일치하는 경우에만 사용합니다.

```text
Twitter/X 게시물 → X 팔로워
Instagram 게시물 → IG 팔로워
YouTube 게시물 → YouTube 팔로워
TikTok 게시물 → TikTok 팔로워
Facebook 게시물 → Facebook 팔로워
```

다른 플랫폼의 팔로워 수를 현재 게시 플랫폼의 팔로워 수로 바꾸거나 대체하지 않습니다. 공식 Samsung 계정의 `sender_follower_count`를 콘텐츠 속 등장 인물의 팔로워 수로 사용하지 않습니다.

#### 실행 전 인증

`.env`의 `GEMINI_API_KEY`를 확인합니다. 설정 방법은 6.4절을 참고합니다.

#### 개별 실행 명령어 — 4단계 오류 복구용

사용할 실행 차수의 Output 폴더를 명시합니다.

```powershell
python -m data_processing.llm_analysis_pipeline `
  --output-dir "output\260805_2차"
```

`uv` 환경:

```powershell
uv run python -m data_processing.llm_analysis_pipeline `
  --output-dir "output\260805_2차"
```

#### 출력 결과

저장 구조:

```text
output/
└─ YYMMDD 또는 YYMMDD_N차/
   └─ LLM 분석 결과 Excel
```

#### 정상 실행 확인

모듈별 결과 검증 항목은 **15절 실행 완료 후 검증 체크리스트**를 확인합니다.

#### 주의사항

* `GEMINI_API_KEY`나 모델 ID 설정이 잘못되면 API 호출이 실패합니다.
* Prompt와 JSON Schema의 구조가 서로 맞지 않으면 응답 파싱이 실패할 수 있습니다.
* 이미지나 영상 파일이 손상되면 해당 게시물 분석이 실패할 수 있습니다.
* 한 게시물에 여러 미디어가 존재하는 경우 모든 파일이 하나의 Input Set에 포함되는지 확인해야 합니다.
* 중간에 끊긴 실행은 성공한 행을 다시 호출하지 않습니다. 완료된 결과를 `--overwrite-results`로 다시 만들면 전체 행을 다시 호출합니다.
* LLM 응답은 항상 완전히 동일하지 않을 수 있으므로 **14절의 소량 테스트 절차**와 **15절의 검증 체크리스트**를 따릅니다.

---

### 9.4b `thumbnail_inserter.py`

#### 목적

4단계 최종 Excel의 `Campaign Image` 열에 게시물 대표 이미지를 넣은 사본을 만듭니다. 수집과 삽입은 `thumbnail_collector/`가 담당합니다.

#### 입력과 출력

```text
입력: ..._formatted_llm_completed.xlsx
출력: ..._formatted_llm_completed_thumbnail.xlsx
```

실행 방법은 `Full Pipeline` 또는 `Individual Module` 탭을 사용합니다. 실패 처리와 주의점은 **1절**의 썸네일 단계 설명을 따릅니다.

---

### 9.5 `buzz_volume_adaptor.py`

#### 목적

1차·2차 등 여러 실행 결과를 통합하고 수동 정제한 최종 Excel에 캠페인별 Buzz Volume을 적재합니다.

이 모듈은 `run_pipeline.py`의 자동 실행 단계에 포함되지 않으며 별도로 실행합니다.

#### 입력 파일 준비

Buzz Volume 이외의 항목이 모두 완료된 최종 통합·정제 Excel을 다음 폴더에 넣습니다.

```text
output\Buzz_Volume\\
{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx
```

예시:

```text
output\Buzz_Volume\\
260805_SLCC_SOV_Local Campaign Tracking_8월_v01.xlsx
```

파일명은 기준 날짜와 일치해야 합니다. 모듈은 사용자가 입력한 `YYYY-MM-DD`를 기준으로 `YYMMDD`와 월을 계산하여 파일을 자동으로 찾습니다.

#### 개별 실행 명령어

```powershell
python -m buzz_volume.buzz_volume_adaptor
```

`uv` 환경:

```powershell
uv run python -m buzz_volume.buzz_volume_adaptor
```

Buzz Volume 모듈은 공용 `output\Buzz_Volume` 경로를 사용하므로 `--output-dir` 또는 `--media-dir`을 입력하지 않습니다.

#### 실행 입력

```text
데이터 컷 유형을 입력하세요 (daily / weekly):
기준 날짜를 입력하세요 (YYYY-MM-DD):
```

Daily 예시:

```text
daily
2026-08-05
```

Weekly 실행 시 기준 날짜는 반드시 월요일이어야 하며, 직전 월요일부터 일요일까지의 캠페인을 처리합니다.

#### 처리 방식

* Excel에서 Query가 있는 행만 처리
* Weekly 실행 시 직전 주 Campaign Date 범위로 추가 필터링
* 최대 5개 Worker를 이용한 병렬 API 호출
* 초당 요청 시작 횟수 제한
* 요청별 자동 재시도
* 배치별 체크포인트 저장
* 최종 실패 행은 `API_Failed`로 기록
* 기존 Buzz Volume 값은 새 API 결과로 덮어쓰기

#### 출력 결과

```text
output\Buzz_Volume\completed\\
{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_mentions_updated.xlsx
```

실패 상세 JSON:

```text
output\Buzz_Volume\artifacts\failed_results\\
```

Mention 값을 파싱하지 못한 API 응답 샘플:

```text
output\Buzz_Volume\artifacts\response_samples\\
```

#### 주의사항

* 입력 파일은 날짜별 실행 폴더가 아니라 `output\Buzz_Volume`에 넣습니다.
* 입력 원본은 수정하지 않고 `completed` 폴더에 별도 결과를 생성합니다.
* 기준 날짜와 입력 파일명의 `YYMMDD` 및 월이 일치해야 합니다.
* Daily와 Weekly가 사용하는 대상 시트명이 다릅니다.
* 일부 캠페인이 최종 실패하면 성공값과 `API_Failed`를 Excel에 저장한 뒤 오류로 종료할 수 있습니다.

## 10. 단계별 입력 및 출력 연결 관계

| 단계 | 실행 파일 | 입력 | 출력 | 다음 단계 사용 여부 |
| --- | --- | --- | --- | --- |
| 1 | `sprinklr_export_excel.py` | Sprinklr API 및 조회 기간 | Raw Excel | 2·3단계 입력 |
| 2a | `raw_to_processed.py` | 같은 실행 차수의 Raw Excel | Processed Excel | 2b·4단계 입력 |
| 2b | `consumer_reaction_url.py` | 같은 실행 차수의 Processed Excel | URL 컬럼이 갱신된 Processed Excel | 4단계 입력 |
| 3 | `media_extractor.py` | 같은 실행 차수의 Raw Excel 및 게시물 URL | Media Result Excel 및 로컬 이미지·영상 | 4단계 입력 |
| 4 | `llm_analysis_pipeline.py` | Processed Excel, Media Result, 미디어, Prompt, Schema | LLM 분석 결과 | 썸네일 단계 입력 |
| 썸네일 | `thumbnail_inserter.py` | LLM 분석 완료 Excel | 대표 이미지를 넣은 Excel | 차수별 최종 산출물 |
| 수동 통합·정제 | 사용자 작업 | 1차·2차 등 여러 결과 | Buzz Volume 이외 항목이 완료된 통합 Excel | 5단계 입력 |
| 5 | `buzz_volume_adaptor.py` | `output/Buzz_Volume`의 통합·정제 Excel | `completed`의 Buzz Volume 적재 완료 Excel | 최종 산출물 |

1~4단계는 실행 차수별 Output/Media 폴더를 사용합니다. 5단계는 실행 차수와 독립적인 공용 `output/Buzz_Volume` 폴더를 사용합니다.

## 11. 일일 실행 예시

다음은 `2026-08-05` 데이터를 처리하는 실행 예시입니다. 최초 환경 구성은 **6절**을 참고합니다.

### Step 1. 프로젝트 폴더로 이동

```powershell
cd "C:\Users\사용자명\Desktop\Local_Campaign_Automation"
```

가상환경을 사용하는 경우 활성화합니다.

```powershell
.\.venv\Scripts\Activate.ps1
```

### Step 2. Gemini API 키 확인

`.env`의 `GEMINI_API_KEY`가 설정돼 있는지 확인합니다.

### Step 3. 전체 파이프라인 1~4단계 실행

```powershell
uv run streamlit run streamlit_app.py
```

브라우저의 `Full Pipeline` 탭에서 실행합니다.

입력 예시:

```text
조회 시작 시각: 2026-08-05 09:00:00
조회 종료 시각: 2026-08-05 12:00:59
자동 생성 작업 날짜: 260805
```

실행 로그에 표시되는 경로를 기록합니다.

```text
실행 차수: 2차
Output 폴더: ...\output\260805_2차
Media 폴더: ...\media_output\260805_2차
```

### Step 4. 1~4단계 결과 확인

생성 파일과 성공·실패 건수는 **15절 실행 완료 후 검증 체크리스트**에 따라 확인합니다.

특정 단계가 실패하면 로그의 정확한 Output/Media 경로를 사용해 해당 단계부터 다시 실행합니다.

예시:

```powershell
python -m data_collection.media_extractor `
  --output-dir "output\260805_2차" `
  --media-dir "media_output\260805_2차"
```

### Step 5. 여러 차수 결과 통합 및 최종 정제

필요한 1차·2차 결과를 통합하고 Buzz Volume 이외의 항목을 최종 검수합니다.

완료된 파일을 다음 이름으로 저장합니다.

```text
260805_SLCC_SOV_Local Campaign Tracking_8월_v01.xlsx
```

그리고 다음 공용 폴더에 넣습니다.

```text
output\Buzz_Volume\\
```

### Step 6. Buzz Volume 별도 실행

```powershell
python -m buzz_volume.buzz_volume_adaptor
```

입력 예시:

```text
데이터 컷 유형: daily
기준 날짜: 2026-08-05
```

### Step 7. 최종 결과 확인

```text
output\Buzz_Volume\completed\\
260805_SLCC_SOV_Local Campaign Tracking_8월_v01_mentions_updated.xlsx
```

일부 행이 실패한 경우 `Buzz Volume`에 `API_Failed`가 기록되었는지 확인하고, `output\Buzz_Volume\artifacts`의 실패 자료를 검토합니다.

## 12. Troubleshooting

### 12.1 `python` 명령어를 찾을 수 없는 경우

```powershell
python --version
```

Python이 인식되지 않는 경우 Python 설치 상태와 환경변수 PATH를 확인합니다.

`uv`가 설치되어 있다면 다음 명령어도 확인합니다.

```powershell
uv python list
```

### 12.2 `uv` 명령어를 찾을 수 없는 경우

```powershell
uv --version
```

설치 후 PowerShell 또는 VS Code를 완전히 종료하고 다시 실행합니다.

### 12.3 Python 모듈을 찾을 수 없는 경우

예시 오류:

```text
ModuleNotFoundError: No module named '패키지명'
```

pip 사용자:

```powershell
python -m pip install -r requirements.txt
```

uv 사용자:

```powershell
uv pip install -r requirements.txt
```

특정 패키지만 설치해야 하는 경우:

```powershell
python -m pip install 패키지명
```

또는:

```powershell
uv pip install 패키지명
```

### 12.4 조회 종료 분의 데이터가 누락되는 경우

조회 종료 시각의 초가 `59`인지 확인합니다.

```text
올바른 입력: 2026-07-27 16:30:59
잘못된 입력: 2026-07-27 16:30:00
```

종료 초를 `00`으로 입력하면 `16:30:01`부터 `16:30:59` 사이에 생성된 데이터가 조회 범위에서 제외될 수 있습니다.

### 12.5 입력 파일을 찾을 수 없는 경우

예시 오류:

```text
FileNotFoundError
```

다음 항목을 확인합니다.

* 1~4단계 단독 실행에서는 `--output-dir`과 필요한 경우 `--media-dir`이 실제 실행 차수 폴더를 가리키는지 확인
* `run_pipeline.py` 로그에 출력된 Output/Media 경로와 명령어 경로가 일치하는지 확인
* 입력 Excel 파일명이 코드의 예상 파일명과 일치하는지 확인
* Buzz Volume 입력은 `output\Buzz_Volume`에 존재하는지 확인
* Buzz Volume 기준 날짜와 파일명의 `YYMMDD` 및 월이 일치하는지 확인
* PowerShell의 실행 위치가 프로젝트 루트인지 확인
* 경로에 오탈자가 없는지 확인
* 확장자가 `.xlsx`인지 확인

### 12.6 PowerShell에서 `gcloud` 실행 오류가 발생하는 경우

다음 명령어로 `gcloud.cmd`를 직접 실행합니다.

```powershell
& "C:\Users\사용자명\AppData\Local\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd" auth login
```

### 12.7 Gemini API 인증 오류

`GEMINI_API_KEY` 설정과 키의 Gemini Developer API 접근 권한을 확인합니다. 모델 ID는 `config.yaml`의 `gemini.model`에서 확인합니다.

### 12.9 미디어 추출 실패

다음 항목을 확인합니다.

* 게시물 URL이 정상적으로 열리는지 확인
* 게시물이 삭제 또는 비공개 상태인지 확인
* Instagram Media URL이 만료되었는지 확인
* `gallery-dl`이 정상 설치되어 있는지 확인
* Twitter/X 게시물 URL을 `gallery-dl`로 직접 테스트
* 저장 폴더에 쓰기 권한이 있는지 확인
* 파일명이 Windows에서 허용되는 형식인지 확인

Twitter/X 수동 테스트:

```powershell
gallery-dl -v "게시물_URL"
```

### 12.10 LLM 응답 JSON 파싱 실패

다음 항목을 확인합니다.

* Prompt 파일 경로
* JSON Schema 파일 경로
* Prompt가 JSON 형식 응답을 명확하게 요구하는지 확인
* LLM 응답에 JSON 외의 설명 문장이 포함되었는지 확인
* 필수 필드가 누락되었는지 확인
* 응답 값의 타입이 Schema와 일치하는지 확인
* 응답 원문을 별도 로그에 저장했는지 확인

### 12.11 LLM 입력 미디어를 찾지 못하는 경우

다음 세 값이 일치하는지 확인합니다.

```text
campaign_id
source_sheet_name
raw_row_number
```

또한 다음 항목을 확인합니다.

* 미디어 폴더 경로가 올바른지 확인
* 미디어 파일명이 규칙에 맞는지 확인
* 파일 확장자가 지원 대상인지 확인
* Processed Excel의 행 번호와 실제 파일명의 행 번호가 같은지 확인

### 12.12 전체 파이프라인이 중간에 중단되는 경우

`run_pipeline.py`는 앞 단계의 return code가 0이 아니면 즉시 중단됩니다.

```text
RuntimeError: 모듈명 실행 실패 (return code: 1)
```

이 경우 마지막으로 표시된 실패 모듈과 해당 모듈의 원본 오류 메시지를 확인합니다. 문제를 해결한 뒤, 이미 생성된 앞 단계 결과가 정상이라면 실패한 모듈부터 개별 실행할 수 있습니다.

예를 들어 `260805_2차`의 3단계가 실패했다면 다음처럼 재실행합니다.

```powershell
python -m data_collection.media_extractor `
  --output-dir "output\260805_2차" `
  --media-dir "media_output\260805_2차"
```

3단계가 정상 완료된 뒤 4단계를 실행합니다.

```powershell
python -m data_processing.llm_analysis_pipeline `
  --output-dir "output\260805_2차"
```

기존 결과 파일이 남아 있다면 재실행 전에 덮어쓰기 여부를 확인합니다. 현재 저장 방식은 동일 경로·동일 파일명에 새 결과를 저장할 경우 기존 파일 전체가 교체될 수 있습니다. 이는 기존 데이터와 신규 데이터를 비교해 추가하는 append 또는 upsert 방식이 아닙니다.

---

## 13. 플랫폼별 알려진 제한사항

### YouTube

* 삭제된 영상은 분석할 수 없습니다.
* 비공개 영상은 분석할 수 없습니다.
* 지역 또는 연령 제한 영상은 접근이 제한될 수 있습니다.
* 긴 영상은 처리 시간과 API 비용이 증가할 수 있습니다.
* URL 직접 전달 방식을 사용합니다.

### Instagram

* Sprinklr에서 제공된 Media URL이 만료될 수 있습니다.
* Reels URL에서 `URL is expired` 오류가 발생할 수 있습니다.
* Carousel 게시물은 `childMedias`에 여러 이미지가 포함될 수 있습니다.
* 게시물 URL이 존재하더라도 원본 미디어를 항상 다운로드할 수 있는 것은 아닙니다.

### Twitter/X

* Twitter/X 공식 API는 사용하지 않습니다.
* 필요한 경우 `gallery-dl`을 사용합니다.
* 게시물이 삭제되거나 접근이 제한되면 다운로드할 수 없습니다.
* 로그인이나 쿠키가 필요한 게시물은 자동 추출이 실패할 수 있습니다.
* 게시물에 미디어가 없고 외부 링크만 있는 경우 별도 처리가 필요할 수 있습니다.

### Facebook

* 공개 게시물을 기준으로 처리합니다.
* 게시물 권한에 따라 미디어 다운로드가 실패할 수 있습니다.
* Facebook URL 구조 변경 시 추출 로직 수정이 필요할 수 있습니다.

---

## 14. 비용 및 실행량 주의사항

LLM 분석 단계에서는 Gemini API 사용 비용이 발생할 수 있습니다.

대량 실행 전 다음 절차를 권장합니다.

1. 1개 행으로 테스트
2. 5~10개 행으로 Prompt 및 결과 구조 검증
3. 미디어가 여러 개인 게시물 테스트
4. 이미지 게시물과 영상 게시물 각각 테스트
5. 실패 로그 확인
6. 전체 데이터 실행

---

## 15. 실행 완료 후 검증 체크리스트

### Sprinklr 추출 결과

```text
[ ] Raw Excel 파일이 생성되었다.
[ ] Raw Data_원문 시트가 존재한다.
[ ] Raw Data_전략법인 시트가 존재한다.
[ ] 각 시트에 예상 데이터가 존재한다.
[ ] Permalink가 정상적으로 저장되었다.
[ ] Conversation Stream이 정상적으로 저장되었다.
[ ] Created Time이 정상적으로 저장되었다.
[ ] Sender Screen Name과 Sender Follower Count가 정상적으로 저장되었다.
[ ] Sender Location, Bio, Website, 인증 정보가 필요한 행에 저장되었다.
[ ] Sender SN ID와 Sender Universal Profile ID가 생성되지 않았다.
```

### 전처리 결과

```text
[ ] Processed Excel 파일이 생성되었다.
[ ] 로컬 캠페인 리스트_QHB8 시트가 정상적으로 생성되었다.
[ ] 필수 컬럼들이 정상적으로 생성되었다.
[ ] Campaign Date가 정상적으로 변환되었다. 
[ ] Channel이 정상적으로 기입되었다.
[ ] Influencer가 정상적으로 기입되었다.
[ ] Hashtags가 정상적으로 기입되었다.
[ ] URL이 정상적으로 기입되었다.
[ ] Query가 정상적으로 기입되었다.
```

### 미디어 추출 결과

```text
[ ] 날짜 폴더가 생성되었다.
[ ] Raw Data_원문 폴더가 생성되었다.
[ ] Raw Data_전략법인 폴더가 생성되었다.
[ ] 이미지 파일이 정상적으로 열린다.
[ ] 영상 파일이 정상적으로 재생된다.
[ ] 파일명이 시트명과 행 번호 규칙을 따른다.
[ ] 성공 및 실패 건수를 확인했다.
[ ] 다중 미디어 게시물의 파일 누락 여부를 확인했다.
```

### LLM 분석 결과

```text
[ ] GEMINI_API_KEY가 설정되어 있다.
[ ] Prompt 파일이 정상적으로 로드되었다.
[ ] JSON Schema가 정상적으로 로드되었다.
[ ] LLM Input Set 개수가 예상 행 수와 일치한다.
[ ] 미디어 파일이 올바른 게시물에 연결되었다.
[ ] LLM 호출 성공 및 실패 건수를 확인했다.
[ ] JSON 파싱 실패 건을 확인했다.
[ ] 공식 Samsung 계정의 URL에 [당사 게시글] 헤더가 적용되었다.
[ ] 공식 Samsung 계정의 Influencer 값이 No로 기록되었다.
[ ] OWNED 계정의 팔로워 수가 콘텐츠 속 인물의 팔로워 수로 잘못 사용되지 않았다.
[ ] Description의 인물 직업과 팔로워 플랫폼이 입력 근거와 일치한다.
[ ] 최종 결과 파일이 생성되었다.
[ ] 입력 행 수와 성공·실패·제외 건수의 합이 일치한다.
```


### 썸네일 결과

```text
[ ] ..._llm_completed_thumbnail.xlsx 파일이 생성되었다.
[ ] Campaign Image 셀에 게시물에 맞는 이미지가 들어 있다.
[ ] 수집하지 못한 행의 수를 확인했다.
[ ] 이 파일을 openpyxl로 다시 저장하지 않았다.
```

### Buzz Volume 결과

```text
[ ] output/Buzz_Volume 폴더가 존재한다.
[ ] 통합·정제 완료 입력 Excel이 기준 날짜와 일치하는 파일명으로 저장되었다.
[ ] Daily 또는 Weekly 데이터 컷을 올바르게 선택했다.
[ ] Weekly 기준 날짜가 월요일인지 확인했다.
[ ] 대상 시트가 정상적으로 선택되었다.
[ ] Query가 있는 예상 행 수와 API 호출 대상 수가 일치한다.
[ ] 배치별 체크포인트가 completed 결과 Excel에 저장되었다.
[ ] 기존 Buzz Volume 값이 최신 API 결과로 덮어써졌다.
[ ] 최종 결과가 output/Buzz_Volume/completed에 생성되었다.
[ ] 최종 실패 행의 Buzz Volume에 API_Failed가 기록되었다.
[ ] 실패가 있는 경우 artifacts/failed_results와 response_samples를 확인했다.
```

---

## 16. 운영 시 권장사항

* 원본 Raw Excel을 직접 수정하지 않습니다.
* 1~4단계는 날짜와 실행 차수가 일치하는 Output/Media 폴더를 사용합니다.
* 실행 전에 기존 결과 파일을 백업합니다.
* 파일명을 임의로 변경하지 않으며, Buzz Volume 입력 파일명은 기준 날짜와 정확히 일치시킵니다.
* Prompt 또는 Schema를 변경하면 버전을 함께 기록합니다.
* LLM 분석 재실행 전 중복 API 비용 여부를 확인합니다.
* 실패한 게시물은 오류 사유를 확인한 뒤 별도로 재실행합니다.
* API Key와 인증 파일은 코드 저장소에 업로드하지 않습니다.

---
