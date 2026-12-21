# 구조와 모듈

[← README](../README.md) · [설치와 설정](setup.md) · [실행 방법](usage.md) · [문제 해결](troubleshooting.md) · [클라우드 자동 실행](cloud.md)

코드를 고치거나 동작 원리를 확인하는 개발자용 문서입니다.

**바로가기:** [프로젝트 개요](#프로젝트-개요) · [전체 Workflow](#전체-workflow) · [프로젝트 폴더 구조](#프로젝트-폴더-구조) · [단계별 입력 및 출력 연결 관계](#단계별-입력-및-출력-연결-관계) · [모듈별 상세](#모듈별-상세) · [플랫폼별 알려진 제한사항](#플랫폼별-알려진-제한사항)

## 프로젝트 개요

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

- 이미지는 셀에 꽉 차게 잘라 넣습니다(행 높이 104.25, Teams 표시 기준 열 너비 14.5).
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

## 전체 Workflow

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

## 프로젝트 폴더 구조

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
├─ Dockerfile.cloud      # 클라우드 자동 실행 이미지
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

## 단계별 입력 및 출력 연결 관계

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

## 모듈별 상세

실행 명령은 [개별 모듈 명령어](usage.md#개별-모듈-명령어-오류-복구용), 결과 확인 항목은 [검증 체크리스트](usage.md#실행-완료-후-검증-체크리스트)를 봅니다.

### `sprinklr_export_excel.py`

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

입력 형식과 전체 실행 방법은 [실행 방법](usage.md#streamlit-화면에서-실행)을 따릅니다. 조회 종료 시각의 초는 반드시 `59`로 입력합니다.

```text
예: 2026-07-24 18:00:59
```

#### 출력 결과

출력 구조:

```text
output/
└─ YYMMDD 또는 YYMMDD_N차/
   └─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx
```

#### 주의사항

* Sprinklr Access Token이 만료된 경우 API 호출이 실패할 수 있습니다.
* 조회 기간이 너무 길면 API 응답 시간이 길어질 수 있습니다.
* Sprinklr 응답 구조가 변경되면 일부 컬럼이 비어 있을 수 있습니다.
* API 응답의 일부 미디어 URL은 일정 시간이 지나면 만료될 수 있습니다.

---

### `raw_to_processed.py`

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

#### 출력 결과

출력 구조:

```text
output/
└─ YYMMDD 또는 YYMMDD_N차/
   └─ {YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_formatted.xlsx
```

#### 주의사항

* Excel 시트명은 코드에서 사용하는 이름과 정확히 일치해야 합니다.
* 필수 컬럼의 공백이나 오탈자로 인해 실행이 실패할 수 있습니다.
* 이 단계에서 생성된 결과 파일은 다음 단계에서 직접 사용되므로 파일명을 임의로 변경하지 않는 것을 권장합니다.

---

### `consumer_reaction_url.py`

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

실행 명령은 [개별 모듈 명령어](usage.md#개별-모듈-명령어-오류-복구용)를 따릅니다. 3분마다 중간 저장하며, 다시 실행하면 이어서 처리합니다.

---

### `media_extractor.py`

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

#### 주의사항

플랫폼별 접근 제한과 URL 만료 이슈는 [플랫폼별 알려진 제한사항](#플랫폼별-알려진-제한사항)을 참고합니다.

* 다운로드된 파일이 존재하더라도 실제 이미지 또는 영상 파일이 손상되었을 수 있습니다.
* 파일 크기가 지나치게 작은 경우 오류 응답이 파일로 저장된 것은 아닌지 확인해야 합니다.
* 같은 날짜와 같은 행 번호로 다시 실행할 경우 기존 파일이 덮어써질 수 있으므로 재실행 전에 기존 파일 처리 정책을 확인합니다.

---

### `llm_analysis_pipeline.py`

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

`.env`의 `GEMINI_API_KEY`를 확인합니다. 설정 방법은 [Gemini와 YouTube 인증](setup.md#gemini와-youtube-인증)을 참고합니다.

#### 출력 결과

저장 구조:

```text
output/
└─ YYMMDD 또는 YYMMDD_N차/
   └─ LLM 분석 결과 Excel
```

#### 주의사항

* `GEMINI_API_KEY`나 모델 ID 설정이 잘못되면 API 호출이 실패합니다.
* Prompt와 JSON Schema의 구조가 서로 맞지 않으면 응답 파싱이 실패할 수 있습니다.
* 이미지나 영상 파일이 손상되면 해당 게시물 분석이 실패할 수 있습니다.
* 한 게시물에 여러 미디어가 존재하는 경우 모든 파일이 하나의 Input Set에 포함되는지 확인해야 합니다.
* 중간에 끊긴 실행은 성공한 행을 다시 호출하지 않습니다. 완료된 결과를 `--overwrite-results`로 다시 만들면 전체 행을 다시 호출합니다.
* LLM 응답은 항상 완전히 동일하지 않을 수 있으므로 [소량 테스트 절차](usage.md#비용-및-실행량-주의사항)와 [검증 체크리스트](usage.md#실행-완료-후-검증-체크리스트)를 따릅니다.

---

### `thumbnail_inserter.py`

#### 목적

4단계 최종 Excel의 `Campaign Image` 열에 게시물 대표 이미지를 넣은 사본을 만듭니다. 수집과 삽입은 `thumbnail_collector/`가 담당합니다.

#### 입력과 출력

```text
입력: ..._formatted_llm_completed.xlsx
출력: ..._formatted_llm_completed_thumbnail.xlsx
```

실행 방법은 `Full Pipeline` 또는 `Individual Module` 탭을 사용합니다. 실패 처리와 주의점은 [프로젝트 개요](#프로젝트-개요)의 썸네일 단계 설명을 따릅니다.

---

### `buzz_volume_adaptor.py`

#### 목적

1차·2차 등 여러 실행 결과를 통합하고 수동 정제한 최종 Excel에 캠페인별 Buzz Volume을 적재합니다.

이 모듈은 `run_pipeline.py`의 자동 실행 단계에 포함되지 않으며 별도로 실행합니다.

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
output\Buzz_Volume\completed\
{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01_mentions_updated.xlsx
```

실패 상세 JSON:

```text
output\Buzz_Volume\artifacts\failed_results\
```

Mention 값을 파싱하지 못한 API 응답 샘플:

```text
output\Buzz_Volume\artifacts\response_samples\
```

#### 주의사항

* 입력 파일은 날짜별 실행 폴더가 아니라 `output\Buzz_Volume`에 넣습니다.
* 입력 원본은 수정하지 않고 `completed` 폴더에 별도 결과를 생성합니다.
* 기준 날짜와 입력 파일명의 `YYMMDD` 및 월이 일치해야 합니다.
* Daily와 Weekly가 사용하는 대상 시트명이 다릅니다.
* 일부 캠페인이 최종 실패하면 성공값과 `API_Failed`를 Excel에 저장한 뒤 오류로 종료할 수 있습니다.

## 플랫폼별 알려진 제한사항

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
