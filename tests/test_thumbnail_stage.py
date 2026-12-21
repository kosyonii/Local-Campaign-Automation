import sys
from zipfile import ZipFile

import openpyxl
import pytest
from PIL import Image

from data_processing import thumbnail_inserter
from pipeline_management import pipeline_service
from pipeline_management.failure_info import ModuleExecutionError

sys.path.insert(0, str(thumbnail_inserter.COLLECTOR_DIR))

import campaign_profiles  # noqa: E402
import thumbnail_crawler  # noqa: E402

START, END = "2026-12-07 00:00:00", "2026-12-13 23:59:59"
THUMBNAIL = "thumbnail_inserter.py"


def test_post_link_wins_over_comment_link():
    post = "https://www.instagram.com/p/ABC123/"

    assert campaign_profiles.local_url(f"{post}\n{post}c/456") == post


def test_two_post_links_are_still_ambiguous():
    with pytest.raises(ValueError):
        campaign_profiles.local_url("https://x.com/a/status/1\nhttps://x.com/b/status/2")


@pytest.fixture
def workbook_path(tmp_path):
    path = tmp_path / "261213_report_llm_completed.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "로컬 캠페인 리스트_QHB8"
    sheet.append(["#", "Campaign Date", "Campaign Image", "Campaign Name", "URL"])
    sheet.append([1, "2026-12-08", None, "첫 캠페인", "https://x.com/a/status/1"])
    sheet.append([2, "2026-12-09", None, "둘째 캠페인", "https://x.com/a/status/2"])
    book.save(path)
    return path


def fake_download(entry, folder, options):
    result = {"row": entry.row, "name": entry.name, "post_url": entry.url}
    if entry.url.endswith("/2"):
        return {**result, "status": "failed", "file": "", "error": "no image"}
    target = folder / f"{entry.metadata['thumbnail_stem']}.png"
    Image.new("RGB", (320, 240), "blue").save(target)
    return {**result, "status": "downloaded", "file": target.name, "source": "test",
            "width": 320, "height": 240, "error": "",
            "sha256": thumbnail_crawler.hashlib.sha256(target.read_bytes()).hexdigest()}


def test_images_go_into_a_copy_and_failed_rows_stay_blank(
    workbook_path, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(thumbnail_crawler, "download_entry", fake_download)
    original = workbook_path.read_bytes()
    output = tmp_path / "out" / "final.xlsx"

    thumbnail_inserter.insert_thumbnails(workbook_path, output, tmp_path / "work")

    assert workbook_path.read_bytes() == original
    with ZipFile(output) as package:
        assert len([n for n in package.namelist() if n.startswith("xl/media/")]) == 1
        assert any(n.startswith("xl/richData/") for n in package.namelist())
    sheet = openpyxl.load_workbook(output)["로컬 캠페인 리스트_QHB8"]
    assert sheet.column_dimensions["C"].width == 15.26953125
    assert [sheet.row_dimensions[row].height for row in (2, 3)] == [104.25, 104.25]
    assert sheet["C3"].value is None
    assert "1/2개 이미지 / 확인 필요 1개" in capsys.readouterr().out


@pytest.fixture
def run_paths(tmp_path):
    return pipeline_service.PipelineRunPaths("261213", 1, tmp_path / "out", tmp_path / "media")


def run_pipeline_failing_at(monkeypatch, tmp_path, run_paths, failing):
    calls = []

    def run_module(module_name, module_inputs, run_paths, **kwargs):
        calls.append(module_name)
        if module_name == failing:
            raise ModuleExecutionError(
                "failed", module_name=module_name, return_code=1, reason="boom"
            )

    monkeypatch.setattr(pipeline_service, "run_module", run_module)
    monkeypatch.setattr(pipeline_service, "BUZZ_VOLUME_ROOT", tmp_path / "buzz")
    monkeypatch.setattr(pipeline_service, "BUZZ_VOLUME_COMPLETED_DIR", tmp_path / "buzz" / "done")
    pipeline_service.run_local_campaign_pipeline(START, END, run_paths=run_paths)
    return calls


def test_thumbnail_runs_last_and_its_failure_does_not_stop_the_run(
    monkeypatch, tmp_path, run_paths
):
    calls = run_pipeline_failing_at(monkeypatch, tmp_path, run_paths, THUMBNAIL)

    assert calls[-1] == THUMBNAIL


def test_other_stage_failures_still_stop_the_run(monkeypatch, tmp_path, run_paths):
    with pytest.raises(ModuleExecutionError):
        run_pipeline_failing_at(monkeypatch, tmp_path, run_paths, "llm_analysis_pipeline.py")
