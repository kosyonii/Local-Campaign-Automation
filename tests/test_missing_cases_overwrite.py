"""Missing Cases 덮어쓰기 옵션 전달 테스트."""

import io
from types import SimpleNamespace

import pytest

from missing_cases import run_pipeline
from pipeline_management import pipeline_service


def _run_modules(monkeypatch, **main_kwargs):
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(run_pipeline.subprocess, "run", fake_run)
    monkeypatch.setattr(
        run_pipeline,
        "prompt_sprinklr_datetimes",
        lambda *args: ("2026-12-14 00:00:00", "2026-12-15 00:00:00"),
    )
    run_pipeline.main(**main_kwargs)
    return {command[2].split(".")[-1]: command[3:] for command in commands}


def test_overwrite_passes_each_module_flag(monkeypatch):
    assert _run_modules(monkeypatch, overwrite=True) == {
        "sprinklr_export_excel": ["--overwrite"],
        "raw_to_processed": ["--overwrite"],
        "media_extractor": ["--overwrite"],
        "llm_analysis_pipeline": ["--overwrite-results"],
    }


def test_default_passes_no_flag(monkeypatch):
    assert set(map(tuple, _run_modules(monkeypatch).values())) == {()}


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({"overwrite_existing": True}, ["--overwrite"]),
        ({}, []),
    ],
)
def test_service_forwards_overwrite(monkeypatch, tmp_path, options, expected):
    commands = []

    for name in ("MISSING_OUTPUT_ROOT", "MISSING_MEDIA_ROOT"):
        (tmp_path / name / "261215_누락").mkdir(parents=True)
        monkeypatch.setattr(pipeline_service, name, tmp_path / name)

    def fake_popen(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(
            stdin=io.StringIO(),
            stdout=iter(()),
            wait=lambda: 0,
        )

    monkeypatch.setattr(pipeline_service.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        pipeline_service, "validate_missing_cases_environment", lambda: ()
    )
    monkeypatch.setattr(
        pipeline_service,
        "update_missing_payload_query",
        lambda query, **kwargs: query,
    )

    result = pipeline_service.run_missing_cases_pipeline(
        "2026-12-14 00:00:00",
        "2026-12-15 00:00:00",
        "query",
        **options,
    )

    assert commands[0][3:] == expected
    assert result is not None
