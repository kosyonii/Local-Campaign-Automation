import pytest

from pipeline_management import stage_store
from pipeline_management.checkpoint_utils import checkpoint_json_path
from pipeline_management.pipeline_run_paths import PipelineRunPaths
from pipeline_management.pipeline_service import build_expected_run_artifacts
from tests.test_weekly_slack_recipients import FakeBucket

RUN = "weekly/p/runs/01"
MEDIA = "media_extractor.py"


@pytest.fixture
def bucket(monkeypatch):
    fake = FakeBucket()
    client = type("C", (), {"bucket": lambda self, name: fake})
    monkeypatch.setattr(stage_store.storage, "Client", lambda: client())
    monkeypatch.setenv("CAMPAIGN_RESULT_BUCKET", "b")
    return fake


def make_paths(root):
    run_paths = PipelineRunPaths("261213", 1, root / "out" / "261213", root / "media" / "261213")
    run_paths.output_dir.mkdir(parents=True)
    run_paths.media_dir.mkdir(parents=True)
    return run_paths


def test_restore_uses_latest_formatted_excel_and_media(bucket, tmp_path):
    source = make_paths(tmp_path / "source")
    artifacts = build_expected_run_artifacts(source)
    stages = {module: {"state": "pending", "files": []} for module in stage_store.STAGE_DIRS}

    def finish(module, key, content):
        artifacts[key].write_bytes(content)
        stages[module] = {
            "state": "done",
            "files": stage_store.upload_outputs(bucket, RUN, module, source),
        }

    finish("sprinklr_export_excel.py", "raw_excel", b"raw")
    finish("raw_to_processed.py", "formatted_excel", b"processed")
    finish("consumer_reaction_url.py", "formatted_excel", b"reaction")
    (source.media_dir / "Raw Data_원문").mkdir()
    (source.media_dir / "Raw Data_원문" / "a.png").write_bytes(b"media")
    finish(MEDIA, "media_result_excel", b"media-excel")

    assert stages[MEDIA]["files"] == [
        f"4_media/{artifacts['media_result_excel'].name}",
        "4_media/media/Raw Data_원문/a.png",
    ]
    target = make_paths(tmp_path / "target")
    target.output_dir.rmdir()
    target.media_dir.rmdir()

    stage_store.restore_outputs(bucket, RUN, stages, target)

    restored = build_expected_run_artifacts(target)
    assert restored["raw_excel"].read_bytes() == b"raw"
    assert restored["formatted_excel"].read_bytes() == b"reaction"
    assert restored["media_result_excel"].read_bytes() == b"media-excel"
    assert (target.media_dir / "Raw Data_원문" / "a.png").read_bytes() == b"media"


def test_unfinished_stages_are_not_restored(bucket, tmp_path):
    bucket.store[f"{RUN}/2_raw/a.xlsx"] = b"partial"
    stages = {"raw_to_processed.py": {"state": "running", "files": ["2_raw/a.xlsx"]}}
    target = make_paths(tmp_path)

    stage_store.restore_outputs(bucket, RUN, stages, target)

    assert list(target.output_dir.iterdir()) == []


def test_missing_main_output_is_an_error(bucket, tmp_path):
    run_paths = make_paths(tmp_path)
    build_expected_run_artifacts(run_paths)["llm_log_excel"].write_bytes(b"log")

    with pytest.raises(FileNotFoundError):
        stage_store.upload_outputs(bucket, RUN, "llm_analysis_pipeline.py", run_paths)


def test_checkpoint_round_trip_replaces_single_archive(bucket, tmp_path):
    source = make_paths(tmp_path / "source")
    formatted = build_expected_run_artifacts(source)["formatted_excel"]
    progress = formatted.with_name(f".{formatted.stem}.checkpoint.json")
    workbook = formatted.with_name(f".{formatted.stem}.checkpoint.xlsx")
    progress.write_text("{}")
    workbook.write_bytes(b"first")
    prefix = f"{RUN}/2_raw"
    stage_store.upload_checkpoint(prefix, (progress, workbook))
    workbook.write_bytes(b"second")
    stage_store.upload_checkpoint(prefix, (progress, workbook))

    target = make_paths(tmp_path / "target")

    assert stage_store.restore_checkpoint(bucket, RUN, "raw_to_processed.py", target) is True
    assert (target.output_dir / workbook.name).read_bytes() == b"second"
    assert (target.output_dir / progress.name).is_file()
    assert [name for name in bucket.store if name.startswith(prefix)] == [f"{prefix}/checkpoint.tar"]


def test_media_checkpoint_restores_partial_dir_beside_media_dir(bucket, tmp_path):
    source = make_paths(tmp_path / "source")
    excel = build_expected_run_artifacts(source)["media_result_excel"]
    progress = checkpoint_json_path(excel, "media")
    progress.write_text("{}")
    partial = source.media_dir.with_name(".261213.partial")
    partial.mkdir()
    (partial / "a.png").write_bytes(b"media")
    stage_store.upload_checkpoint(f"{RUN}/4_media", (progress, partial))

    target = make_paths(tmp_path / "target")

    assert stage_store.restore_checkpoint(bucket, RUN, MEDIA, target) is True
    assert (target.media_dir.with_name(".261213.partial") / "a.png").read_bytes() == b"media"
    assert (target.output_dir / progress.name).is_file()


@pytest.mark.parametrize("content", [None, b"not a tar"])
def test_missing_or_broken_checkpoint_returns_false(bucket, tmp_path, content):
    if content is not None:
        bucket.store[f"{RUN}/2_raw/checkpoint.tar"] = content
    target = make_paths(tmp_path)

    assert stage_store.restore_checkpoint(bucket, RUN, "raw_to_processed.py", target) is False
    assert list(target.output_dir.iterdir()) == []


def test_final_excel_is_stored_once_in_report_dir(bucket, tmp_path):
    source = make_paths(tmp_path / "source")
    artifacts = build_expected_run_artifacts(source)
    artifacts["llm_log_excel"].write_bytes(b"log")
    final = artifacts["llm_completed_excel"]
    final.write_bytes(b"final")

    files = stage_store.upload_outputs(bucket, RUN, "llm_analysis_pipeline.py", source)

    assert files == [f"5_llm/{artifacts['llm_log_excel'].name}", f"report/{final.stem}_01.xlsx"]
    assert [name for name in bucket.store if name.endswith(".xlsx") and "llm_completed" in name] == [
        f"{RUN}/report/{final.stem}_01.xlsx"
    ]
    target = make_paths(tmp_path / "target")
    stage_store.restore_outputs(
        bucket, RUN, {"llm_analysis_pipeline.py": {"state": "done", "files": files}}, target
    )
    assert build_expected_run_artifacts(target)["llm_completed_excel"].read_bytes() == b"final"
