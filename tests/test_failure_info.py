import json

import pytest

from pipeline_management import pipeline_service
from pipeline_management.failure_info import (
    ModuleExecutionError,
    failure_reason,
    mask_secrets,
)


def test_reason_prefers_last_error_line_and_masks_secrets():
    lines = [
        "ERROR: old",
        "Traceback (most recent call last):",
        "ValueError: bad https://x.test/a?key=SECRET1 token=SECRET2",
        "Done",
    ]

    reason = failure_reason(lines, 1)

    assert reason.startswith("ValueError: bad https://x.test/a?***")
    assert "SECRET" not in reason


def test_reason_takes_exception_line_after_traceback_whatever_its_name():
    lines = [
        "ERROR: earlier warning",
        "Traceback (most recent call last):",
        '  File "a.py", line 1, in <module>',
        "    raise ResourceExhausted()",
        "google.api_core.exceptions.ResourceExhausted: 429 quota",
        "cleanup done",
    ]

    assert failure_reason(lines, 1) == "google.api_core.exceptions.ResourceExhausted: 429 quota"


def test_reason_for_kill_exit_code_and_length():
    assert failure_reason(["ValueError: x"], -9) == "강제 종료 (메모리 부족 추정)"
    assert failure_reason(["hello"], 3) == "종료 코드 3"
    assert len(failure_reason(["RuntimeError: " + "a" * 500], 1)) == 200


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Bearer SECRET",
        "GEMINI_API_KEY=SECRET",
        "{'access_token': 'SECRET'}",
        "AIzaSyD-SECRET1234567890",
        "xoxb-123-SECRET",
    ],
)
def test_common_secret_shapes_are_masked(text):
    assert "SECRET" not in mask_secrets(text)


def test_exception_names_containing_key_are_left_alone():
    assert mask_secrets("KeyError: 'campaign'") == "KeyError: 'campaign'"


def test_failed_module_logs_last_20_lines_and_calls_back(tmp_path, monkeypatch, capsys):
    script = tmp_path / "module.py"
    script.write_text(
        "print('RuntimeError: boom')\n"
        "for number in range(1, 26):\n"
        "    print(f'line-{number}')\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(pipeline_service, "pipeline_script_path", lambda root, name: script)
    monkeypatch.setattr(pipeline_service, "MODULE_IMPORT_PATHS", {})
    run_paths = pipeline_service.PipelineRunPaths("261209", 1, tmp_path, tmp_path)
    failures = []

    with pytest.raises(ModuleExecutionError):
        pipeline_service.run_module(
            "raw_to_processed.py", ["261209"], run_paths, failure_callback=failures.append
        )

    assert [error.module_name for error in failures] == ["raw_to_processed.py"]
    assert failures[0].return_code == 1
    # 오류 줄이 마지막 20줄보다 앞에 있어도 사유로 잡는다.
    assert failures[0].reason == "RuntimeError: boom"
    record = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert record["severity"] == "ERROR"
    logged = record["message"].splitlines()[1:]
    assert logged == [f"line-{number}" for number in range(6, 26)]
