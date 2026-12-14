import argparse
import json
import os
import re
import shutil
import sys
import traceback
from collections.abc import Callable
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import storage
from openpyxl import Workbook
from openpyxl.styles import Font
from slack_sdk import WebClient
from slack_sdk.http_retry.builtin_handlers import RateLimitErrorRetryHandler

from .checkpoint_utils import (
    CHECKPOINT_STORAGE_PREFIX_ENV,
    REQUIRE_CHECKPOINT_ENV,
    REQUIRE_LLM_CHECKPOINT_ENV,
)
from .cloud_artifacts import (
    RESUME_STAGES,
    artifact_settings,
    restore_stage_inputs,
    stage_input_path,
    upload_llm_inputs,
    upload_stage_input,
    upload_stage_excels,
)
from .gemini_client import gemini_api_key
from .pipeline_run_paths import OUTPUT_ROOT, PROJECT_ROOT, PipelineRunPaths
from .pipeline_service import (
    PIPELINE_MODULES,
    PipelineProgress,
    build_expected_run_artifacts,
    normalize_pipeline_datetimes,
    run_local_campaign_pipeline,
    run_module,
)

SEOUL = ZoneInfo("Asia/Seoul")

def previous_week(now: datetime) -> tuple[datetime, datetime]:
    today = now.astimezone(SEOUL).date()
    monday = today - timedelta(days=today.weekday())
    return (
        datetime.combine(monday - timedelta(days=7), time.min),
        datetime.combine(monday - timedelta(days=1), time(23, 59, 59)),
    )


def reserve_run(bucket: storage.Bucket, prefix: str) -> int:
    state_prefix = f"{prefix}/runs/"
    existing = (
        int(blob.name.removeprefix(state_prefix).split("/", 1)[0])
        for blob in bucket.list_blobs(prefix=state_prefix)
    )
    run = max(existing, default=0) + 1
    while True:
        reservation = bucket.blob(f"{state_prefix}{run:02d}/reservation.json")
        try:
            reservation.upload_from_string("{}", if_generation_match=0)
        except PreconditionFailed:
            run += 1
        else:
            return run


def record_timing(line: str, timings: dict[str, list[datetime]], now: datetime) -> None:
    # pipeline_service.run_module()이 남기는 모듈 시작/종료 로그를 시각으로 기록한다.
    if line.startswith("실행 시작: "):
        timings[line.removeprefix("실행 시작: ")] = [now]
    elif line.startswith("⏱️ 소요시간: "):
        module = line.removeprefix("⏱️ 소요시간: ").split(" = ", 1)[0]
        if module in timings:
            timings[module].append(now)


def record_result(line: str, results: dict[str, str]) -> None:
    # 각 모듈이 출력하는 요약 로그를 실행 상태 표의 '결과' 칸으로 옮긴다.
    counts = {key: int(value) for key, value in re.findall(r"'(\w+)': (\d+)", line)}
    if line.startswith("Writing data to Excel... sheet=Raw Data"):
        previous = int(re.sub(r"\D", "", results.get("sprinklr_export_excel.py", "0")))
        results["sprinklr_export_excel.py"] = f"게시물 {previous + int(line.rsplit('rows=', 1)[1])}건"
    elif line.startswith("Processed rows: "):
        # 댓글 단계도 같은 형식을 출력하므로 먼저 실행되는 정리 단계 값만 남긴다.
        results.setdefault("raw_to_processed.py", f"정리 {line.removeprefix('Processed rows: ')}건")
    elif match := re.match(r"\[댓글 추출 완료\] 총 (\d+)건 \| 추출 (\d+)건 \| 미추출 (\d+)건", line):
        total, found, missed = match.groups()
        results["consumer_reaction_url.py"] = f"{total}건 중 {found}건 추출, {missed}건 미추출"
    elif line.startswith("게시물 단위 처리 상태 요약:"):
        labels = {"ready": "파일", "llm_url_ready": "YouTube 링크", "ready_no_native_media": "미디어 없음"}
        parts = [f"{label} {counts.pop(key)}건" for key, label in labels.items() if key in counts]
        if counts:
            parts.append(f"기타 {sum(counts.values())}건")
        results["media_extractor.py"] = ", ".join(parts)
    elif line.startswith("API 처리 상태 요약:"):
        success = counts.pop("success", 0)
        failed = counts.pop("api_failed", 0) + counts.pop("input_build_failed", 0)
        text = f"{success}건 성공, {failed}건 실패"
        if counts:
            text += f", {sum(counts.values())}건 건너뜀"
        results["llm_analysis_pipeline.py"] = text


def write_status(
    path: Path,
    period: str,
    stages: dict[str, str],
    results: dict[str, str],
    timings: dict[str, list[datetime]],
    notes: list[str],
) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "실행 상태"
    sheet.append(("조회 기간", period))
    sheet.append(())
    sheet.append(("단계", "상태", "결과", "시작시간", "종료시간", "소요시간"))
    for cell in sheet[3]:
        cell.font = Font(bold=True)
    for module, status in stages.items():
        times = timings.get(module, [])
        started, finished = [f"{at:%Y-%m-%d %H:%M:%S}" for at in times] + [None] * (2 - len(times))
        elapsed = str(timedelta(seconds=round((times[1] - times[0]).total_seconds()))) if len(times) == 2 else None
        sheet.append((module, status, results.get(module), started, finished, elapsed))
    if notes:
        sheet.append(())
        sheet.append(("확인 및 조치",))
        sheet.cell(sheet.max_row, 1).font = Font(bold=True)
        for note in notes:
            sheet.append((note,))
    for column, width in zip("ABCDEF", (30, 12, 55, 22, 22, 12)):
        sheet.column_dimensions[column].width = width
    workbook.save(path)


def create_slack_client(token: str) -> WebClient:
    # 429는 Slack이 요청을 처리하지 않은 것이므로 다시 보내도 중복되지 않는다.
    return WebClient(token=token, retry_handlers=[RateLimitErrorRetryHandler(max_retry_count=3)])


def parse_recipients(value: str) -> list[str]:
    recipients = list(dict.fromkeys(part.strip() for part in value.split(",") if part.strip()))
    if not recipients:
        raise ValueError("SLACK_RECIPIENT_ID is empty")
    return recipients


def for_each_recipient(recipients: list[str], send: Callable[[str], None]) -> None:
    # 한 명에게 실패해도 나머지에게는 보낸 뒤 첫 오류를 올린다.
    errors: list[Exception] = []
    for recipient in recipients:
        try:
            send(recipient)
        except Exception as exc:
            print(f"Slack 전송 실패 {recipient}: {type(exc).__name__}", flush=True)
            errors.append(exc)
    if errors:
        raise errors[0]


def send_report(
    bucket: storage.Bucket,
    state_path: str,
    files: dict[str, Path],
    summary: str,
    recipients: list[str],
    token: str,
) -> None:
    client = create_slack_client(token)
    for_each_recipient(
        recipients,
        lambda recipient: send_to_recipient(client, bucket, state_path, files, summary, recipient),
    )


def send_to_recipient(
    client: WebClient,
    bucket: storage.Bucket,
    state_path: str,
    files: dict[str, Path],
    summary: str,
    recipient: str,
) -> None:
    state_blob = bucket.blob(f"{state_path}/delivery-{recipient}.json")
    try:
        state_blob.reload()
    except NotFound:
        generation = 0
        state = {"sent": []}
    else:
        generation = state_blob.generation
        state = json.loads(state_blob.download_as_text(if_generation_match=generation))

    if "pending" in state:
        raise RuntimeError(f"Slack 발송 확인 필요 ({state_blob.name}, {state['pending']})")

    def save_state() -> None:
        nonlocal generation
        state_blob.upload_from_string(
            json.dumps(state), content_type="application/json", if_generation_match=generation
        )
        generation = state_blob.generation

    if "message_ts" not in state:
        dm = client.conversations_open(users=recipient)["channel"]["id"]
        state.update(channel=dm, pending="message")
        save_state()
        message = client.chat_postMessage(channel=dm, text=summary)
        state["message_ts"] = message["ts"]
        del state["pending"]
        save_state()
    for name, path in files.items():
        if name in state["sent"]:
            continue
        state["pending"] = name
        save_state()
        client.files_upload_v2(
            channel=state["channel"],
            thread_ts=state["message_ts"],
            file=str(path),
            title=name,
            request_file_info=False,
        )
        state["sent"].append(name)
        del state["pending"]
        save_state()


def notify(recipients: list[str], token: str, text: str) -> None:
    client = create_slack_client(token)
    for_each_recipient(
        recipients,
        lambda recipient: client.chat_postMessage(
            channel=client.conversations_open(users=recipient)["channel"]["id"],
            text=text,
        ),
    )


def latest_published_run(bucket: storage.Bucket, prefix: str) -> int | None:
    state_prefix = f"{prefix}/runs/"
    candidates = (
        (int(blob.name.removeprefix(state_prefix).split("/", 1)[0]), blob)
        for blob in bucket.list_blobs(prefix=state_prefix)
        if blob.name.endswith("/manifest.json")
    )
    for run, blob in sorted(candidates, key=lambda candidate: candidate[0], reverse=True):
        manifest = json.loads(blob.download_as_text())
        # Older manifests have no success field. Only a finished report qualifies.
        if "succeeded" in manifest:
            succeeded = manifest["succeeded"]
        else:
            succeeded = any(name.endswith(f"_llm_completed_{run:02d}.xlsx") for name in manifest["files"])
        if succeeded:
            return run
    return None


def deliver_run(
    bucket: storage.Bucket, prefix: str, run: int, recipients: list[str], token: str
) -> None:
    state_path = f"{prefix}/runs/{run:02d}"
    manifest = json.loads(bucket.blob(f"{state_path}/manifest.json").download_as_text())
    with TemporaryDirectory() as scratch:
        files = {name: Path(scratch) / name for name in manifest["files"]}
        for name, path in files.items():
            bucket.blob(f"{prefix}/{name}").download_to_filename(path)
        send_report(bucket, state_path, files, manifest["summary"], recipients, token)


def main() -> int:
    load_dotenv(PROJECT_ROOT / ".env")
    parser = argparse.ArgumentParser(description="Run and publish the weekly campaign report")
    parser.add_argument("--start")
    parser.add_argument("--end")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resend-run", type=int, help="Retry Slack delivery for a published run")
    mode.add_argument("--collect-only", action="store_true", help="Run and save without sending")
    mode.add_argument("--deliver", action="store_true", help="Send the latest saved run")
    mode.add_argument("--resume-llm-run", type=int, help="Resume LLM from a prior run without sending")
    mode.add_argument("--resume-run", type=int, help="Source run number for a single-stage resume")
    parser.add_argument("--resume-stage", choices=RESUME_STAGES)
    parser.add_argument(
        "--allow-missing-llm-checkpoint",
        action="store_true",
        help="Start the LLM stage fresh when the source run has no LLM checkpoint",
    )
    args = parser.parse_args()
    if bool(args.start) != bool(args.end):
        parser.error("Provide both --start and --end, or omit both.")
    if args.resend_run is not None and args.resend_run < 1:
        parser.error("--resend-run must be a positive integer.")
    if args.resume_llm_run is not None and args.resume_llm_run < 1:
        parser.error("--resume-llm-run must be a positive integer.")
    if (args.resume_run is None) != (args.resume_stage is None):
        parser.error("Provide --resume-run and --resume-stage together.")
    if args.resume_run is not None and args.resume_run < 1:
        parser.error("--resume-run must be a positive integer.")
    source_run = args.resume_llm_run if args.resume_run is None else args.resume_run
    resume_stage = "llm" if args.resume_llm_run is not None else args.resume_stage
    if args.allow_missing_llm_checkpoint and resume_stage != "llm":
        parser.error("--allow-missing-llm-checkpoint requires the llm resume stage.")
    resume_module = RESUME_STAGES[resume_stage] if resume_stage is not None else None

    requested = (args.start, args.end) if args.start else previous_week(datetime.now(SEOUL))
    start, end, start_text, end_text = normalize_pipeline_datetimes(*requested)
    period = f"{start_text} ~ {end_text} KST"
    prefix = f"weekly/{start:%Y-%m-%dT%H%M%S}--{end:%Y-%m-%dT%H%M%S}"
    bucket = storage.Client().bucket(os.environ["CAMPAIGN_RESULT_BUCKET"])
    recipients = parse_recipients(os.environ["SLACK_RECIPIENT_ID"])
    token = os.environ["SLACK_BOT_TOKEN"]
    if args.resend_run is not None:
        deliver_run(bucket, prefix, args.resend_run, recipients, token)
        return 0
    if args.deliver:
        latest = latest_published_run(bucket, prefix)
        if latest is None:
            notify(recipients, token, f"Weekly Local Campaign Collector 수집 결과 없음. 확인 필요.\n조회 기간: {period}")
            return 1
        deliver_run(bucket, prefix, latest, recipients, token)
        return 0

    save_checkpoints, save_stage_excels = artifact_settings()
    collect_only = args.collect_only or resume_module is not None
    run = reserve_run(bucket, prefix)
    state_path = f"{prefix}/runs/{run:02d}"
    stages = dict.fromkeys(PIPELINE_MODULES, "미실행")
    results: dict[str, str] = {}
    notes: list[str] = []
    timings: dict[str, list[datetime]] = {}
    resume_artifacts: list[str] = []

    def progress(event: PipelineProgress) -> None:
        stages[event.module_name] = "성공" if event.status == "completed" else "실행 중"

    def log(line: str) -> None:
        print(line, flush=True)
        record_timing(line, timings, datetime.now(SEOUL))
        record_result(line, results)

    def store_stage_artifacts(module_name: str, run_paths: PipelineRunPaths) -> None:
        if save_checkpoints:
            upload_llm_inputs(bucket, state_path, module_name, run_paths)
            artifacts = build_expected_run_artifacts(run_paths)
            if module_name == RESUME_STAGES["sprinklr"]:
                upload_stage_input(bucket, state_path, artifacts["raw_excel"])
            elif module_name == RESUME_STAGES["raw"]:
                upload_stage_input(bucket, state_path, artifacts["formatted_excel"])
        if save_stage_excels or resume_module is not None:
            uploaded = upload_stage_excels(
                bucket, state_path, module_name, run_paths, require_output=resume_module is not None
            )
            if resume_module is not None:
                resume_artifacts.extend(uploaded)

    def publish_stage(module_name: str, run_paths: PipelineRunPaths) -> None:
        try:
            store_stage_artifacts(module_name, run_paths)
        except Exception as exc:
            raise RuntimeError(f"단계 결과 저장 실패 ({module_name})") from exc

    report: Path | None = None
    failed = False
    previous_checkpoint_prefix = os.environ.get(CHECKPOINT_STORAGE_PREFIX_ENV)
    if save_checkpoints:
        os.environ[CHECKPOINT_STORAGE_PREFIX_ENV] = f"{state_path}/checkpoints"
    else:
        os.environ.pop(CHECKPOINT_STORAGE_PREFIX_ENV, None)
    try:
        if resume_module in (None, RESUME_STAGES["llm"]) and not gemini_api_key():
            notes.append("GEMINI_API_KEY 설정을 확인하세요.")
            raise RuntimeError("Gemini API key missing")
        if resume_module is None:
            result = run_local_campaign_pipeline(
                start,
                end,
                log_callback=log,
                progress_callback=progress,
                artifact_callback=publish_stage if save_checkpoints or save_stage_excels else None,
            )
            run_paths = result.run_paths
            candidate = build_expected_run_artifacts(run_paths)["llm_completed_excel"]
            if not candidate.is_file():
                notes.append("최종 Excel이 생성되지 않았습니다.")
                raise FileNotFoundError(candidate.name)
            report = candidate
        else:
            input_date = end.strftime("%y%m%d")
            source_path = f"{prefix}/runs/{source_run:02d}"
            output_dir = OUTPUT_ROOT / f"cloud-resume-{run:02d}" / input_date
            output_dir.mkdir(parents=True, exist_ok=False)
            stages[resume_module] = "실행 중"
            notes.append(f"재개 대상: {resume_module}, 원본 실행 {source_run:02d}차")
            try:
                run_paths = restore_stage_inputs(
                    bucket, source_path, resume_module, input_date, output_dir,
                    args.allow_missing_llm_checkpoint,
                )
            except (NotFound, ValueError) as exc:
                print(f"재개 입력 복원 실패 ({source_path}): {exc}", flush=True)
                raise
            if save_checkpoints:
                source = stage_input_path(resume_module, run_paths)
                if source is not None:
                    upload_stage_input(bucket, state_path, source)
                if resume_stage == "llm":
                    for stage in ("reaction", "media"):
                        upload_llm_inputs(bucket, state_path, RESUME_STAGES[stage], run_paths)
            checkpoint_env = REQUIRE_LLM_CHECKPOINT_ENV if resume_stage == "llm" else REQUIRE_CHECKPOINT_ENV
            environment_overrides = {} if args.allow_missing_llm_checkpoint else {checkpoint_env: "1"}
            module_inputs = [start_text, end_text] if resume_stage == "sprinklr" else [input_date]
            run_module(
                resume_module,
                module_inputs,
                run_paths,
                log_callback=log,
                artifact_callback=publish_stage,
                environment_overrides=environment_overrides,
            )
            stages[resume_module] = "성공"
    except Exception as exc:
        failed = True
        incomplete = [module for module, status in stages.items() if status == "실행 중"]
        for module in incomplete:
            stages[module] = "실패" if len(incomplete) == 1 else "완료 기록 없음"
        notes.append(f"실패 유형 {type(exc).__name__}. Cloud Run 실행 로그에서 오류와 실패 단계를 확인하세요.")
        print(notes[-1], flush=True)
        active_stages = ", ".join(incomplete)
        print(
            f"실패 상세 ({state_path}, 실행 중 단계: {active_stages or '없음'})",
            file=sys.stderr,
            flush=True,
        )
        traceback.print_exception(exc, file=sys.stderr)
        sys.stderr.flush()
    finally:
        if previous_checkpoint_prefix is None:
            os.environ.pop(CHECKPOINT_STORAGE_PREFIX_ENV, None)
        else:
            os.environ[CHECKPOINT_STORAGE_PREFIX_ENV] = previous_checkpoint_prefix

    with TemporaryDirectory() as scratch:
        status_name = f"{end:%y%m%d}_run_status_{run:02d}.xlsx"
        status_path = Path(scratch) / status_name
        write_status(status_path, period, stages, results, timings, notes)
        files = {status_name: status_path}
        if report is not None:
            report_name = f"{report.stem}_{run:02d}.xlsx"
            published_report = Path(scratch) / report_name
            shutil.copyfile(report, published_report)
            files = {report_name: published_report, **files}

        try:
            for name, path in files.items():
                bucket.blob(f"{prefix}/{name}").upload_from_filename(path, if_generation_match=0)
        except Exception as exc:
            print(f"실행 결과 파일 저장 실패 ({state_path}): {exc}", file=sys.stderr, flush=True)
            if not collect_only:
                notify(recipients, token, f"Weekly Local Campaign Collector {run:02d}차 저장 실패\n조회 기간: {period}\n{type(exc).__name__}")
            raise
        state = "실행 실패. 확인 필요." if failed else "생성 완료. 수집 결과 확인."
        summary = f"Weekly Local Campaign Collector {run:02d}차 {state}\n조회 기간: {period}"
        if notes:
            summary += "\n" + "\n".join(notes)
        manifest_name = "resume.json" if resume_module is not None else "manifest.json"
        manifest = {"files": list(files), "summary": summary, "succeeded": not failed}
        if resume_module is not None:
            manifest.update(
                source_run=source_run, stage=resume_stage, failed=failed, stage_files=resume_artifacts
            )
        bucket.blob(f"{state_path}/{manifest_name}").upload_from_string(
            json.dumps(manifest),
            content_type="application/json",
            if_generation_match=0,
        )
        if not collect_only:
            send_report(bucket, state_path, files, summary, recipients, token)

    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
