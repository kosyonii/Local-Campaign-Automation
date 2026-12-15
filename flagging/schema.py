"""Flagging 공통 타입: 판정 값, Flagging 컬럼, 게이트 결과 병합.

Phase 2, 3 게이트도 이 포맷을 그대로 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

RAW_SHEET_ORIGINAL = "Raw Data_원문"
RAW_SHEET_SUBSIDIARY = "Raw Data_전략법인"
RAW_SHEETS = (RAW_SHEET_ORIGINAL, RAW_SHEET_SUBSIDIARY)
TEXT_FIELD = "Conversation Stream"
ACCOUNT_FIELDS = ("User Name", "Author Screen Name", "Sender Screen Name")

FLAG_SHEET_FULL = "Flag_Full"
FLAG_SHEET_CLEAN = "Flag_Clean"
FLAG_SHEET_DROPPED = "Flag_Dropped"
FLAG_SHEETS = (FLAG_SHEET_FULL, FLAG_SHEET_CLEAN, FLAG_SHEET_DROPPED)

# 두 Raw 시트를 한 시트로 합치므로 출처 추적용 컬럼을 둔다.
FLAG_TRACE_COLUMNS = ["Flag_Source_Sheet", "Flag_Source_Row"]
FLAG_COLUMNS = [
    "Flag_Verdict",
    "Flag_Rule",
    "Flag_Reason",
    "Flag_Confidence",
    "Flag_Cluster_ID",
]

RULE_SEPARATOR = " | "


class Verdict(str, Enum):
    KEEP = "KEEP"
    FLAG = "FLAG"
    DROP = "DROP"


SEVERITY = {Verdict.KEEP: 0, Verdict.FLAG: 1, Verdict.DROP: 2}


@dataclass(frozen=True)
class RawRow:
    sheet: str
    row_number: int  # Excel 행 번호(헤더 = 1)
    values: dict[str, Any]

    @property
    def key(self) -> str:
        return f"{self.sheet}!{self.row_number}"


def cell_text(value: Any) -> str:
    return "" if value is None else str(value)


def row_scan_text(row: RawRow) -> str:
    """키워드를 찾을 텍스트: 본문 + 계정명."""
    parts = (cell_text(row.values.get(field)) for field in (TEXT_FIELD, *ACCOUNT_FIELDS))
    return "\n".join(part for part in parts if part)


@dataclass(frozen=True)
class GateOutcome:
    """게이트 하나가 행 하나에 내린 결과. 규칙이 적용되지 않은 행은 만들지 않는다."""

    verdict: Verdict
    rule: str
    reason: str
    # 참고용(예: Gemini가 보고한 신뢰도). DROP 근거로 쓰지 않는다.
    confidence: int | None = None
    cluster_id: str | None = None


@dataclass(frozen=True)
class FlagRecord:
    verdict: Verdict
    rule: str
    reason: str
    confidence: int | None
    cluster_id: str | None

    def as_cells(self) -> dict[str, Any]:
        return {
            "Flag_Verdict": self.verdict.value,
            "Flag_Rule": self.rule,
            "Flag_Reason": self.reason,
            "Flag_Confidence": self.confidence,
            "Flag_Cluster_ID": self.cluster_id,
        }


KEEP_RECORD = FlagRecord(Verdict.KEEP, "", "", None, None)


@dataclass
class GateContext:
    input_path: Path
    output_path: Path
    use_llm: bool = True
    workers: int | None = None
    scope_config_path: Path | None = None
    follower_config_path: Path | None = None
    partner_config_path: Path | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def merge_outcomes(outcomes: list[GateOutcome]) -> FlagRecord:
    """여러 게이트 결과를 한 행의 Flagging 값으로 합친다.

    - 판정은 가장 무거운 쪽(DROP > FLAG > KEEP).
    - Flag_Rule은 모든 규칙을 기록한다(KEEP이어도 규칙이 있으면 감사용으로 남김).
    - 신뢰도는 최종 판정을 만든 첫 결과의 값.
    """

    if not outcomes:
        return KEEP_RECORD

    top = max(SEVERITY[o.verdict] for o in outcomes)
    verdict = next(v for v, s in SEVERITY.items() if s == top)

    rules = [o.rule for o in outcomes if o.rule]

    if len(outcomes) == 1:
        reason = outcomes[0].reason
    else:
        reason = RULE_SEPARATOR.join(
            f"[{o.rule}] {o.reason}" if o.rule else o.reason
            for o in outcomes
            if o.reason
        )

    deciding = next(o for o in outcomes if SEVERITY[o.verdict] == top)
    cluster_id = next(
        (o.cluster_id for o in outcomes if o.cluster_id), None
    )

    return FlagRecord(
        verdict=verdict,
        rule=RULE_SEPARATOR.join(rules),
        reason=reason,
        confidence=deciding.confidence,
        cluster_id=cluster_id,
    )
