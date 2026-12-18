"""실행 상태 표의 건수가 저장된 Excel과 일치하는지, YouTube 키 누락이 알려지는지 확인한다."""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from data_collection import consumer_reaction_url as reaction
from data_collection import sprinklr_export_excel as sprinklr
from pipeline_management import weekly_batch


def test_sprinklr_count_includes_rows_restored_from_checkpoint():
    workbook = sprinklr.create_empty_workbook()
    for sheet, rows in (("Raw Data_원문", 3), ("Raw Data_전략법인", 2)):
        columns = sprinklr.get_raw_data_sheet_columns(sheet)
        frame = pd.DataFrame([["x"] * len(columns)] * rows, columns=columns)
        sprinklr.append_dataframe_to_excel(workbook=workbook, df=frame, sheet_name=sheet)

    # 재개한 시도에서는 마지막 위젯만 'Writing data' 로그를 남긴다.
    results = {}
    weekly_batch.record_result("Writing data to Excel... sheet=Raw Data_전략법인, rows=2", results)
    weekly_batch.record_result(sprinklr.post_count_line(workbook), results)

    assert results == {"sprinklr_export_excel.py": "게시물 5건"}


def test_comment_count_uses_sheet_totals_not_this_attempts_lookups():
    results = {}
    for line in [
        "[댓글 추출 완료] 총 2건 | 추출 1건 | 미추출 1건",
        *reaction.summary_lines(16, 12, has_youtube_key=True),
    ]:
        weekly_batch.record_result(line, results)

    assert results == {"consumer_reaction_url.py": "16건 중 12건 추출, 4건 미추출"}


def test_missing_youtube_key_is_kept_in_stage_result():
    lines = reaction.summary_lines(16, 8, has_youtube_key=False)
    results = {}
    for line in lines:
        weekly_batch.record_result(line, results)

    assert any(line.startswith("[경고]") and "YOUTUBE_DATA_API_KEY" in line for line in lines)
    assert results["consumer_reaction_url.py"].endswith(weekly_batch.YOUTUBE_KEY_MISSING)


@pytest.mark.parametrize("missing", [True, False])
def test_summary_warns_about_missing_youtube_key(missing, tmp_path, monkeypatch):
    result = "16건 중 8건 추출, 8건 미추출"
    if missing:
        result += f", {weekly_batch.YOUTUBE_KEY_MISSING}"

    def stage(value):
        return {
            "state": "done", "attempts": 1, "result": value, "started_at": None,
            "finished_at": None, "files": ["reports/final.xlsx"],
        }

    state = SimpleNamespace(
        path="weekly/run-01",
        number=1,
        data={
            "attempt": 1,
            "attempt_started_at": "2026-12-14 01:30:00",
            "state": "running",
            "stages": {
                "consumer_reaction_url.py": stage(result),
                "llm_analysis_pipeline.py": stage("1건 성공, 0건 실패"),
                "thumbnail_inserter.py": stage("이미지 1/1개, 확인 필요 0개"),
            },
            "failures": [],
        },
        save=lambda: None,
    )
    bucket = SimpleNamespace(
        blob=lambda name: SimpleNamespace(upload_from_filename=lambda path: None)
    )
    monkeypatch.setattr(weekly_batch, "REPORT_DIR", "reports")

    weekly_batch.publish_result(bucket, state, "period", weekly_batch.datetime.now(), False, [])

    assert ("YOUTUBE_DATA_API_KEY" in state.data["summary"]) is missing
    assert "생성 완료" in state.data["summary"]
