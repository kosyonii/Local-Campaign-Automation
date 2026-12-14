import json
import os
from pathlib import Path

import pytest
from google.api_core.exceptions import NotFound

from pipeline_management import cloud_artifacts, weekly_batch
from pipeline_management.checkpoint_utils import (
    CHECKPOINT_STORAGE_PREFIX_ENV,
    REQUIRE_CHECKPOINT_ENV,
    REQUIRE_LLM_CHECKPOINT_ENV,
    PeriodicCheckpoint,
    checkpoint_json_path,
    source_fingerprint,
)
from tests.test_weekly_slack_recipients import FakeBlob, FakeBucket, FakeSlack

PREFIX = "weekly/2026-12-09T000000--2026-12-09T235959"


class Blob(FakeBlob):
    def upload_from_filename(self, path, **kwargs):
        self.store[self.name] = Path(path).read_bytes()

    def exists(self):
        return self.name in self.store

    def download_to_filename(self, path):
        if self.name not in self.store:
            raise NotFound(self.name)
        data = self.store[self.name]
        if isinstance(data, str):
            data = data.encode()
        Path(path).write_bytes(data)


class Bucket(FakeBucket):
    def blob(self, name):
        return Blob(self.store, name, self.generations, self.lock)

    def list_blobs(self, prefix):
        return [self.blob(name) for name in list(self.store) if name.startswith(prefix)]


@pytest.fixture
def env(monkeypatch):
    bucket, slack = Bucket(), FakeSlack()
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
    assert f"{PREFIX}/runs/01/manifest.json" in bucket.store
    assert slack.messages == []


def test_run_numbers_are_scoped_to_exact_start_and_end(env, monkeypatch):
    bucket, _, run = env
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "")

    assert run("--collect-only") == 1
    assert run("--collect-only", start="2026-12-09 00:00:15", end="2026-12-09 23:59:20") == 1
    assert run("--collect-only", start="2026-12-09 09:00:00") == 1
    assert run("--collect-only", end="2026-12-09 23:00:00") == 1

    assert {
        name for name in bucket.store if name.endswith("/reservation.json")
    } == {
        f"{PREFIX}/runs/01/reservation.json",
        f"{PREFIX}/runs/02/reservation.json",
        "weekly/2026-12-09T090000--2026-12-09T235959/runs/01/reservation.json",
        "weekly/2026-12-09T000000--2026-12-09T230059/runs/01/reservation.json",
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
    manifest = json.loads(bucket.store[f"{PREFIX}/runs/01/manifest.json"])
    assert "Gemini response parsing failed" not in manifest["summary"]
    assert slack.messages == []


@pytest.mark.parametrize("checkpoint_exists", [True, False])
def test_resume_restores_original_inputs_and_runs_only_llm(
    env, monkeypatch, tmp_path, checkpoint_exists
):
    bucket, slack, run = env
    original = weekly_batch.PipelineRunPaths("261209", 1, tmp_path / "input", tmp_path / "261209")
    original.output_dir.mkdir()
    original.media_dir.mkdir()
    media_file = original.media_dir / "image.png"
    media_file.write_bytes(b"media")
    artifacts = weekly_batch.build_expected_run_artifacts(original)
    source = artifacts["media_result_excel"]
    source.write_bytes(b"input")
    artifacts["formatted_excel"].write_bytes(b"target")
    fingerprint = source_fingerprint(source)
    state = f"{PREFIX}/runs/01"
    bucket.store[f"{state}/reservation.json"] = "{}"
    cloud_artifacts.upload_llm_inputs(bucket, state, "media_extractor.py", original)
    cloud_artifacts.upload_llm_inputs(bucket, state, "consumer_reaction_url.py", original)
    media_file.unlink()
    original.media_dir.rmdir()
    checkpoint = checkpoint_json_path(source, "llm")
    if checkpoint_exists:
        bucket.store[f"{state}/checkpoints/{checkpoint.name}"] = b"checkpoint"

    monkeypatch.setattr(cloud_artifacts, "MEDIA_ROOT", tmp_path)
    monkeypatch.setattr(weekly_batch, "OUTPUT_ROOT", tmp_path / "output")
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "configured")
    calls = []

    def run_llm(module, inputs, run_paths, *, environment_overrides, artifact_callback, **kwargs):
        calls.append(module)
        restored = weekly_batch.build_expected_run_artifacts(run_paths)
        restored_source = restored["media_result_excel"]
        assert inputs == ["261209"]
        assert environment_overrides == {REQUIRE_LLM_CHECKPOINT_ENV: "1"}
        assert restored_source.read_bytes() == b"input"
        assert source_fingerprint(restored_source) == fingerprint
        assert checkpoint_json_path(restored_source, "llm").read_bytes() == b"checkpoint"
        assert media_file.read_bytes() == b"media"
        assert restored["formatted_excel"].read_bytes() == b"target"
        restored["llm_completed_excel"].write_bytes(b"report")
        artifact_callback(module, run_paths)

    monkeypatch.setattr(weekly_batch, "run_module", run_llm)
    assert run("--resume-llm-run", "1") == (0 if checkpoint_exists else 1)
    assert calls == (["llm_analysis_pipeline.py"] if checkpoint_exists else [])
    assert slack.uploads == []
    assert weekly_batch.latest_published_run(bucket, PREFIX) is None


def test_llm_resume_can_start_fresh_without_checkpoint_when_allowed(env, monkeypatch, tmp_path):
    bucket, slack, run = env
    original = weekly_batch.PipelineRunPaths("261209", 1, tmp_path / "input", tmp_path / "261209")
    original.output_dir.mkdir()
    original.media_dir.mkdir()
    artifacts = weekly_batch.build_expected_run_artifacts(original)
    artifacts["media_result_excel"].write_bytes(b"input")
    artifacts["formatted_excel"].write_bytes(b"target")
    state = f"{PREFIX}/runs/01"
    bucket.store[f"{state}/reservation.json"] = "{}"
    cloud_artifacts.upload_llm_inputs(bucket, state, "media_extractor.py", original)
    cloud_artifacts.upload_llm_inputs(bucket, state, "consumer_reaction_url.py", original)
    original.media_dir.rmdir()

    monkeypatch.setattr(cloud_artifacts, "MEDIA_ROOT", tmp_path)
    monkeypatch.setattr(weekly_batch, "OUTPUT_ROOT", tmp_path / "output")
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "configured")
    calls = []

    def run_llm(module, inputs, run_paths, *, environment_overrides, artifact_callback, **kwargs):
        calls.append((module, environment_overrides))
        restored = weekly_batch.build_expected_run_artifacts(run_paths)
        assert not checkpoint_json_path(restored["media_result_excel"], "llm").exists()
        restored["llm_completed_excel"].write_bytes(b"report")
        artifact_callback(module, run_paths)

    monkeypatch.setattr(weekly_batch, "run_module", run_llm)
    assert run("--resume-llm-run", "1", "--allow-missing-llm-checkpoint") == 0
    assert calls == [("llm_analysis_pipeline.py", {})]
    assert slack.uploads == []


@pytest.mark.parametrize("stage", ["sprinklr", "raw", "reaction", "media"])
def test_cloud_resume_runs_only_requested_stage(env, monkeypatch, tmp_path, stage):
    bucket, slack, run = env
    module = cloud_artifacts.RESUME_STAGES[stage]
    original = weekly_batch.PipelineRunPaths("261209", 1, tmp_path / "source", tmp_path / "261209")
    original.output_dir.mkdir()
    artifacts = weekly_batch.build_expected_run_artifacts(original)
    raw = artifacts["raw_excel"]
    formatted = artifacts["formatted_excel"]
    state = f"{PREFIX}/runs/01"
    bucket.store[f"{state}/reservation.json"] = "{}"
    source = cloud_artifacts.stage_input_path(module, original)
    fingerprint = None
    if source is not None:
        source.write_bytes(b"input")
        fingerprint = source_fingerprint(source)
        cloud_artifacts.upload_stage_input(bucket, state, source)

    if stage == "sprinklr":
        checkpoint = checkpoint_json_path(raw, "sprinklr")
        workbook = raw.with_name(f".{raw.stem}.checkpoint.xlsx")
        samples = original.output_dir / ".sprinklr_response_samples.partial"
        samples.mkdir()
        (samples / "sample.json").write_text("{}")
        companions = (workbook, samples)
    elif stage == "raw":
        checkpoint = formatted.with_name(f".{formatted.stem}.checkpoint.json")
        companions = (formatted.with_name(f".{formatted.stem}.checkpoint.xlsx"),)
    elif stage == "reaction":
        checkpoint = formatted.with_name(f".{formatted.stem}.reaction_checkpoint.json")
        companions = (formatted.with_name(f".{formatted.stem}.reaction_checkpoint.xlsx"),)
    else:
        checkpoint = checkpoint_json_path(artifacts["media_result_excel"], "media")
        partial = original.output_dir / ".261209.partial"
        partial.mkdir()
        (partial / "asset.png").write_bytes(b"media")
        companions = (partial,)
    checkpoint.write_text("{}")
    for path in companions:
        if not path.is_dir():
            path.write_bytes(b"snapshot")
    cloud_artifacts.upload_checkpoints(f"{state}/checkpoints", (checkpoint, *companions))

    monkeypatch.setattr(cloud_artifacts, "MEDIA_ROOT", tmp_path / "media")
    monkeypatch.setattr(weekly_batch, "OUTPUT_ROOT", tmp_path / "output")
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "")
    calls = []

    def run_single_stage(name, inputs, run_paths, *, artifact_callback, environment_overrides, **kwargs):
        calls.append(name)
        assert environment_overrides == {REQUIRE_CHECKPOINT_ENV: "1"}
        assert inputs == (["2026-12-09 00:00:00", "2026-12-09 23:59:59"] if stage == "sprinklr" else ["261209"])
        assert (run_paths.output_dir / checkpoint.name).is_file()
        if stage == "media":
            assert run_paths.media_dir.is_dir()
            assert (run_paths.media_dir.parent / ".261209.partial" / "asset.png").read_bytes() == b"media"
        else:
            assert all((run_paths.output_dir / path.name).exists() for path in companions)
        restored_source = cloud_artifacts.stage_input_path(name, run_paths)
        if restored_source is not None:
            assert source_fingerprint(restored_source) == fingerprint
        result_key = cloud_artifacts.STAGE_EXCEL_ARTIFACTS[name][-1]
        weekly_batch.build_expected_run_artifacts(run_paths)[result_key].write_bytes(b"result")
        artifact_callback(name, run_paths)

    monkeypatch.setattr(weekly_batch, "run_module", run_single_stage)
    assert run("--resume-run", "1", "--resume-stage", stage) == 0
    assert calls == [module]
    result = json.loads(bucket.store[f"{PREFIX}/runs/02/resume.json"])
    assert result["stage"] == stage and result["failed"] is False
    assert [bucket.store[path] for path in result["stage_files"]] == [b"result"]
    assert weekly_batch.latest_published_run(bucket, PREFIX) is None
    assert slack.uploads == []


def test_deliver_sends_latest_published_run_once(env):
    bucket, slack, run = env
    for number in (1, 2):
        name = f"campaign_llm_completed_{number:02d}.xlsx"
        bucket.store[f"{PREFIX}/{name}"] = "file"
        manifest = {"files": [name], "summary": f"run {number}"}
        if number == 2:
            manifest["succeeded"] = True
        bucket.store[f"{PREFIX}/runs/{number:02d}/manifest.json"] = json.dumps(manifest)
    bucket.store[f"{PREFIX}/runs/03/manifest.json"] = json.dumps(
        {"files": ["status_03.xlsx"], "summary": "failed", "succeeded": False}
    )
    bucket.store[f"{PREFIX}/runs/04/manifest.json"] = json.dumps(
        {"files": ["status_04.xlsx"], "summary": "legacy failure"}
    )
    bucket.store[f"{PREFIX}/runs/05/reservation.json"] = "{}"

    assert run("--deliver") == 0
    assert run("--deliver") == 0
    assert slack.texts == ["run 2"]
    assert slack.uploads == [("D-U1", "campaign_llm_completed_02.xlsx")]


def test_checkpoint_upload_error_preserves_previous_remote_snapshot(
    env, monkeypatch, tmp_path, capsys
):
    bucket, _, _ = env
    prefix = f"{PREFIX}/runs/01/checkpoints"
    monkeypatch.setenv(CHECKPOINT_STORAGE_PREFIX_ENV, prefix)
    path = tmp_path / "checkpoint.json"
    checkpoint = PeriodicCheckpoint(path, "input")
    assert checkpoint.maybe_save(lambda: {"results": [1]}, force=True)
    remote_before = bucket.store[f"{prefix}/{path.name}"]

    def unavailable(*args, **kwargs):
        raise OSError("upload interrupted")

    monkeypatch.setattr(Blob, "upload_from_filename", unavailable)
    assert checkpoint.maybe_save(lambda: {"results": [1, 2]}, force=True)
    assert json.loads(path.read_text(encoding="utf-8"))["results"] == [1, 2]
    assert bucket.store[f"{prefix}/{path.name}"] == remote_before
    assert "버킷 저장 실패" in capsys.readouterr().err


def test_deliver_without_results_notifies_and_fails(env):
    _, slack, run = env

    assert run("--deliver") == 1
    assert "수집 결과 없음" in slack.texts[0]


def test_deliver_does_not_select_success_from_a_different_period(env):
    bucket, slack, run = env
    other_period = "weekly/2026-12-09T090000--2026-12-09T235959"
    bucket.store[f"{other_period}/runs/02/manifest.json"] = json.dumps(
        {"files": ["campaign_llm_completed_02.xlsx"], "summary": "other period", "succeeded": True}
    )

    assert run("--deliver") == 1
    assert "수집 결과 없음" in slack.texts[0]
    assert slack.uploads == []


@pytest.mark.parametrize("enabled", [True, False])
def test_cloud_artifacts_are_configurable_and_survive_pipeline_failure(
    env, monkeypatch, tmp_path, enabled
):
    bucket, slack, run = env
    run_paths = weekly_batch.PipelineRunPaths("261209", 1, tmp_path, tmp_path)
    media_excel = weekly_batch.build_expected_run_artifacts(run_paths)["media_result_excel"]
    checkpoint_path = tmp_path / ".261209_campaign_media_result.llm.checkpoint.json"

    def fail_after_media(*args, artifact_callback, **kwargs):
        media_excel.write_bytes(b"media")
        if artifact_callback is not None:
            artifact_callback("media_extractor.py", run_paths)
        PeriodicCheckpoint(checkpoint_path, "input").maybe_save(
            lambda: {"results": []}, force=True
        )
        raise RuntimeError("LLM failed")

    monkeypatch.delenv(CHECKPOINT_STORAGE_PREFIX_ENV, raising=False)
    monkeypatch.setattr(weekly_batch, "artifact_settings", lambda: (enabled, enabled))
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "configured")
    monkeypatch.setattr(weekly_batch, "run_local_campaign_pipeline", fail_after_media)

    assert run("--collect-only") == 1
    state = f"{PREFIX}/runs/01"
    assert (f"{state}/stages/media_extractor/{media_excel.name}" in bucket.store) == enabled
    assert (f"{state}/checkpoints/{checkpoint_path.name}" in bucket.store) == enabled
    assert checkpoint_path.is_file()
    assert CHECKPOINT_STORAGE_PREFIX_ENV not in os.environ
    assert slack.messages == []
