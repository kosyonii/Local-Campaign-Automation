"""status.json의 내용을 run_status 엑셀로 옮긴다."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font

from .run_state import INTERRUPTED_REASON, TIME_FORMAT

STATE_LABELS = {"pending": "미실행", "running": "실행 중", "done": "성공", "failed": "실패"}
STAGE_HEADER = ("단계", "상태", "시도", "결과", "시작시간", "종료시간", "소요시간")
FAILURE_HEADER = ("시도", "단계", "시작", "실패 유형", "실패 사유")
COLUMN_WIDTHS = (30, 30, 20, 55, 50, 22, 12)


def _elapsed(started: str | None, finished: str | None) -> str | None:
    if not started or not finished:
        return None
    delta = datetime.strptime(finished, TIME_FORMAT) - datetime.strptime(started, TIME_FORMAT)
    return str(timedelta(seconds=round(delta.total_seconds())))


def _is_dead(data: dict, now: datetime, timeout_seconds: int) -> bool:
    # 시도당 제한 시간이 지난 시도는 Cloud Run이 이미 종료시켰다.
    started = data.get("attempt_started_at")
    if data["state"] != "running" or not started:
        return False
    started_at = datetime.strptime(started, TIME_FORMAT).replace(tzinfo=now.tzinfo)
    return now - started_at > timedelta(seconds=timeout_seconds)


def _failures(data: dict, dead: bool) -> list[dict]:
    failures = list(data["failures"])
    if not dead:
        return failures
    interrupted = [
        (module, stage["started_at"])
        for module, stage in data["stages"].items()
        if stage["state"] == "running"
    ]
    if not interrupted and not any(f["attempt"] == data["attempt"] for f in failures):
        interrupted = [(None, data["attempt_started_at"])]
    failures += [
        {
            "attempt": data["attempt"],
            "module": module,
            "started_at": started_at,
            "error_type": None,
            "reason": INTERRUPTED_REASON,
        }
        for module, started_at in interrupted
    ]
    return failures


def write_run_status(
    path: Path,
    period: str,
    data: dict,
    notes: list[str],
    now: datetime,
    timeout_seconds: int,
) -> None:
    dead = _is_dead(data, now, timeout_seconds)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "실행 상태"

    def append(*values) -> None:
        # 로그에서 온 제어 문자는 엑셀에 쓸 수 없다.
        sheet.append(
            tuple(
                ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value
                for value in values
            )
        )

    def heading(*values) -> None:
        append(*values)
        for cell in sheet[sheet.max_row]:
            cell.font = Font(bold=True)

    append("조회 기간", period)
    append()
    heading(*STAGE_HEADER)
    for module, stage in data["stages"].items():
        state = "failed" if dead and stage["state"] == "running" else stage["state"]
        append(
            module,
            STATE_LABELS[state],
            stage["attempts"] or None,
            stage["result"],
            stage["started_at"],
            stage["finished_at"],
            _elapsed(stage["started_at"], stage["finished_at"]),
        )

    failures = _failures(data, dead)
    if failures:
        append()
        heading("재시도 기록")
        heading(*FAILURE_HEADER)
        for failure in failures:
            append(
                f"{failure['attempt']}번째",
                failure["module"] or "-",
                failure["started_at"],
                failure["error_type"] or "-",
                failure["reason"],
            )
            sheet.cell(sheet.max_row, 5).alignment = Alignment(wrap_text=True, vertical="top")

    if notes:
        append()
        heading("확인 및 조치")
        for note in notes:
            append(note)

    for column, width in zip("ABCDEFG", COLUMN_WIDTHS):
        sheet.column_dimensions[column].width = width
    workbook.save(path)
