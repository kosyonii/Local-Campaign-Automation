# 클라우드 자동 실행

[← README](../README.md) · [설치와 설정](setup.md) · [실행 방법](usage.md) · [문제 해결](troubleshooting.md) · [구조와 모듈](modules.md)

자동 실행을 운영·배포하는 개발자용 문서입니다. 로컬 실행에는 필요 없습니다.

**바로가기:** [클라우드 자동 실행](#클라우드-자동-실행) · [Vertex AI 설정](#vertex-ai-설정) · [필요한 프로그램](#필요한-프로그램)

## 클라우드 자동 실행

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

## Vertex AI 설정

환경변수의 뜻과 필요한 권한은 [Vertex AI 사용](setup.md#vertex-ai-사용)을 봅니다.

`scripts/update_cloud_run.sh`는 환경변수를 바꾸지 않으므로 Job에는 따로 설정합니다. 되돌릴 때는 `--remove-env-vars GOOGLE_GENAI_USE_ENTERPRISE`를 사용합니다.

```bash
gcloud run jobs update slcc-local-campaign-weekly \
  --project slcc-buzz-agent-dev --region us-central1 \
  --update-env-vars GOOGLE_GENAI_USE_ENTERPRISE=true,GOOGLE_CLOUD_PROJECT=slcc-buzz-agent-dev,GOOGLE_CLOUD_LOCATION=global
```

## 필요한 프로그램

Google Cloud SDK(gcloud CLI)는 클라우드 배포와 Job 수동 실행에만 필요합니다. 로컬 실행에는 필요 없습니다. 설치 여부는 `gcloud --version`으로 확인합니다.

### PowerShell에서 `gcloud` 실행 오류가 발생하는 경우

다음 명령어로 `gcloud.cmd`를 직접 실행합니다.

```powershell
& "C:\Users\사용자명\AppData\Local\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd" auth login
```
