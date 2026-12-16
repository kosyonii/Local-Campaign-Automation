"""Validate BP filenames and propose stable display order without editing Excel."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re

from bp_workbook import BPEntry


@dataclass(frozen=True)
class NamingSpec:
    end_date: str
    display_sort: int
    custom_stem: str = ""

    @property
    def stem(self) -> str:
        if self.custom_stem:
            return self.custom_stem
        return f"slcc_unpk_{self.end_date}_{self.display_sort}"


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _end_date(value: object) -> str:
    if _blank(value):
        raise ValueError("Missing end_date")
    try:
        if isinstance(value, datetime):
            parsed = value.date()
        elif isinstance(value, date):
            parsed = value
        else:
            text = str(value).strip()
            if re.fullmatch(r"[0-9]{8}", text):
                parsed = date(int(text[:4]), int(text[4:6]), int(text[6:]))
            elif re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", text):
                parsed = date.fromisoformat(text.replace("/", "-"))
            elif re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
                parsed = date.fromisoformat(text)
            elif re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9].+", text):
                # Use the calendar date written in Excel, without timezone shifts.
                parsed = datetime.fromisoformat(text).date()
            else:
                raise ValueError("unsupported date representation")
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"Invalid end_date: {value!r}") from error
    return f"{parsed.year:04d}{parsed.month:02d}{parsed.day:02d}"


def _display_sort(value: object) -> int:
    if _blank(value):
        raise ValueError("Missing display_sort")
    # Decimal avoids rounding a large integer through a float. A formula or a
    # path fragment can never be interpreted as part of a filename.
    text = str(value).strip()
    if isinstance(value, bool) or not re.fullmatch(r"[+]?[0-9]+(?:\.[0-9]+)?", text):
        raise ValueError(f"Invalid display_sort (expected a positive integer): {value!r}")
    try:
        parsed = Decimal(text)
        if not parsed.is_finite() or parsed <= 0 or parsed != parsed.to_integral_value():
            raise ValueError("not a positive integer")
        return int(parsed)
    except (InvalidOperation, ValueError, OverflowError) as error:
        raise ValueError(
            f"Invalid display_sort (expected a positive integer): {value!r}"
        ) from error


def naming_for(entry: BPEntry) -> NamingSpec:
    """Return the requested stem fields, or a row-specific validation error."""
    if "thumbnail_stem" in entry.metadata:
        stem = entry.metadata["thumbnail_stem"]
        if not re.fullmatch(r"slcc_local_[a-f0-9]{20}_[1-9][0-9]*", stem):
            raise ValueError("Invalid local image name")
        return NamingSpec("", 0, stem)
    try:
        return NamingSpec(
            _end_date(entry.metadata.get("end_date")),
            _display_sort(entry.metadata.get("display_sort")),
        )
    except ValueError as error:
        raise ValueError(f"Row {entry.row}: {error}") from error


def _buzz(entry: BPEntry) -> Decimal | None:
    value = entry.metadata.get("buzz")
    if _blank(value) or isinstance(value, bool):
        return None
    text = str(value).strip()
    if re.fullmatch(r"[+-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?", text):
        text = text.replace(",", "")
    try:
        parsed = Decimal(text)
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() else None


def _rank(entry: BPEntry) -> tuple[bool, Decimal, int]:
    buzz = _buzz(entry)
    return buzz is None, -buzz if buzz is not None else Decimal(0), entry.row


def propose_sorts(entries: list[BPEntry]) -> tuple[list[BPEntry], dict[int, str]]:
    """Fill blank sort values within each date, leaving explicit values intact.

    Call on the complete workbook before selecting a crawl subset. Dates group
    across channels and countries because neither appears in the requested
    filename. Unresolved dates remain unchanged and are described in ``notes``.
    Invalid explicit sorts and duplicate filenames abort instead of overwriting.
    """
    proposed = [
        replace(entry, metadata=dict(entry.metadata), warnings=list(entry.warnings))
        for entry in entries
    ]
    notes: dict[int, str] = {}
    missing: dict[str, list[BPEntry]] = defaultdict(list)
    reserved: dict[str, dict[int, int]] = defaultdict(dict)

    for entry in proposed:
        sort_value = entry.metadata.get("display_sort")
        explicit_sort = None
        if not _blank(sort_value):
            try:
                explicit_sort = _display_sort(sort_value)
            except ValueError as error:
                raise ValueError(f"Row {entry.row}: {error}") from error
        try:
            end_date = _end_date(entry.metadata.get("end_date"))
        except ValueError as error:
            notes[entry.row] = f"{error}; filename cannot be resolved"
            continue

        if explicit_sort is None:
            missing[end_date].append(entry)
        else:
            if explicit_sort in reserved[end_date]:
                other_row = reserved[end_date][explicit_sort]
                stem = NamingSpec(end_date, explicit_sort).stem
                raise ValueError(
                    f"Duplicate filename {stem}: rows {other_row} and {entry.row}"
                )
            reserved[end_date][explicit_sort] = entry.row

    for end_date, pending in missing.items():
        used = reserved[end_date]
        next_sort = 1
        for entry in sorted(pending, key=_rank):
            while next_sort in used:
                next_sort += 1
            entry.metadata["display_sort"] = str(next_sort)
            used[next_sort] = entry.row
            notes[entry.row] = (
                f"Assigned display_sort={next_sort} within end_date={end_date}; "
                "buzz descending, worksheet row breaks ties; existing values preserved"
            )
            next_sort += 1

    return proposed, notes
