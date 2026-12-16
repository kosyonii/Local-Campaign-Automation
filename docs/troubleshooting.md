# 문제 해결

[← README](../README.md) · [설치와 설정](setup.md) · [실행 방법](usage.md) · [구조와 모듈](modules.md) · [클라우드 자동 실행](cloud.md)

먼저 [빠른 확인표](#빠른-확인표)에서 증상을 찾고, 없으면 아래 상세 항목을 봅니다.

**바로가기:** [빠른 확인표](#빠른-확인표) · [증상별 상세](#증상별-상세)

## 빠른 확인표

| 증상 | 확인 |
|---|---|
| `python`이 인식되지 않음 | Python 설치 시 "Add to PATH" 체크 여부, PowerShell 재시작 |
| `requires-python >=3.14` 오류 | `python --version`이 3.14 이상인지 확인 |
| `.ps1` 실행 정책 오류 | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| Sprinklr 401/403 | `.env`의 키와 토큰 값, 만료 여부를 담당자에게 확인 |
| Gemini 401/403 | `GEMINI_API_KEY` 값과 해당 키의 API 사용 권한을 확인 |
| Facebook 댓글 수집이 계속 실패 | 열린 Edge에서 로그인 후 창을 닫았는지 확인. 같은 프로필의 Edge가 이미 열려 있으면 먼저 닫기 |
| IG 미디어 다운로드 실패가 많음 | `.instagram_cookies.txt` 유효 여부 확인 |
| 메모리 부족으로 프로세스가 종료됨 | Edge, VS Code 등을 정리하고 [이어서 실행](usage.md#중간에-끊겼을-때-이어서-실행) |

## 증상별 상세

### `python` 명령어를 찾을 수 없는 경우

```powershell
python --version
```

Python이 인식되지 않는 경우 Python 설치 상태와 환경변수 PATH를 확인합니다.

`uv`가 설치되어 있다면 다음 명령어도 확인합니다.

```powershell
uv python list
```

### `uv` 명령어를 찾을 수 없는 경우

```powershell
uv --version
```

설치 후 PowerShell 또는 VS Code를 완전히 종료하고 다시 실행합니다.

### Python 모듈을 찾을 수 없는 경우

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
uv sync
```

pip 자체가 없다는 `No module named pip` 오류라면:

```powershell
python -m ensurepip --upgrade
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

특정 패키지만 설치해야 하는 경우:

```powershell
python -m pip install 패키지명
```

또는:

```powershell
uv pip install 패키지명
```

### 조회 종료 분의 데이터가 누락되는 경우

조회 종료 시각의 초가 `59`인지 확인합니다.

```text
올바른 입력: 2026-07-27 16:30:59
잘못된 입력: 2026-07-27 16:30:00
```

종료 초를 `00`으로 입력하면 `16:30:01`부터 `16:30:59` 사이에 생성된 데이터가 조회 범위에서 제외될 수 있습니다.

### 입력 파일을 찾을 수 없는 경우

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

### Gemini API 인증 오류

`GEMINI_API_KEY` 설정과 키의 Gemini Developer API 접근 권한을 확인합니다. 모델 ID는 `config.yaml`의 `gemini.model`에서 확인합니다.

### 미디어 추출 실패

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

### LLM 응답 JSON 파싱 실패

다음 항목을 확인합니다.

* Prompt 파일 경로
* JSON Schema 파일 경로
* Prompt가 JSON 형식 응답을 명확하게 요구하는지 확인
* LLM 응답에 JSON 외의 설명 문장이 포함되었는지 확인
* 필수 필드가 누락되었는지 확인
* 응답 값의 타입이 Schema와 일치하는지 확인
* 응답 원문을 별도 로그에 저장했는지 확인

### LLM 입력 미디어를 찾지 못하는 경우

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

### 전체 파이프라인이 중간에 중단되는 경우

`run_pipeline.py`는 앞 단계의 return code가 0이 아니면 즉시 중단됩니다.

```text
RuntimeError: 모듈명 실행 실패 (return code: 1)
```

마지막으로 표시된 실패 모듈과 원본 오류 메시지를 확인합니다. 문제를 해결한 뒤 [이어서 실행](usage.md#중간에-끊겼을-때-이어서-실행)합니다.

기존 결과 파일이 남아 있다면 재실행 전에 덮어쓰기 여부를 확인합니다. 현재 저장 방식은 동일 경로·동일 파일명에 새 결과를 저장할 경우 기존 파일 전체가 교체될 수 있습니다. 이는 기존 데이터와 신규 데이터를 비교해 추가하는 append 또는 upsert 방식이 아닙니다.
