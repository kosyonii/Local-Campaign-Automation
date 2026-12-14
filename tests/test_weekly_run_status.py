from datetime import datetime

import openpyxl

from pipeline_management import weekly_batch
from pipeline_management.run_report import write_run_status


def test_stage_results_come_from_module_logs():
    results = {}
    for line in [
        "Writing data to Excel... sheet=Raw Data_원문, rows=5",
        "Writing data to Excel... sheet=Raw Data_전략법인, rows=12",
        "Processed rows: 16",
        "게시물 단위 처리 상태 요약: {'ready': 10, 'llm_url_ready': 4, 'ready_no_native_media': 2, 'failed': 1}",
        "[댓글 추출 완료] 총 16건 | 추출 12건 | 미추출 4건",
        "  - IG: 7건 | 추출 5건",
        "Processed rows: 99",  # 댓글 단계의 같은 형식 로그는 무시한다.
        "API 처리 상태 요약: {'success': 14, 'api_failed': 1, 'skipped': 2}",
    ]:
        weekly_batch.record_result(line, results)

    assert results == {
        "sprinklr_export_excel.py": "게시물 17건",
        "raw_to_processed.py": "정리 16건",
        "media_extractor.py": "파일 10건, YouTube 링크 4건, 미디어 없음 2건, 기타 1건",
        "consumer_reaction_url.py": "16건 중 12건 추출, 4건 미추출",
        "llm_analysis_pipeline.py": "14건 성공, 1건 실패, 2건 건너뜀",
    }

NOW = datetime(2026, 12, 14, 2, 0, 0, tzinfo=weekly_batch.SEOUL)
LLM = "llm_analysis_pipeline.py"


def stage(state="pending", attempts=0, result=None, started=None, finished=None):
    return {
        "state": state,
        "attempts": attempts,
        "result": result,
        "started_at": started,
        "finished_at": finished,
        "files": [],
    }


def status(llm, failures=(), state="succeeded", attempt=2):
    return {
        "attempt": attempt,
        "attempt_started_at": "2026-12-14 01:30:00",
        "state": state,
        "stages": {"raw_to_processed.py": stage(), LLM: llm},
        "failures": list(failures),
    }


def rows_of(tmp_path, data, notes=(), now=NOW, timeout=7200):
    path = tmp_path / "status.xlsx"
    write_run_status(path, "period", data, list(notes), now, timeout)
    sheet = openpyxl.load_workbook(path).active
    return [tuple(row) for row in sheet.iter_rows(min_row=3, values_only=True)]


def trimmed(rows):
    result = []
    for row in rows:
        values = list(row)
        while values and values[-1] is None:
            values.pop()
        result.append(tuple(values))
    return result


def test_run_status_shows_attempts_and_retry_records(tmp_path):
    failure = {
        "attempt": 1,
        "module": LLM,
        "started_at": "2026-12-14 01:21:00",
        "error_type": "RuntimeError",
        "reason": "ValueError: x",
    }
    data = status(
        stage("done", 2, "359건 성공", "2026-12-14 01:30:00", "2026-12-14 01:45:00"), [failure]
    )

    rows = trimmed(rows_of(tmp_path, data, notes=["확인하세요."]))

    assert rows == [
        ("단계", "상태", "시도", "결과", "시작시간", "종료시간", "소요시간"),
        ("raw_to_processed.py", "미실행"),
        (LLM, "성공", 2, "359건 성공", "2026-12-14 01:30:00", "2026-12-14 01:45:00", "0:15:00"),
        (),
        ("재시도 기록",),
        ("시도", "단계", "시작", "실패 유형", "실패 사유"),
        ("1번째", LLM, "2026-12-14 01:21:00", "RuntimeError", "ValueError: x"),
        (),
        ("확인 및 조치",),
        ("확인하세요.",),
    ]


def test_run_status_without_failures_has_no_retry_section(tmp_path):
    data = status(stage("done", 1, None, "2026-12-14 01:30:00", "2026-12-14 01:30:05"), attempt=1)

    rows = trimmed(rows_of(tmp_path, data))

    assert ("재시도 기록",) not in rows


def test_control_characters_from_logs_do_not_break_the_sheet(tmp_path):
    failure = {
        "attempt": 1,
        "module": None,
        "started_at": None,
        "error_type": None,
        "reason": "ERROR: \x1b[0;31mboom",
    }

    rows = trimmed(rows_of(tmp_path, status(stage(), [failure])))

    assert rows[-1] == ("1번째", "-", None, "-", "ERROR: [0;31mboom")


def test_running_stage_older_than_timeout_is_reported_as_interrupted(tmp_path):
    data = status(stage("running", 2, None, "2026-12-14 01:40:00"), state="running")
    original = {key: dict(value) for key, value in data["stages"].items()}

    rows = trimmed(rows_of(tmp_path, data, timeout=1200))

    assert rows[2][:3] == (LLM, "실패", 2)
    assert rows[-1] == ("2번째", LLM, "2026-12-14 01:40:00", "-", "원인 기록 없이 중단")
    assert data["stages"] == original and data["failures"] == []


def test_running_stage_within_timeout_stays_running(tmp_path):
    data = status(stage("running", 1, None, "2026-12-14 01:40:00"), state="running")

    rows = trimmed(rows_of(tmp_path, data))

    assert rows[2][:2] == (LLM, "실행 중")
    assert ("재시도 기록",) not in rows


def test_attempt_that_died_between_stages_is_recorded(tmp_path):
    data = status(stage(), state="running")

    rows = trimmed(rows_of(tmp_path, data, timeout=600))

    assert rows[-1] == ("2번째", "-", "2026-12-14 01:30:00", "-", "원인 기록 없이 중단")
