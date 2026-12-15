from datetime import datetime

import pytest

from pipeline_management.run_state import (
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
)
from tests.test_weekly_slack_recipients import FakeBucket

NOW = datetime(2026, 12, 14, 1, 0, 0)
LATER = datetime(2026, 12, 14, 1, 21, 0)
LLM = "llm_analysis_pipeline.py"


@pytest.fixture
def bucket():
    return FakeBucket()


def test_second_writer_takes_over(bucket):
    first = create_run(bucket, "p", "exec-a")
    second = load_run(bucket, "p", 1)
    start_attempt(second, "exec-b", NOW)

    with pytest.raises(RunTakenOver):
        stage_started(first, "raw_to_processed.py", NOW)


def test_new_attempt_records_silently_killed_stage(bucket):
    state = create_run(bucket, "p", "exec-a")
    start_attempt(state, "exec-a", NOW)
    stage_started(state, LLM, NOW)
    start_attempt(state, "exec-a", LATER)

    assert state.data["attempt"] == 2
    assert state.data["stages"][LLM]["state"] == "failed"
    assert state.data["failures"] == [
        {
            "attempt": 1,
            "module": LLM,
            "started_at": "2026-12-14 01:00:00",
            "error_type": None,
            "reason": "원인 기록 없이 중단",
        }
    ]


def test_stage_progress_is_persisted(bucket):
    state = create_run(bucket, "p", "exec-a")
    start_attempt(state, "exec-a", NOW)
    stage_started(state, "raw_to_processed.py", NOW)
    stage_done(state, "raw_to_processed.py", LATER, None, ["2_raw/a.xlsx"])
    stage_result(state, "raw_to_processed.py", "정리 3건")
    stage_started(state, LLM, LATER)
    stage_failed(state, LLM, LATER, "RuntimeError", "ValueError: x")
    stage_failed(state, None, LATER, "NotFound", "missing")

    saved = load_run(bucket, "p", 1).data

    assert list(saved["stages"])[0] == "sprinklr_export_excel.py"
    assert saved["stages"]["raw_to_processed.py"] == {
        "state": "done",
        "attempts": 1,
        "started_at": "2026-12-14 01:00:00",
        "finished_at": "2026-12-14 01:21:00",
        "result": "정리 3건",
        "files": ["2_raw/a.xlsx"],
    }
    assert saved["stages"][LLM]["state"] == "failed"
    assert [f["module"] for f in saved["failures"]] == [LLM, None]
    assert saved["failures"][1]["started_at"] == "2026-12-14 01:00:00"  # 시도 시작 시각


def test_numbering_continues_after_legacy_runs(bucket):
    bucket.store["p/runs/02/manifest.json"] = "{}"

    assert create_run(bucket, "p", "x").number == 3
    assert load_run(bucket, "p", 2) is None
    assert run_numbers(bucket, "p") == [2, 3]


def test_run_is_found_by_execution(bucket):
    create_run(bucket, "p", "exec-a")
    create_run(bucket, "p", "exec-b")

    assert find_run(bucket, "p", "exec-a").number == 1
    assert find_run(bucket, "p", "exec-b").path == "p/runs/02"
    assert find_run(bucket, "p", "exec-c") is None
