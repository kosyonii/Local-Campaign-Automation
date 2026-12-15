"""단계 실패 사유를 뽑아내고 비밀 값을 가린다."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Sequence

REASON_LIMIT = 200
KILLED_RETURN_CODE = -9
KILLED_REASON = "강제 종료 (메모리 부족 추정)"

_ERROR_LINE = re.compile(r"^\s*(\[ERROR\]|ERROR:|[\w.]*(Error|Exception)\b)")
_TRACEBACK_HEADER = "Traceback (most recent call last):"
_SECRET_PATTERNS = (
    (re.compile(r"(https?://[^\s?'\"]+)\?[^\s'\"]+"), r"\1?***"),
    (re.compile(r"(?i)(bearer\s+)[^\s\"',}]+"), r"\1***"),
    (
        re.compile(
            r"(?i)((?:key|token|secret|authorization)[\"']?\s*[=:]\s*[\"']?)"
            r"(?!bearer\b)[^\s\"',}&]+"
        ),
        r"\1***",
    ),
    (re.compile(r"AIza[\w-]{10,}"), "***"),
    (re.compile(r"xox[a-z]-[\w-]+"), "***"),
)


class ModuleExecutionError(RuntimeError):
    """하위 모듈 프로세스가 0이 아닌 종료 코드로 끝난 경우."""

    def __init__(self, message: str, *, module_name: str, return_code: int, reason: str) -> None:
        super().__init__(message)
        self.module_name = module_name
        self.return_code = return_code
        self.reason = reason


def mask_secrets(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _last_error_line(output: Sequence[str]) -> str | None:
    found = None
    in_traceback = False
    for line in output:
        if line.startswith(_TRACEBACK_HEADER):
            in_traceback = True
        elif in_traceback and line and not line[0].isspace():
            # traceback 뒤 첫 비들여쓰기 줄은 예외 이름과 상관없이 오류 줄이다.
            found, in_traceback = line, False
        elif _ERROR_LINE.match(line):
            found = line
    return found


def failure_reason(output: Sequence[str], return_code: int) -> str:
    if return_code == KILLED_RETURN_CODE:
        return KILLED_REASON
    line = _last_error_line(output)
    if line is None:
        return f"종료 코드 {return_code}"
    return mask_secrets(line.strip())[:REASON_LIMIT]


def log_error(message: str) -> None:
    # Cloud Logging은 stderr의 JSON 한 줄에서 severity를 읽는다.
    print(
        json.dumps({"severity": "ERROR", "message": message}, ensure_ascii=False),
        file=sys.stderr,
        flush=True,
    )
