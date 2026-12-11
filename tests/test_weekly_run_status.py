from datetime import datetime, timedelta

import openpyxl

from pipeline_management import weekly_batch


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


def test_run_status_has_one_table_with_results_and_times(tmp_path):
    started = datetime(2026, 12, 14, 1, 0, 0, tzinfo=weekly_batch.SEOUL)
    timings = {}
    weekly_batch.record_timing("실행 시작: a.py", timings, started)
    weekly_batch.record_timing("실행 시작: b.py", timings, started)
    weekly_batch.record_timing("⏱️ 소요시간: a.py = 65.0초 (1.1분)", timings, started + timedelta(seconds=65))
    weekly_batch.record_timing("상관없는 로그", timings, started)

    path = tmp_path / "status.xlsx"
    stages = {"a.py": "성공", "b.py": "실행 중", "c.py": "미실행"}
    weekly_batch.write_status(path, "period", stages, {"a.py": "3건"}, timings, [])
    rows = list(openpyxl.load_workbook(path).active.iter_rows(min_row=3, values_only=True))

    assert rows == [
        ("단계", "상태", "결과", "시작시간", "종료시간", "소요시간"),
        ("a.py", "성공", "3건", "2026-12-14 01:00:00", "2026-12-14 01:01:05", "0:01:05"),
        ("b.py", "실행 중", None, "2026-12-14 01:00:00", None, None),
        ("c.py", "미실행", None, None, None, None),
    ]
