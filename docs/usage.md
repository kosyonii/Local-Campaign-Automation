# 실행 방법

[← README](../README.md) · [설치와 설정](setup.md) · [문제 해결](troubleshooting.md) · [구조와 모듈](modules.md) · [클라우드 자동 실행](cloud.md)

매번 파이프라인을 돌릴 때 보는 문서입니다. 처음이라면 [설치와 설정](setup.md)을 먼저 끝냅니다.

보통은 **실행 전 확인사항 → Streamlit 화면에서 실행 → 검증 체크리스트** 순서면 됩니다.

**바로가기:** [실행 전 확인사항](#실행-전-확인사항) · [Streamlit 화면에서 실행](#streamlit-화면에서-실행) · [실행 완료 후 검증 체크리스트](#실행-완료-후-검증-체크리스트) · [중간에 끊겼을 때 (이어서 실행)](#중간에-끊겼을-때-이어서-실행) · [누락건 별도 처리](#누락건-별도-처리) · [Buzz Volume 별도 실행](#buzz-volume-별도-실행) · [개별 모듈 명령어 (오류 복구용)](#개별-모듈-명령어-오류-복구용) · [비용 및 실행량 주의사항](#비용-및-실행량-주의사항) · [운영 시 권장사항](#운영-시-권장사항)

## 실행 전 확인사항

각 모듈을 실행하기 전에 다음 사항을 확인합니다.

* PowerShell의 현재 위치가 프로젝트 루트인지 확인
* Python 환경이 정상적으로 구성되어 있는지 확인
* `requirements.txt`의 패키지가 설치되어 있는지 확인
* 조회 종료 시각의 초가 `59`인지 확인
* 실행 대상 날짜가 올바른지 확인
* 입력 Excel 파일이 지정된 경로에 존재하는지 확인
* Prompt, JSON Schema 및 `config.yaml` 파일이 존재하는지 확인
* Gemini API 키가 설정돼 있는지 확인
* 기존 결과 파일이 있는 경우 덮어쓰기 여부 확인

## Streamlit 화면에서 실행

현재 코드에서 `run_pipeline.py`는 단독 실행 파일이 아니라 Streamlit 화면이 불러 쓰는 모듈입니다. `python run_pipeline.py`로는 아무것도 실행되지 않으므로, 아래 방법으로 실행합니다.

### 화면 띄우기

```powershell
uv run streamlit run streamlit_app.py
```

pip 방식: `python -m streamlit run streamlit_app.py`

브라우저가 `http://localhost:8501`로 열립니다. `start_streamlit_server.bat`은 쓰지 않습니다. 이 파일은 다른 PC의 고정 경로를 가리킵니다.
화면을 띄운 PowerShell 창은 실행이 끝날 때까지 닫지 않습니다.

### 전체 실행 (1~4단계와 썸네일)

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

다른 탭: `Missing Cases`([누락건 처리](#누락건-별도-처리)), `Individual Module`([이어서 실행](#중간에-끊겼을-때-이어서-실행)), `Buzz Volume`([Buzz Volume](#buzz-volume-별도-실행)).

### 실행 차수 폴더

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

## 실행 완료 후 검증 체크리스트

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

## 중간에 끊겼을 때 (이어서 실행)

1~4단계에는 체크포인트가 있어서, **끊겼던 실행 폴더에 같은 단계를 다시 실행하면 이어서 처리합니다.**

> `Full Pipeline`을 다시 실행하면 **새 차수 폴더**가 만들어져서 처음부터 시작합니다. 이어가려면 `Individual Module` 탭을 사용합니다.

### Streamlit에서 이어서 실행

1. `Individual Module` 탭을 엽니다.
2. `Module`에서 끊긴 단계를 고릅니다.
3. `Work Date`에 작업 날짜(조회 종료일, 예: 2026-09-27)를 고릅니다.
4. `Existing Run`에서 끊겼던 실행(`output\260927` 등)을 고릅니다.
5. 실행합니다.

### PowerShell에서 직접 이어서 실행 (화면이 안 뜰 때)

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

저장 단위는 다음과 같습니다.

- 1단계는 위젯 하나가 끝날 때마다 저장합니다.
- 2a·2b단계는 3분마다 저장합니다.
- 3단계는 단계 종료 시점과 다운로드 중 3분마다 저장합니다(TikTok·gallery-dl 단계는 단계 종료 시점만).
- 4단계는 성공한 Gemini 결과를 3분마다 저장합니다.

## 누락건 별도 처리

기존 1~4단계 파이프라인 실행 이후 누락된 캠페인 건을 별도로 처리해야 하는 경우, `missing_cases` 패키지의 별도 파이프라인을 실행합니다.

누락건은 다음 순서로 처리합니다.

### Step 1. 누락건 수기 검수 및 Query 준비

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

### Step 2. 프로젝트 루트에서 누락 파이프라인 실행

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

## Buzz Volume 별도 실행

`buzz_volume_adaptor.py`는 날짜별·차수별 Output 폴더를 직접 사용하지 않습니다. 필요한 1차·2차 결과를 통합하고 Buzz Volume 이외의 항목을 최종 검수한 Excel을 다음 이름으로 저장해 다음 위치에 넣습니다.

```text
output\Buzz_Volume\
{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx
```

예시:

```text
output\Buzz_Volume\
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

Weekly 실행 시 기준 날짜는 반드시 월요일이어야 하며, 직전 월요일부터 일요일까지의 캠페인을 처리합니다.

모듈은 기준 날짜를 이용해 입력 파일명을 자동으로 계산하므로 파일 경로나 파일명을 명령어로 지정하지 않습니다.

결과는 다음 위치에 저장됩니다.

```text
output\Buzz_Volume\completed\
{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_mentions_updated.xlsx
```

일부 행이 실패하면 `Buzz Volume`에 `API_Failed`가 기록되었는지 확인하고, `output\Buzz_Volume\artifacts`의 실패 자료를 검토합니다. 처리 방식은 [구조와 모듈](modules.md#buzz_volume_adaptorpy)을 봅니다.

Buzz Volume 모듈은 공용 `output\Buzz_Volume` 경로를 사용하므로 `--output-dir` 또는 `--media-dir`을 입력하지 않습니다.

## 개별 모듈 명령어 (오류 복구용)

개별 실행 시에는 사용할 실행 차수의 디렉터리를 명령어에 직접 지정해야 합니다. 사용자는 폴더 이름을 추측하지 않고 `run_pipeline.py`가 출력한 실제 Output/Media 경로를 사용합니다.

아래 예시는 `260805_2차`를 다시 실행하는 경우입니다.

### 1단계 단독 실행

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

### 2단계 단독 실행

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

### 2b단계(소비자 반응 링크) 단독 실행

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

### 3단계 단독 실행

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

### 4단계 단독 실행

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

### 기존 결과를 의도적으로 다시 생성하는 경우

모듈이 기존 결과 파일을 보호하도록 구현된 경우 다음 옵션이 추가로 필요할 수 있습니다.

```powershell
# 1~3단계
--overwrite

# 4단계
--overwrite-results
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

## 비용 및 실행량 주의사항

LLM 분석 단계에서는 Gemini API 사용 비용이 발생할 수 있습니다.

대량 실행 전 다음 절차를 권장합니다.

1. 1개 행으로 테스트
2. 5~10개 행으로 Prompt 및 결과 구조 검증
3. 미디어가 여러 개인 게시물 테스트
4. 이미지 게시물과 영상 게시물 각각 테스트
5. 실패 로그 확인
6. 전체 데이터 실행

## 운영 시 권장사항

* 원본 Raw Excel을 직접 수정하지 않습니다.
* 1~4단계는 날짜와 실행 차수가 일치하는 Output/Media 폴더를 사용합니다.
* 실행 전에 기존 결과 파일을 백업합니다.
* 파일명을 임의로 변경하지 않으며, Buzz Volume 입력 파일명은 기준 날짜와 정확히 일치시킵니다.
* Prompt 또는 Schema를 변경하면 버전을 함께 기록합니다.
* LLM 분석 재실행 전 중복 API 비용 여부를 확인합니다.
* 실패한 게시물은 오류 사유를 확인한 뒤 별도로 재실행합니다.
* API Key와 인증 파일은 코드 저장소에 업로드하지 않습니다.
