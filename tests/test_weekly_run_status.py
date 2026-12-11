from datetime import datetime, timedelta

import openpyxl

from pipeline_management import weekly_batch


def test_run_status_records_stage_times(tmp_path):
    started = datetime(2026, 12, 14, 1, 0, 0, tzinfo=weekly_batch.SEOUL)
    timings = {}
    weekly_batch.record_timing("실행 시작: a.py", timings, started)
    weekly_batch.record_timing("실행 시작: b.py", timings, started)
    weekly_batch.record_timing("⏱️ 소요시간: a.py = 65.0초 (1.1분)", timings, started + timedelta(seconds=65))
    weekly_batch.record_timing("상관없는 로그", timings, started)

    path = tmp_path / "status.xlsx"
    weekly_batch.write_status(path, "period", {"a.py": "성공", "b.py": "실행 중", "c.py": "미실행"}, timings, [], [])
    rows = list(openpyxl.load_workbook(path).active.iter_rows(min_row=3, values_only=True))

    assert rows == [
        ("단계", "상태", "시작 시간(KST)", "종료 시간(KST)", "소요 시간"),
        ("a.py", "성공", "2026-12-14 01:00:00", "2026-12-14 01:01:05", "0:01:05"),
        ("b.py", "실행 중", "2026-12-14 01:00:00", None, None),
        ("c.py", "미실행", None, None, None),
    ]
