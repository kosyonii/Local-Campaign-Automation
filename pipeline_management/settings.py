from datetime import date, datetime, time, timedelta
from pathlib import Path

import yaml

from .pipeline_run_paths import PROJECT_ROOT

PIPELINE_CONFIG_PATH = PROJECT_ROOT / "config.yaml"
SPRINKLR_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
SPRINKLR_BASE_URL = "https://api3.sprinklr.com/prod"


def load_config(path: Path = PIPELINE_CONFIG_PATH) -> dict:
    with path.open(encoding="utf-8-sig") as config_file:
        config = yaml.safe_load(config_file)
    if not isinstance(config, dict):
        raise ValueError(f"Expected a YAML mapping in {path}")
    return config


def load_config_section(name: str, path: Path = PIPELINE_CONFIG_PATH) -> dict:
    section = load_config(path).get(name)
    if not isinstance(section, dict):
        raise ValueError(f"{path} requires a mapping for {name}")
    return section


def load_flagging_rule(name: str, path: Path) -> dict:
    config = load_config(path)
    # Existing CLI overrides can still point to a standalone rule file.
    rule = config.get(name, config)
    if not isinstance(rule, dict):
        raise ValueError(f"{path} requires a mapping for {name}")
    return rule


def default_gemini_model() -> str:
    model = load_config_section("gemini").get("model")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("gemini.model must be a non-empty model ID")
    return model.strip()


def sprinklr_date_defaults() -> tuple[datetime | None, datetime | None]:
    section = load_config_section("sprinklr")
    start = section.get("start_datetime")
    end = section.get("end_datetime")
    if start is None and end is None:
        return None, None
    if not isinstance(start, str) or not isinstance(end, str):
        raise ValueError("Set both Sprinklr dates as quoted YYYY-MM-DD HH:MM:SS strings")
    start_datetime = datetime.strptime(start, SPRINKLR_DATETIME_FORMAT)
    end_datetime = datetime.strptime(end, SPRINKLR_DATETIME_FORMAT)
    if start_datetime > end_datetime:
        raise ValueError("sprinklr.start_datetime must be on or before sprinklr.end_datetime")
    return start_datetime, end_datetime


def previous_week_range(today: date) -> tuple[datetime, datetime]:
    """직전에 끝난 주(월 00:00 ~ 일 23:59)를 반환한다."""
    monday = today - timedelta(days=today.weekday() + 7)
    return (
        datetime.combine(monday, time(0, 0)),
        datetime.combine(monday + timedelta(days=6), time(23, 59)),
    )


def prompt_sprinklr_datetimes(start_prompt: str, end_prompt: str) -> tuple[str, str]:
    default_start, default_end = sprinklr_date_defaults()
    if default_start is None or default_end is None:
        return input(start_prompt).strip(), input(end_prompt).strip()

    start_text = default_start.strftime(SPRINKLR_DATETIME_FORMAT)
    end_text = default_end.strftime(SPRINKLR_DATETIME_FORMAT)
    start = input(f"기본 시작 시각 {start_text} (Enter로 사용)\n{start_prompt}").strip()
    end = input(f"기본 종료 시각 {end_text} (Enter로 사용)\n{end_prompt}").strip()
    return start or start_text, end or end_text
