import argparse
import json
import os
import re
import sys
import traceback
from collections.abc import Callable
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from google.api_core.exceptions import NotFound
from google.cloud import storage
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from slack_sdk.http_retry.builtin_handlers import RateLimitErrorRetryHandler

from .checkpoint_utils import CHECKPOINT_STORAGE_PREFIX_ENV
from .failure_info import ModuleExecutionError, mask_secrets
from .gemini_client import gemini_api_key, use_vertex
from .pipeline_run_paths import MEDIA_ROOT, OUTPUT_ROOT, PROJECT_ROOT, PipelineRunPaths
from .pipeline_service import (
    PipelineProgress,
    build_expected_run_artifacts,
    normalize_pipeline_datetimes,
    run_local_campaign_pipeline,
)
from .run_report import write_run_status
from .run_state import (
    RunState,
    RunTakenOver,
    create_run,
    find_run,
    load_run,
    run_numbers,
    stage_done,
    stage_failed,
    stage_result,
    stage_started,
    start_attempt,
    taken_over,
)
from .settings import load_config_section
from .stage_store import (
    REPORT_DIR,
    STAGE_DIRS,
    restore_checkpoint,
    restore_outputs,
    upload_outputs,
)

SEOUL = ZoneInfo("Asia/Seoul")
YOUTUBE_KEY_MISSING = "YouTube API 키 없음"
# Slack이 ok:false로 답해도 일부가 처리됐을 수 있는 서버 쪽 오류
SLACK_UNCERTAIN_ERRORS = {"internal_error", "fatal_error", "request_timeout", "service_unavailable"}

def previous_week(now: datetime) -> tuple[datetime, datetime]:
    today = now.astimezone(SEOUL).date()
    monday = today - timedelta(days=today.weekday())
    return (
        datetime.combine(monday - timedelta(days=7), time.min),
        datetime.combine(monday - timedelta(days=1), time(23, 59, 59)),
    )


def record_result(line: str, results: dict[str, str]) -> None:
    # 각 모듈이 출력하는 요약 로그를 실행 상태 표의 '결과' 칸으로 옮긴다.
    counts = {key: int(value) for key, value in re.findall(r"'(\w+)': (\d+)", line)}
    if match := re.match(r"\[Sprinklr 저장 완료\] (게시물 \d+건)", line):
        results["sprinklr_export_excel.py"] = match[1]
    elif line.startswith("Processed rows: "):
        # 댓글 단계도 같은 형식을 출력하므로 먼저 실행되는 정리 단계 값만 남긴다.
        results.setdefault("raw_to_processed.py", f"정리 {line.removeprefix('Processed rows: ')}건")
    elif match := re.match(r"\[댓글 단계 결과\] 총 (\d+)건 \| 추출 (\d+)건", line):
        total, found = map(int, match.groups())
        text = f"{total}건 중 {found}건 추출, {total - found}건 미추출"
        if YOUTUBE_KEY_MISSING in line:
            text += f", {YOUTUBE_KEY_MISSING}"
        results["consumer_reaction_url.py"] = text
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
    elif match := re.match(r"\[4/4\] 완료: (\d+/\d+)개 이미지 / 확인 필요 (\d+)개", line):
        results["thumbnail_inserter.py"] = f"이미지 {match[1]}개, 확인 필요 {match[2]}개"


def create_slack_client(token: str) -> WebClient:
    client = WebClient(token=token)
    # 429는 Slack이 요청을 처리하지 않은 것이므로 다시 보내도 중복되지 않는다.
    # 5xx는 이미 전달됐을 수 있어 자동 재시도하지 않는다(--resend-run 사용).
    client.retry_handlers.append(RateLimitErrorRetryHandler(max_retry_count=3))
    return client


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


def rejected_by_slack(exc: SlackApiError) -> bool:
    """Slack이 요청을 처리하지 않았다고 확실히 답한 경우."""
    status = exc.response.status_code
    return status == 429 or (
        status == 200 and exc.response.get("error") not in SLACK_UNCERTAIN_ERRORS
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

    def send_pending(name: str, send: Callable[[], Any]) -> Any:
        # 갔는지 알 수 없는 실패는 pending을 남겨 중복 발송을 막는다.
        state["pending"] = name
        save_state()
        try:
            response = send()
        except SlackApiError as exc:
            if rejected_by_slack(exc):
                del state["pending"]
                save_state()
            raise
        del state["pending"]
        return response

    if "message_ts" not in state:
        dm = client.conversations_open(users=recipient)["channel"]["id"]
        state["channel"] = dm
        message = send_pending(
            "message", lambda: client.chat_postMessage(channel=dm, text=summary)
        )
        state["message_ts"] = message["ts"]
        save_state()
    for name, path in files.items():
        if name in state["sent"]:
            continue
        send_pending(
            name,
            lambda: client.files_upload_v2(
                channel=state["channel"],
                thread_ts=state["message_ts"],
                file=str(path),
                title=name,
                request_file_info=False,
            ),
        )
        state["sent"].append(name)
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


def cloud_settings() -> tuple[int, int]:
    section = load_config_section("cloud")
    return int(section["max_retries"]), int(section["task_timeout_seconds"])


def latest_successful_run(bucket: storage.Bucket, prefix: str) -> RunState | None:
    for number in reversed(run_numbers(bucket, prefix)):
        state = load_run(bucket, prefix, number)
        if state is not None and state.data["state"] == "succeeded":
            return state
    return None


def send_run(
    bucket: storage.Bucket,
    state: RunState,
    state_path: str,
    names: list[str],
    summary: str,
    recipients: list[str],
    token: str,
) -> None:
    with TemporaryDirectory() as scratch:
        files = {Path(name).name: Path(scratch) / Path(name).name for name in names}
        for name in names:
            bucket.blob(f"{state.path}/{name}").download_to_filename(files[Path(name).name])
        send_report(bucket, state_path, files, summary, recipients, token)


def deliver_run(
    bucket: storage.Bucket, state: RunState, recipients: list[str], token: str
) -> None:
    send_run(
        bucket, state, state.path, state.data["files"], state.data["summary"], recipients, token
    )


def status_file_name(end: datetime, number: int) -> str:
    return f"{end:%y%m%d}_run_status_{number:02d}.xlsx"


def status_sheet_path(
    bucket: storage.Bucket, state: RunState, period: str, end: datetime
) -> str:
    """차수의 run_status 객체 이름. 확정 때 만든 것이 없으면 status.json으로 만든다."""
    name = f"{REPORT_DIR}/{status_file_name(end, state.number)}"
    if name in state.data["files"]:
        return name
    _, timeout_seconds = cloud_settings()
    with TemporaryDirectory() as scratch:
        path = Path(scratch) / Path(name).name
        # 실행 중일 수 있으므로 status.json은 고치지 않는다.
        write_run_status(path, period, state.data, [], datetime.now(SEOUL), timeout_seconds)
        bucket.blob(f"{state.path}/{name}").upload_from_filename(path)
    return name


def deliver_latest(
    bucket: storage.Bucket,
    prefix: str,
    period: str,
    end: datetime,
    execution: str,
    recipients: list[str],
    token: str,
) -> None:
    state = latest_successful_run(bucket, prefix)
    if state is not None:
        deliver_run(bucket, state, recipients, token)
        return
    text = f"Weekly Local Campaign Collector 수집 결과 없음. 확인 필요.\n조회 기간: {period}"
    numbers = run_numbers(bucket, prefix)
    states = (load_run(bucket, prefix, number) for number in reversed(numbers))
    latest = next((found for found in states if found is not None), None)
    # 같은 실행의 재시도는 알림을 반복하지 않고, 새로 실행하면 다시 알린다.
    if latest is None:
        send_report(bucket, f"{prefix}/no-result/{execution}", {}, text, recipients, token)
        return
    name = status_sheet_path(bucket, latest, period, end)
    send_run(bucket, latest, f"{latest.path}/no-result/{execution}", [name], text, recipients, token)


def archive_delivery_records(bucket: storage.Bucket, state: RunState) -> None:
    # 실패 알림이 나간 차수를 다시 돌리면 결과는 새 메시지로 보낸다.
    for blob in list(bucket.list_blobs(prefix=f"{state.path}/delivery-")):
        if ".previous-" in blob.name:
            continue
        archived = f"{blob.name.removesuffix('.json')}.previous-{state.data['attempt']}.json"
        bucket.blob(archived).upload_from_string(
            blob.download_as_text(), content_type="application/json"
        )
        blob.delete()


def run_stages(
    bucket: storage.Bucket,
    state: RunState,
    start: datetime,
    end: datetime,
    run_paths: PipelineRunPaths,
    notes: list[str],
) -> None:
    """끝난 단계는 내려받아 건너뛰고 남은 단계를 실행한다."""
    stages = state.data["stages"]
    done = [module for module, stage in stages.items() if stage["state"] == "done"]
    # 끝난 단계의 값을 먼저 채워, 댓글 단계의 출력이 정리 단계 결과를 덮지 않게 한다.
    results = {module: stages[module]["result"] for module in done}

    def now() -> datetime:
        return datetime.now(SEOUL)

    def log(line: str) -> None:
        print(line, flush=True)
        before = dict(results)
        record_result(line, results)
        for module, result in results.items():
            if before.get(module) != result:
                stage_result(state, module, result)

    def progress(event: PipelineProgress) -> None:
        if event.status == "started":
            stage_started(state, event.module_name, now())

    def publish_stage(module: str, paths: PipelineRunPaths) -> None:
        if (
            module == "llm_analysis_pipeline.py"
            and not build_expected_run_artifacts(paths)["llm_completed_excel"].is_file()
        ):
            notes.append("최종 Excel이 생성되지 않았습니다.")
        files = upload_outputs(bucket, state.path, module, paths)
        stage_done(state, module, now(), results.get(module), files)

    def fail_stage(error: ModuleExecutionError) -> None:
        stage_failed(state, error.module_name, now(), "RuntimeError", error.reason)

    def stage_environment(module: str) -> dict[str, str]:
        return {CHECKPOINT_STORAGE_PREFIX_ENV: f"{state.path}/{STAGE_DIRS[module]}"}

    if "llm_analysis_pipeline.py" not in done and not use_vertex() and not gemini_api_key():
        notes.append("GEMINI_API_KEY 설정을 확인하세요.")
        raise RuntimeError("Gemini API key missing")
    restore_outputs(bucket, state.path, stages, run_paths)
    for module in STAGE_DIRS:
        if module not in done:
            restore_checkpoint(bucket, state.path, module, run_paths)
    run_local_campaign_pipeline(
        start,
        end,
        log_callback=log,
        progress_callback=progress,
        artifact_callback=publish_stage,
        run_paths=run_paths,
        skip_modules=done,
        module_environment=stage_environment,
        failure_callback=fail_stage,
    )


def record_failure(state: RunState, exc: Exception, notes: list[str]) -> None:
    # 모듈 종료 코드로 죽은 단계는 failure_callback이 이미 기록했다.
    error_type = "RuntimeError" if isinstance(exc, ModuleExecutionError) else type(exc).__name__
    reason = mask_secrets(f"{type(exc).__name__}: {exc}")[:200]
    running = [m for m, stage in state.data["stages"].items() if stage["state"] == "running"]
    print(
        f"실패 상세 ({state.path}, 실행 중 단계: {', '.join(running) or '없음'})",
        file=sys.stderr,
        flush=True,
    )
    traceback.print_exception(exc, file=sys.stderr)
    sys.stderr.flush()
    for module in running:
        stage_failed(state, module, datetime.now(SEOUL), error_type, reason)
    attempt = state.data["attempt"]
    if not running and not any(f["attempt"] == attempt for f in state.data["failures"]):
        stage_failed(state, None, datetime.now(SEOUL), error_type, reason)
    notes.append(f"실패 유형 {error_type}. Cloud Run 실행 로그에서 오류와 실패 단계를 확인하세요.")
    print(notes[-1], flush=True)


def publish_result(
    bucket: storage.Bucket,
    state: RunState,
    period: str,
    end: datetime,
    failed: bool,
    notes: list[str],
) -> None:
    """run_status를 올리고 차수를 성공이나 실패로 확정한다."""
    _, timeout_seconds = cloud_settings()
    name = f"{REPORT_DIR}/{status_file_name(end, state.number)}"
    files = [name]
    if not failed:
        report = next(
            file
            for file in state.data["stages"]["llm_analysis_pipeline.py"]["files"]
            if file.startswith(f"{REPORT_DIR}/")
        )
        # 이미지 삽입에 실패하면 이미지 없는 LLM 결과를 보낸다.
        thumbnail = state.data["stages"]["thumbnail_inserter.py"]
        if thumbnail["state"] == "done":
            report = thumbnail["files"][0]
        else:
            notes.append("썸네일 삽입에 실패해 이미지 없는 엑셀을 보냅니다.")
        files = [report, name]
    reaction = state.data["stages"].get("consumer_reaction_url.py", {})
    if YOUTUBE_KEY_MISSING in (reaction.get("result") or ""):
        notes.append("YOUTUBE_DATA_API_KEY가 없어 YouTube 댓글 링크가 빠졌습니다.")
    state.data["state"] = "failed" if failed else "succeeded"
    with TemporaryDirectory() as scratch:
        path = Path(scratch) / Path(name).name
        write_run_status(path, period, state.data, notes, datetime.now(SEOUL), timeout_seconds)
        bucket.blob(f"{state.path}/{name}").upload_from_filename(path)
    text = "실행 실패. 확인 필요." if failed else "생성 완료. 수집 결과 확인."
    summary = f"Weekly Local Campaign Collector {state.number:02d}차 {text}\n조회 기간: {period}"
    if notes:
        summary += "\n" + "\n".join(notes)
    state.data.update(summary=summary, files=files)
    state.save()


def run_attempt(
    bucket: storage.Bucket,
    state: RunState,
    start: datetime,
    end: datetime,
    period: str,
    execution: str,
    is_last: bool,
    notify_failure: Callable[[str], None],
) -> bool:
    """한 번의 시도를 실행한다. 차수가 확정되지 않았으면 False."""
    start_attempt(state, execution, datetime.now(SEOUL))
    input_date = end.strftime("%y%m%d")
    run_paths = PipelineRunPaths(
        input_date=input_date,
        run_number=state.number,
        output_dir=OUTPUT_ROOT / "cloud-runs" / f"{input_date}_{state.number}차",
        media_dir=MEDIA_ROOT / "cloud-runs" / f"{input_date}_{state.number}차",
    )
    notes: list[str] = []
    failed = False
    try:
        run_stages(bucket, state, start, end, run_paths, notes)
    except RunTakenOver:
        raise
    except Exception as exc:
        failed = True
        record_failure(state, exc, notes)
    if failed and not is_last:
        return False
    try:
        publish_result(bucket, state, period, end, failed, notes)
    except RunTakenOver:
        raise
    except Exception as exc:
        print(f"실행 결과 파일 저장 실패 ({state.path}): {exc}", file=sys.stderr, flush=True)
        if is_last:
            notify_failure(
                f"Weekly Local Campaign Collector {state.number:02d}차 저장 실패\n"
                f"조회 기간: {period}\n{type(exc).__name__}"
            )
        raise
    return True


def main() -> int:
    load_dotenv(PROJECT_ROOT / ".env")
    parser = argparse.ArgumentParser(description="Run and publish the weekly campaign report")
    parser.add_argument("--start")
    parser.add_argument("--end")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resend-run", type=int, help="Retry Slack delivery for a published run")
    mode.add_argument("--deliver", action="store_true", help="Send the latest successful run")
    mode.add_argument("--resume-run", type=int, help="Finish an unsuccessful run and send it")
    parser.add_argument("--collect-only", action="store_true", help="Run and save without sending")
    args = parser.parse_args()
    if args.collect_only and (args.resend_run is not None or args.deliver):
        parser.error("--collect-only cannot be used with --resend-run or --deliver.")
    if bool(args.start) != bool(args.end):
        parser.error("Provide both --start and --end, or omit both.")
    if args.resend_run is not None and args.resend_run < 1:
        parser.error("--resend-run must be a positive integer.")
    if args.resume_run is not None and args.resume_run < 1:
        parser.error("--resume-run must be a positive integer.")

    requested = (args.start, args.end) if args.start else previous_week(datetime.now(SEOUL))
    start, end, start_text, end_text = normalize_pipeline_datetimes(*requested)
    period = f"{start_text} ~ {end_text} KST"
    prefix = f"weekly/{start:%Y-%m-%dT%H%M%S}--{end:%Y-%m-%dT%H%M%S}"
    bucket = storage.Client().bucket(os.environ["CAMPAIGN_RESULT_BUCKET"])
    recipients = parse_recipients(os.environ["SLACK_RECIPIENT_ID"])
    token = os.environ["SLACK_BOT_TOKEN"]
    cloud_execution = os.environ.get("CLOUD_RUN_EXECUTION")
    execution = cloud_execution or f"manual-{uuid4()}"
    attempt = int(os.environ.get("CLOUD_RUN_TASK_ATTEMPT", "0"))

    if args.resend_run is not None:
        state = load_run(bucket, prefix, args.resend_run)
        if state is None or not state.data["files"]:
            print(f"발송할 결과가 없는 차수입니다: {args.resend_run:02d}", file=sys.stderr)
            return 1
        deliver_run(bucket, state, recipients, token)
        return 0
    if args.deliver:
        deliver_latest(bucket, prefix, period, end, execution, recipients, token)
        return 0

    max_retries, _ = cloud_settings()
    # Cloud Run 밖에서는 자동 재시도가 없으므로 한 번의 시도가 마지막이다.
    is_last = not cloud_execution or attempt >= max_retries
    try:
        if args.resume_run is not None:
            state = load_run(bucket, prefix, args.resume_run)
            if state is None:
                print(f"없는 차수입니다: {args.resume_run:02d}", file=sys.stderr)
                return 1
        else:
            state = find_run(bucket, prefix, execution) if attempt > 0 else None
            if state is None:
                state = create_run(bucket, prefix, execution)

        if taken_over(state, execution):
            # 정상 종료해야 Cloud Run이 다시 시작하지 않는다.
            print(f"다른 실행이 넘겨받은 차수라 종료합니다: {state.path}", flush=True)
            return 0

        if args.resume_run is not None:
            if state.data["execution"] != execution:
                if state.data["state"] == "succeeded":
                    print(f"이미 성공한 차수입니다: {args.resume_run:02d}", file=sys.stderr)
                    return 1
                archive_delivery_records(bucket, state)
                state.data.update(state="running", summary="", files=[])

        if state.data["state"] == "running" and not run_attempt(
            bucket, state, start, end, period, execution, is_last,
            lambda text: None if args.collect_only else notify(recipients, token, text),
        ):
            return 1
        if not args.collect_only:
            deliver_run(bucket, state, recipients, token)
    except RunTakenOver as exc:
        print(str(exc), file=sys.stderr, flush=True)
        return 1
    return int(state.data["state"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
