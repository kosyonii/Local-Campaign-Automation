"""Missing Cases 기본 조회 기간(전주 월~일) 테스트."""

from datetime import date, datetime

import pytest

from pipeline_management.settings import previous_week_range


@pytest.mark.parametrize(
    ("today", "monday", "sunday"),
    [
        (date(2026, 12, 14), date(2026, 12, 7), date(2026, 12, 13)),  # 월요일
        (date(2026, 12, 15), date(2026, 12, 7), date(2026, 12, 13)),  # 화요일
        (date(2026, 12, 20), date(2026, 12, 7), date(2026, 12, 13)),  # 일요일
        (date(2027, 1, 4), date(2026, 12, 28), date(2027, 1, 3)),  # 연도 경계
    ],
)
def test_previous_week_range(today, monday, sunday):
    assert previous_week_range(today) == (
        datetime(monday.year, monday.month, monday.day, 0, 0),
        datetime(sunday.year, sunday.month, sunday.day, 23, 59),
    )
