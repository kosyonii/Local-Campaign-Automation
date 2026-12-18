from types import SimpleNamespace

import pytest

from pipeline_management import pipeline_service

START, END = "2026-12-07 00:00:00", "2026-12-13 23:59:59"


@pytest.fixture
def calls(monkeypatch, tmp_path):
    recorded = []

    def run_module(module_name, module_inputs, run_paths, **kwargs):
        overrides = kwargs.get("environment_overrides")
        recorded.append(
            SimpleNamespace(
                module=module_name,
                environment=overrides,
                run_paths=run_paths,
                failure_callback=kwargs.get("failure_callback"),
            )
        )

    monkeypatch.setattr(pipeline_service, "run_module", run_module)
    monkeypatch.setattr(pipeline_service, "BUZZ_VOLUME_ROOT", tmp_path / "buzz")
    monkeypatch.setattr(pipeline_service, "BUZZ_VOLUME_COMPLETED_DIR", tmp_path / "buzz" / "completed")
    return recorded


@pytest.fixture
def run_paths(tmp_path):
    return pipeline_service.PipelineRunPaths("261213", 1, tmp_path / "out", tmp_path / "media")


def test_skipped_modules_do_not_run_and_given_folders_are_used(calls, run_paths):
    progress = []

    result = pipeline_service.run_local_campaign_pipeline(
        START,
        END,
        run_paths=run_paths,
        skip_modules={"sprinklr_export_excel.py", "raw_to_processed.py", "consumer_reaction_url.py"},
        module_environment=lambda module: {"STAGE": module},
        failure_callback=print,
        progress_callback=lambda event: progress.append(event.module_name),
    )

    assert [call.module for call in calls] == [
        "media_extractor.py",
        "llm_analysis_pipeline.py",
        "thumbnail_inserter.py",
    ]
    assert calls[0].environment == {"STAGE": "media_extractor.py"}
    assert calls[1].environment == {"STAGE": "llm_analysis_pipeline.py"}
    assert all(call.run_paths is run_paths and call.failure_callback is print for call in calls)
    assert result.run_paths is run_paths
    assert set(progress) == {
        "media_extractor.py",
        "llm_analysis_pipeline.py",
        "thumbnail_inserter.py",
    }


def test_both_concurrent_modules_can_be_skipped(calls, run_paths):
    pipeline_service.run_local_campaign_pipeline(
        START,
        END,
        run_paths=run_paths,
        skip_modules={"consumer_reaction_url.py", "media_extractor.py"},
    )

    assert [call.module for call in calls] == [
        "sprinklr_export_excel.py",
        "raw_to_processed.py",
        "llm_analysis_pipeline.py",
        "thumbnail_inserter.py",
    ]


def test_only_media_skipped_still_runs_reaction(calls, run_paths):
    pipeline_service.run_local_campaign_pipeline(
        START, END, run_paths=run_paths, skip_modules={"media_extractor.py"}
    )

    modules = [call.module for call in calls]
    assert "consumer_reaction_url.py" in modules and "media_extractor.py" not in modules
    assert [call.environment for call in calls] == [None] * 5
