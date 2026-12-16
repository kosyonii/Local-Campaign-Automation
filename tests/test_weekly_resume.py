import json

import openpyxl
import pytest

from data_collection import media_extractor, sprinklr_export_excel
from data_processing import llm_analysis_pipeline, raw_to_processed
from pipeline_management import pipeline_service, weekly_batch
from pipeline_management.checkpoint_utils import CHECKPOINT_STORAGE_PREFIX_ENV
from pipeline_management.failure_info import ModuleExecutionError
from pipeline_management.run_state import load_run, run_numbers
from pipeline_management.stage_store import STAGE_ARTIFACTS
from tests.test_weekly_slack_recipients import FakeBucket, FakeSlack

PREFIX = "weekly/2026-12-07T000000--2026-12-13T235959"
SPRINKLR = "sprinklr_export_excel.py"
RAW = "raw_to_processed.py"
REACTION = "consumer_reaction_url.py"
MEDIA = "media_extractor.py"
LLM = "llm_analysis_pipeline.py"
THUMBNAIL = "thumbnail_inserter.py"
REQUIRED_INPUTS = {
    SPRINKLR: (),
    RAW: ("raw_excel",),
    REACTION: ("formatted_excel",),
    MEDIA: ("raw_excel",),
    LLM: ("formatted_excel", "media_result_excel"),
    THUMBNAIL: ("llm_completed_excel",),
}
# 가짜 단계가 만드는 결과 파일
STAGE_ARTIFACTS_WRITTEN = dict(STAGE_ARTIFACTS)


class Cloud:
    def __init__(self, monkeypatch, tmp_path):
        self.monkeypatch = monkeypatch
        self.tmp_path = tmp_path
        self.bucket = FakeBucket()
        self.slack = FakeSlack()
        self.slack.texts = []
        self.calls = []
        self.environments = {}
        self.run_paths = {}
        self.failing = None
        self.dying = None
        self.containers = 0

        def post(channel, text):
            self.slack.messages.append(channel)
            self.slack.texts.append(text)
            return {"ts": "1.0"}

        self.slack.chat_postMessage = post
        client = type("C", (), {"bucket": lambda _self, name: self.bucket})
        monkeypatch.setattr(weekly_batch.storage, "Client", lambda: client())
        monkeypatch.setattr(weekly_batch, "create_slack_client", lambda token: self.slack)
        monkeypatch.setattr(weekly_batch, "load_dotenv", lambda *a, **k: None)
        monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "configured")
        monkeypatch.setattr(pipeline_service, "run_module", self.run_module)
        monkeypatch.setattr(
            pipeline_service, "ensure_buzz_volume_directories", lambda: (tmp_path, tmp_path)
        )
        monkeypatch.setenv("CAMPAIGN_RESULT_BUCKET", "b")
        monkeypatch.setenv("SLACK_RECIPIENT_ID", "U1")
        monkeypatch.setenv("SLACK_BOT_TOKEN", "t")

    def fail_at(self, module):
        self.failing = module

    def die_at(self, module):
        self.dying = module

    def run(self, *flags, attempt=None, execution="e1"):
        # 시도마다 새 컨테이너처럼 빈 폴더에서 시작한다.
        self.containers += 1
        root = self.tmp_path / f"c{self.containers}"
        self.monkeypatch.setattr(weekly_batch, "OUTPUT_ROOT", root / "output")
        self.monkeypatch.setattr(weekly_batch, "MEDIA_ROOT", root / "media_output")
        if execution is None:
            self.monkeypatch.delenv("CLOUD_RUN_EXECUTION", raising=False)
        else:
            self.monkeypatch.setenv("CLOUD_RUN_EXECUTION", execution)
        self.monkeypatch.setenv("CLOUD_RUN_TASK_ATTEMPT", str(attempt or 0))
        self.monkeypatch.setattr(
            "sys.argv",
            ["weekly_batch", "--start", "2026-12-07 00:00:00", "--end", "2026-12-13 23:59:59", *flags],
        )
        return weekly_batch.main()

    def run_module(
        self,
        module_name,
        module_inputs,
        run_paths,
        *,
        log_callback,
        artifact_callback,
        environment_overrides=None,
        failure_callback=None,
        **kwargs,
    ):
        self.calls.append(module_name)
        self.environments[module_name] = environment_overrides
        self.run_paths[module_name] = run_paths
        log_callback(f"실행 시작: {module_name}")
        artifacts = pipeline_service.build_expected_run_artifacts(run_paths)
        assert all(artifacts[key].is_file() for key in REQUIRED_INPUTS[module_name])
        if module_name == self.dying:
            raise KeyboardInterrupt
        if module_name == self.failing:
            error = ModuleExecutionError(
                "failed", module_name=module_name, return_code=1, reason="ValueError: boom"
            )
            failure_callback(error)
            raise error
        if module_name == RAW:
            log_callback("Processed rows: 3")
        if module_name == THUMBNAIL:
            log_callback("[4/4] 완료: 2/3개 이미지 / 확인 필요 1개")
        for key in STAGE_ARTIFACTS_WRITTEN[module_name]:
            artifacts[key].write_bytes(module_name.encode())
        if module_name == REACTION:
            log_callback("Processed rows: 99")
        if module_name == MEDIA:
            (run_paths.media_dir / "a.png").write_bytes(b"media")
        artifact_callback(module_name, run_paths)

    def run_numbers(self):
        return run_numbers(self.bucket, PREFIX)

    def status(self, number):
        return load_run(self.bucket, PREFIX, number).data

    def report_files(self, number):
        prefix = f"{PREFIX}/runs/{number:02d}/report/"
        return sorted(name.removeprefix(prefix) for name in self.bucket.store if name.startswith(prefix))

    def sheet(self, number, tmp_path):
        name = f"261213_run_status_{number:02d}.xlsx"
        path = tmp_path / name
        path.write_bytes(self.bucket.store[f"{PREFIX}/runs/{number:02d}/report/{name}"])
        rows = openpyxl.load_workbook(path).active.iter_rows(min_row=4, values_only=True)
        return {row[0]: row for row in rows if row[0]}


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    return Cloud(monkeypatch, tmp_path)


def test_retry_continues_same_run_from_failed_stage(cloud, tmp_path):
    cloud.fail_at(LLM)
    assert cloud.run("--collect-only", attempt=0) == 1
    assert cloud.slack.messages == [] and cloud.report_files(1) == []
    assert cloud.environments[LLM] == {CHECKPOINT_STORAGE_PREFIX_ENV: f"{PREFIX}/runs/01/5_llm"}

    cloud.fail_at(None)
    cloud.calls.clear()
    assert cloud.run("--collect-only", attempt=1) == 0

    assert cloud.run_numbers() == [1]
    assert cloud.calls == [LLM, THUMBNAIL]
    status = cloud.status(1)
    assert status["state"] == "succeeded"
    assert status["stages"][RAW]["result"] == "정리 3건"
    assert status["stages"][LLM]["attempts"] == 2
    assert [f["reason"] for f in status["failures"]] == ["ValueError: boom"]
    assert cloud.sheet(1, tmp_path)["1번째"][3:5] == ("RuntimeError", "ValueError: boom")
    assert len(cloud.report_files(1)) == 2
    assert cloud.slack.messages == []

    assert cloud.run("--deliver", execution="e2") == 0
    assert cloud.run("--deliver", execution="e3") == 0
    assert len(cloud.slack.messages) == 1
    report, run_status = [name for _, name in cloud.slack.uploads]
    assert report.endswith("_llm_completed_01.xlsx")
    assert run_status == "261213_run_status_01.xlsx"


def test_third_failure_is_final(cloud, tmp_path):
    cloud.fail_at(MEDIA)
    for attempt in (0, 1, 2):
        assert cloud.run(attempt=attempt) == 1
        assert len(cloud.slack.messages) == (attempt == 2)

    assert cloud.status(1)["state"] == "failed"
    assert cloud.report_files(1) == ["261213_run_status_01.xlsx"]
    assert "실행 실패. 확인 필요." in cloud.slack.texts[0]
    assert "실패 유형 RuntimeError" in cloud.slack.texts[0]
    assert {"1번째", "2번째", "3번째"} <= set(cloud.sheet(1, tmp_path))


def test_run_without_cloud_retries_is_final_at_once(cloud):
    cloud.fail_at(RAW)

    assert cloud.run("--collect-only", execution=None) == 1

    assert cloud.status(1)["state"] == "failed"
    assert cloud.report_files(1) == ["261213_run_status_01.xlsx"]


def test_upload_failure_marks_the_stage_and_is_retried(cloud, monkeypatch):
    real_upload = weekly_batch.upload_outputs

    def broken(bucket, run_path, module, run_paths):
        if module == RAW:
            raise OSError("upload interrupted")
        return real_upload(bucket, run_path, module, run_paths)

    monkeypatch.setattr(weekly_batch, "upload_outputs", broken)
    assert cloud.run("--collect-only", attempt=0) == 1
    stage = cloud.status(1)["stages"][RAW]
    assert stage["state"] == "failed"
    assert cloud.status(1)["failures"][0]["reason"] == "OSError: upload interrupted"

    monkeypatch.setattr(weekly_batch, "upload_outputs", real_upload)
    assert cloud.run("--collect-only", attempt=1) == 0
    assert cloud.calls.count(SPRINKLR) == 1


def test_retry_after_upload_before_status_reruns_stage(cloud, monkeypatch):
    real_done = weekly_batch.stage_done

    def die(state, module, *args):
        if module == RAW:
            raise KeyboardInterrupt
        real_done(state, module, *args)

    monkeypatch.setattr(weekly_batch, "stage_done", die)
    with pytest.raises(KeyboardInterrupt):
        cloud.run("--collect-only", attempt=0)
    assert cloud.status(1)["stages"][RAW]["state"] == "running"

    monkeypatch.setattr(weekly_batch, "stage_done", real_done)
    assert cloud.run("--collect-only", attempt=1) == 0
    assert cloud.calls.count(RAW) == 2 and cloud.calls.count(SPRINKLR) == 1
    assert cloud.status(1)["failures"][0]["reason"] == "원인 기록 없이 중단"


def test_retry_with_all_stages_done_only_writes_report(cloud, monkeypatch):
    real_write = weekly_batch.write_run_status

    def die(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(weekly_batch, "write_run_status", die)
    with pytest.raises(KeyboardInterrupt):
        cloud.run("--collect-only", attempt=0)
    cloud.calls.clear()

    monkeypatch.setattr(weekly_batch, "write_run_status", real_write)
    assert cloud.run("--collect-only", attempt=1) == 0
    assert cloud.calls == []
    assert len(cloud.report_files(1)) == 2
    assert cloud.status(1)["state"] == "succeeded"


def test_legacy_runs_are_ignored(cloud):
    cloud.bucket.store[f"{PREFIX}/runs/01/manifest.json"] = json.dumps(
        {"files": [], "summary": "old", "succeeded": True}
    )

    assert cloud.run("--deliver", execution="e0") == 0
    assert "수집 결과 없음" in cloud.slack.texts[-1]
    assert cloud.run("--collect-only") == 0
    assert cloud.run_numbers() == [1, 2]
    assert cloud.run("--deliver", execution="e2") == 0
    assert "02차 생성 완료" in cloud.slack.texts[-1]


def test_retry_after_slack_failure_does_not_rerun(cloud):
    cloud.slack.failing = {"U1"}
    with pytest.raises(RuntimeError):
        cloud.run(attempt=0)
    cloud.slack.failing = set()
    cloud.calls.clear()

    assert cloud.run(attempt=1) == 0
    assert cloud.calls == []
    assert cloud.slack.messages == ["D-U1"] and len(cloud.slack.uploads) == 2


def test_resume_run_continues_and_sends(cloud):
    cloud.fail_at(LLM)
    for attempt in (0, 1, 2):
        cloud.run(attempt=attempt)
    cloud.fail_at(None)
    cloud.calls.clear()

    assert cloud.run("--resume-run", "1", execution="e2") == 0

    assert cloud.calls == [LLM, THUMBNAIL]
    assert cloud.run_numbers() == [1]
    assert len(cloud.slack.messages) == 2
    assert "01차 생성 완료" in cloud.slack.texts[-1]
    assert f"{PREFIX}/runs/01/delivery-U1.previous-3.json" in cloud.bucket.store


@pytest.mark.parametrize("number", [1, 7])
def test_resume_run_rejects_succeeded_or_missing_run(cloud, number):
    assert cloud.run("--collect-only") == 0
    cloud.calls.clear()

    assert cloud.run("--resume-run", str(number), execution="e2") == 1
    assert cloud.calls == [] and cloud.run_numbers() == [1]


def test_deliver_without_success_attaches_run_status(cloud):
    cloud.die_at(MEDIA)
    with pytest.raises(KeyboardInterrupt):
        cloud.run("--collect-only")
    before = cloud.bucket.store[f"{PREFIX}/runs/01/status.json"]

    assert cloud.run("--deliver", execution="e2") == 0
    assert cloud.run("--deliver", attempt=1, execution="e2") == 0

    assert len(cloud.slack.texts) == 1 and "수집 결과 없음" in cloud.slack.texts[0]
    assert cloud.slack.uploads == [("D-U1", "261213_run_status_01.xlsx")]
    assert cloud.report_files(1) == ["261213_run_status_01.xlsx"]
    assert cloud.bucket.store[f"{PREFIX}/runs/01/status.json"] == before


def test_taken_over_run_stops_without_writing(cloud, monkeypatch):
    real_started = weekly_batch.stage_started

    def take_over(state, module, now):
        other = load_run(cloud.bucket, PREFIX, 1)
        other.data["execution"] = "intruder"
        other.save()
        real_started(state, module, now)

    monkeypatch.setattr(weekly_batch, "stage_started", take_over)

    assert cloud.run() == 1
    assert cloud.status(1)["execution"] == "intruder"
    assert cloud.status(1)["failures"] == [] and cloud.slack.messages == []


def test_missing_final_excel_is_noted(cloud, monkeypatch):
    monkeypatch.setitem(STAGE_ARTIFACTS_WRITTEN, LLM, ("llm_log_excel",))

    assert cloud.run("--collect-only", execution=None) == 1
    assert "최종 Excel이 생성되지 않았습니다." in cloud.status(1)["summary"]


@pytest.mark.parametrize("number", [1, 2])
def test_run_folders_pass_the_stage_module_checks(cloud, monkeypatch, number):
    if number == 2:
        cloud.bucket.store[f"{PREFIX}/runs/01/manifest.json"] = "{}"
    assert cloud.run("--collect-only") == 0
    run_paths = cloud.run_paths[MEDIA]
    for name, value in pipeline_service.build_module_environment(run_paths).items():
        if name.startswith("LOCAL_CAMPAIGN_"):
            monkeypatch.setenv(name, value)

    assert media_extractor.resolve_execution_directories("261213", None, None)[2] == number
    assert llm_analysis_pipeline.resolve_execution_output_dir(None, "261213", True)[2] == number
    raw_to_processed.validate_output_directory_name(run_paths.output_dir, "261213")
    sprinklr_export_excel.validate_output_directory_name(run_paths.output_dir, "261213")


def test_retry_of_taken_over_execution_does_not_start_a_new_run(cloud):
    cloud.die_at(LLM)
    with pytest.raises(KeyboardInterrupt):
        cloud.run(execution="e1")
    cloud.die_at(None)
    assert cloud.run("--resume-run", "1", execution="e2") == 0
    cloud.calls.clear()

    assert cloud.run(attempt=1, execution="e1") == 0

    assert cloud.run_numbers() == [1] and cloud.calls == []
    assert len(cloud.slack.messages) == 1


def test_retry_of_taken_over_resume_does_not_take_the_run_back(cloud):
    cloud.die_at(LLM)
    for execution, flags in (("e1", ()), ("e2", ("--resume-run", "1")), ("e3", ("--resume-run", "1"))):
        with pytest.raises(KeyboardInterrupt):
            cloud.run(*flags, execution=execution)
    cloud.die_at(None)
    cloud.calls.clear()

    assert cloud.run("--resume-run", "1", attempt=1, execution="e2") == 0

    assert cloud.calls == [] and cloud.status(1)["execution"] == "e3"


def test_retry_of_a_resume_keeps_working_on_the_run(cloud):
    cloud.fail_at(LLM)
    assert cloud.run("--collect-only", execution=None) == 1
    assert cloud.run("--resume-run", "1", execution="e2") == 1
    cloud.fail_at(None)

    assert cloud.run("--resume-run", "1", attempt=1, execution="e2") == 0

    assert cloud.run_numbers() == [1] and cloud.status(1)["state"] == "succeeded"


def test_resume_run_can_save_without_sending(cloud):
    cloud.fail_at(LLM)
    assert cloud.run("--collect-only", execution=None) == 1
    cloud.fail_at(None)

    assert cloud.run("--resume-run", "1", "--collect-only", execution="e2") == 0

    assert cloud.status(1)["state"] == "succeeded" and cloud.slack.messages == []
    assert cloud.run("--deliver", execution="e3") == 0
    assert len(cloud.slack.messages) == 1


@pytest.mark.parametrize("flags", [("--deliver",), ("--resend-run", "1")])
def test_collect_only_is_rejected_with_send_only_modes(cloud, flags):
    with pytest.raises(SystemExit):
        cloud.run("--collect-only", *flags)


def test_report_with_images_is_delivered_under_the_same_name(cloud):
    assert cloud.run() == 0

    status = cloud.status(1)
    assert status["stages"][THUMBNAIL]["result"] == "이미지 2/3개, 확인 필요 1개"
    report = status["files"][0]
    assert report.startswith("6_thumbnail/") and report.endswith("_llm_completed_01.xlsx")
    assert cloud.bucket.store[f"{PREFIX}/runs/01/{report}"] == THUMBNAIL.encode()
    assert "이미지 없는" not in cloud.slack.texts[0]


def test_thumbnail_failure_delivers_report_without_images(cloud):
    cloud.fail_at(THUMBNAIL)

    assert cloud.run() == 0

    status = cloud.status(1)
    assert status["state"] == "succeeded"
    assert status["stages"][THUMBNAIL]["state"] == "failed"
    assert status["files"][0].startswith("report/")
    assert "이미지 없는 엑셀" in cloud.slack.texts[0]


def test_run_saved_before_the_thumbnail_stage_existed_can_resume(cloud):
    cloud.fail_at(LLM)
    assert cloud.run("--collect-only", attempt=0) == 1
    name = f"{PREFIX}/runs/01/status.json"
    data = json.loads(cloud.bucket.store[name])
    del data["stages"][THUMBNAIL]
    cloud.bucket.blob(name).upload_from_string(json.dumps(data))
    cloud.fail_at(None)

    assert cloud.run("--collect-only", attempt=1) == 0
    assert cloud.status(1)["stages"][THUMBNAIL]["state"] == "done"
