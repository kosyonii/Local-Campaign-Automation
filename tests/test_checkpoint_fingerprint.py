import json
import os

from openpyxl import Workbook

from data_collection import consumer_reaction_url
from data_processing import raw_to_processed
from pipeline_management.checkpoint_utils import source_fingerprint


def test_fingerprint_ignores_mtime_and_detects_content(tmp_path):
    path = tmp_path / "a.xlsx"
    path.write_bytes(b"one")
    first = source_fingerprint(path)
    os.utime(path, ns=(1, 1))
    assert source_fingerprint(path) == first
    path.write_bytes(b"two")  # 크기 동일
    assert source_fingerprint(path) != first


def test_reaction_stage_uses_the_content_fingerprint(tmp_path):
    path = tmp_path / "formatted.xlsx"
    path.write_bytes(b"content")
    first = consumer_reaction_url.source_fingerprint(path)
    os.utime(path, ns=(1, 1))

    assert consumer_reaction_url.source_fingerprint(path) == first


def test_raw_stage_discards_checkpoint_made_from_other_input(tmp_path):
    workbook_path = tmp_path / ".out.checkpoint.xlsx"
    progress_path = tmp_path / ".out.checkpoint.json"
    Workbook().save(workbook_path)
    progress_path.write_text(json.dumps({"source_fingerprint": "old"}), encoding="utf-8")

    assert raw_to_processed.load_checkpoint(workbook_path, progress_path, "new") == (None, None)
    workbook, progress = raw_to_processed.load_checkpoint(workbook_path, progress_path, "old")
    assert workbook is not None and progress == {"source_fingerprint": "old"}
    # 로컬 실행은 fingerprint를 남기지 않으므로 기존처럼 그대로 이어간다.
    assert raw_to_processed.load_checkpoint(workbook_path, progress_path)[0] is not None
