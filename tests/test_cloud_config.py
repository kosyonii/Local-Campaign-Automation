from pipeline_management.pipeline_run_paths import PROJECT_ROOT
from pipeline_management.settings import load_config_section


def test_cloud_retry_settings():
    assert load_config_section("cloud") == {"max_retries": 2, "task_timeout_seconds": 7200}


def test_deploy_script_applies_retry_settings_from_config():
    script = (PROJECT_ROOT / "scripts" / "update_cloud_run.sh").read_text(encoding="utf-8")

    assert '--max-retries "$max_retries"' in script
    assert '--task-timeout "$task_timeout"' in script
    assert "cloud_setting max_retries" in script
    assert "cloud_setting task_timeout_seconds" in script
