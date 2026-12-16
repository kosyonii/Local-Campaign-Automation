# Local Campaign Analysis Automation Pipeline

본 프로젝트는 Sprinklr에서 Local Campaign 데이터를 추출하고, 데이터를 정제한 뒤 게시물의 이미지·영상 미디어를 확보하여 LLM 분석 결과까지 생성하는 자동화 파이프라인입니다.

## 바로가기

| 문서 | 내용 |
|---|---|
| [설치와 설정](docs/setup.md) | 처음 한 번 하는 프로그램 설치와 세팅, 업데이트 받기, 환경변수, `config.yaml`, 보안 수칙 |
| [실행 방법](docs/usage.md) | 화면에서 실행, 결과 검증, 끊긴 작업 이어서 하기, 누락건 처리, Buzz Volume 채우기, 단계별 재실행 명령 |
| [문제 해결](docs/troubleshooting.md) | 증상별 빠른 확인표와 설치·인증·입력 파일·미디어 추출·LLM 분석 오류의 상세 대응 |
| [구조와 모듈](docs/modules.md) | 전체 Workflow, 폴더 구조, 단계별 입력·출력, 모듈별 동작, 플랫폼별 제한사항 |
| [클라우드 자동 실행](docs/cloud.md) | Weekly 자동 실행과 Slack 발송, 재실행과 재배포, Vertex AI 설정 |

## 빠른 실행

[설치](docs/setup.md)를 끝낸 PC에서 프로젝트 폴더의 PowerShell에 입력합니다.

```powershell
uv run streamlit run streamlit_app.py
```

브라우저(`http://localhost:8501`)의 `Full Pipeline` 탭에서 조회 시작·종료 시각을 입력하고 실행합니다. `python run_pipeline.py`로는 아무것도 실행되지 않습니다.

## 운영 규칙

### 로컬 실행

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

4. **중간에 끊겼으면 `Full Pipeline`을 다시 누르지 말고 [이어서 실행](docs/usage.md#중간에-끊겼을-때-이어서-실행)합니다.**

### 클라우드 자동 실행

1. **코드나 `config.yaml`의 `cloud` 값을 바꾸면 `bash scripts/update_cloud_run.sh`로 재배포합니다.**
   - GitHub에 push하거나 PR을 병합한 것만으로는 배포되지 않습니다.
   - 이 스크립트는 환경변수를 바꾸지 않으므로 Job에 따로 설정합니다.

2. **중간에 죽은 실행은 Cloud Run이 다시 시작해 남은 단계를 이어서 실행합니다.**

3. **성공하지 못한 차수를 손으로 이어서 실행할 때(`--resume-run`)는 반드시 Cloud Run Job에서 실행합니다.**
   - 내 PC에서 실행하면 미디어가 있는 게시물의 LLM 분석이 빠진 결과가 성공으로 처리될 수 있습니다.

명령어와 상세 동작은 [클라우드 자동 실행](docs/cloud.md)을 봅니다.

## 전체 흐름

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

Buzz Volume은 여러 차수의 결과를 통합·정제한 뒤 [따로 실행](docs/usage.md#buzz-volume-별도-실행)합니다.
