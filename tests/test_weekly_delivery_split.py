import json

import pytest

from pipeline_management import weekly_batch
from pipeline_management.checkpoint_utils import (
    CHECKPOINT_STORAGE_PREFIX_ENV,
    PeriodicCheckpoint,
)
from pipeline_management.run_state import create_run, run_numbers
from tests.test_weekly_slack_recipients import FakeBucket, FakeSlack

PREFIX = "weekly/2026-12-09T000000--2026-12-09T235959"


@pytest.fixture
def env(monkeypatch):
    bucket, slack = FakeBucket(), FakeSlack()
    monkeypatch.delenv("CLOUD_RUN_EXECUTION", raising=False)
    monkeypatch.delenv("CLOUD_RUN_TASK_ATTEMPT", raising=False)
    slack.texts = []

    def post(channel, text):
        slack.messages.append(channel)
        slack.texts.append(text)
        return {"ts": "1.0"}

    slack.chat_postMessage = post
    monkeypatch.setattr(weekly_batch, "create_slack_client", lambda token: slack)
    monkeypatch.setattr(weekly_batch.storage, "Client", lambda: type("C", (), {"bucket": lambda self, name: bucket})())
    monkeypatch.setattr(weekly_batch, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("CAMPAIGN_RESULT_BUCKET", "b")
    monkeypatch.setenv("SLACK_RECIPIENT_ID", "U1")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "t")

    def run(*flags, start="2026-12-09 00:00:00", end="2026-12-09 23:59:59"):
        argv = ["weekly_batch", "--start", start, "--end", end, *flags]
        monkeypatch.setattr("sys.argv", argv)
        return weekly_batch.main()

    return bucket, slack, run


def test_collect_only_saves_results_without_slack(env, monkeypatch):
    bucket, slack, run = env
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "")  # 실패해도 보내지 않는다.

    assert run("--collect-only") == 1
    assert f"{PREFIX}/runs/01/report/261209_run_status_01.xlsx" in bucket.store
    assert slack.messages == []


def test_run_numbers_are_scoped_to_exact_start_and_end(env, monkeypatch):
    bucket, _, run = env
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "")

    assert run("--collect-only") == 1
    assert run("--collect-only", start="2026-12-09 00:00:15", end="2026-12-09 23:59:20") == 1
    assert run("--collect-only", start="2026-12-09 09:00:00") == 1
    assert run("--collect-only", end="2026-12-09 23:00:00") == 1

    assert {name for name in bucket.store if name.endswith("/status.json")} == {
        f"{PREFIX}/runs/01/status.json",
        f"{PREFIX}/runs/02/status.json",
        "weekly/2026-12-09T090000--2026-12-09T235959/runs/01/status.json",
        "weekly/2026-12-09T000000--2026-12-09T230059/runs/01/status.json",
    }


def test_weekly_failure_logs_stage_and_exception_chain_to_stderr(env, monkeypatch, capsys):
    bucket, slack, run = env

    def fail_pipeline(*args, progress_callback, **kwargs):
        progress_callback(weekly_batch.PipelineProgress(5, 5, "llm_analysis_pipeline.py", "started"))
        try:
            raise ValueError("Gemini response parsing failed")
        except ValueError as exc:
            raise RuntimeError("LLM stage failed") from exc

    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "configured")
    monkeypatch.setattr(weekly_batch, "run_local_campaign_pipeline", fail_pipeline)

    assert run("--collect-only") == 1
    captured = capsys.readouterr()
    assert f"{PREFIX}/runs/01" in captured.err
    assert "llm_analysis_pipeline.py" in captured.err
    assert "Traceback (most recent call last)" in captured.err
    assert "ValueError: Gemini response parsing failed" in captured.err
    assert "RuntimeError: LLM stage failed" in captured.err
    assert "실패 유형 RuntimeError" in captured.out
    status = json.loads(bucket.store[f"{PREFIX}/runs/01/status.json"])
    assert "Gemini response parsing failed" not in status["summary"]
    assert status["failures"][0]["reason"] == "RuntimeError: LLM stage failed"
    assert slack.messages == []


def finished_run(bucket, state, summary, files, prefix=PREFIX):
    run = create_run(bucket, prefix, "x")
    for name in files:
        bucket.store[f"{run.path}/{name}"] = "file"
    run.data.update(state=state, summary=summary, files=files)
    run.save()


def test_deliver_sends_latest_successful_run_once(env):
    bucket, slack, run = env
    finished_run(bucket, "succeeded", "run 1", ["report/campaign_01.xlsx"])
    finished_run(bucket, "succeeded", "run 2", ["report/campaign_02.xlsx"])
    finished_run(bucket, "failed", "run 3", ["report/status_03.xlsx"])
    create_run(bucket, PREFIX, "still running")

    assert run("--deliver") == 0
    assert run("--deliver") == 0
    assert slack.texts == ["run 2"]
    assert slack.uploads == [("D-U1", "campaign_02.xlsx")]


def test_checkpoint_upload_error_preserves_previous_remote_snapshot(
    env, monkeypatch, tmp_path, capsys
):
    bucket, _, _ = env
    prefix = f"{PREFIX}/runs/01/2_raw"
    monkeypatch.setenv(CHECKPOINT_STORAGE_PREFIX_ENV, prefix)
    path = tmp_path / "checkpoint.json"
    checkpoint = PeriodicCheckpoint(path, "input")
    assert checkpoint.maybe_save(lambda: {"results": [1]}, force=True)
    remote_before = bucket.store[f"{prefix}/checkpoint.tar"]

    def unavailable(*args, **kwargs):
        raise OSError("upload interrupted")

    monkeypatch.setattr(type(bucket.blob("x")), "upload_from_filename", unavailable)
    assert checkpoint.maybe_save(lambda: {"results": [1, 2]}, force=True)
    assert json.loads(path.read_text(encoding="utf-8"))["results"] == [1, 2]
    assert bucket.store[f"{prefix}/checkpoint.tar"] == remote_before
    assert "버킷 저장 실패" in capsys.readouterr().err


def test_deliver_without_results_notifies_and_succeeds(env):
    bucket, slack, run = env

    assert run("--deliver") == 0
    assert "수집 결과 없음" in slack.texts[0]
    assert run_numbers(bucket, PREFIX) == []


def test_deliver_does_not_select_success_from_a_different_period(env):
    bucket, slack, run = env
    finished_run(
        bucket,
        "succeeded",
        "other period",
        ["report/campaign_01.xlsx"],
        prefix="weekly/2026-12-09T090000--2026-12-09T235959",
    )

    assert run("--deliver") == 0
    assert "수집 결과 없음" in slack.texts[0]
    assert slack.uploads == []


def test_vertex_run_does_not_require_api_key(env, monkeypatch):
    _, _, run = env
    started = []
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "")
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")

    def stop_pipeline(*args, **kwargs):
        started.append(True)
        raise RuntimeError("stop after the key check")

    monkeypatch.setattr(weekly_batch, "run_local_campaign_pipeline", stop_pipeline)

    run("--collect-only")

    assert started == [True]
