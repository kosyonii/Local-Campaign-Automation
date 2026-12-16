"""Read BP campaigns without modifying the source Excel workbook."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
import posixpath
import re
import unicodedata
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile

import openpyxl


DEFAULT_SHEET = "BP_List_최종"
_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_DOC_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_HYPERLINK_FORMULA = re.compile(
    r'^\s*=\s*(?:_xlfn\.)?HYPERLINK\s*\(\s*"((?:[^"]|"")*)"',
    flags=re.IGNORECASE,
)


@dataclass
class BPEntry:
    row: int
    name: str
    url: str
    channel: str
    country: str
    metadata: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _normalized(value: str) -> str:
    """Treat spaces/underscores as equivalent without transliterating Unicode."""
    return re.sub(r"[\s_]+", "", unicodedata.normalize("NFC", value)).casefold()


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value).strip()


def _valid_url(value: str) -> bool:
    if not value or re.search(r"\s", value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


def _sheet_path(archive: ZipFile, sheet_name: str) -> str:
    """Resolve the selected worksheet through XLSX relationships, not its index."""
    workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    relationships = ElementTree.fromstring(
        archive.read("xl/_rels/workbook.xml.rels")
    )
    targets = {rel.attrib["Id"]: rel.attrib["Target"] for rel in relationships}
    for sheet in workbook.findall(f"{{{_MAIN_NS}}}sheets/{{{_MAIN_NS}}}sheet"):
        if sheet.attrib["name"] == sheet_name:
            target = targets[sheet.attrib[f"{{{_DOC_REL_NS}}}id"]]
            if target.startswith("/"):
                return target.lstrip("/")
            return posixpath.normpath(posixpath.join("xl", target))
    raise ValueError(f"Worksheet not found: {sheet_name}")


def _read_hyperlinks(path: Path, sheet_name: str) -> dict[str, str]:
    """Read link targets omitted by openpyxl's memory-efficient read-only mode."""
    with ZipFile(path) as archive:
        worksheet_path = _sheet_path(archive, sheet_name)
        parent, filename = posixpath.split(worksheet_path)
        relationships_path = posixpath.join(parent, "_rels", filename + ".rels")
        try:
            relationships_xml = archive.read(relationships_path)
        except KeyError:
            return {}
        relationships = ElementTree.fromstring(relationships_xml)
        targets = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in relationships
            if rel.attrib.get("Type", "").endswith("/hyperlink")
        }
        worksheet = ElementTree.fromstring(archive.read(worksheet_path))
        hyperlinks = {}
        for link in worksheet.findall(
            f"{{{_MAIN_NS}}}hyperlinks/{{{_MAIN_NS}}}hyperlink"
        ):
            target = targets.get(link.attrib.get(f"{{{_DOC_REL_NS}}}id", ""))
            if target:
                hyperlinks[link.attrib["ref"]] = target.strip()
        return hyperlinks


def _resolve_url(value: str, hyperlink: str) -> tuple[str, list[str]]:
    warnings: list[str] = []
    formula = _HYPERLINK_FORMULA.match(value)
    formula_url = formula.group(1).replace('""', '"') if formula else ""
    primary = value if _valid_url(value) else formula_url
    if _valid_url(primary):
        if hyperlink and primary != hyperlink:
            warnings.append(
                f"URL and hyperlink differ; using cell URL ({primary}); "
                f"hyperlink target: {hyperlink}"
            )
        return primary, warnings
    if _valid_url(hyperlink):
        if value:
            warnings.append("Cell has no valid URL; using its hyperlink target")
        return hyperlink, warnings
    unresolved = formula_url or value or hyperlink
    warnings.append("Invalid HTTP(S) URL" if unresolved else "Missing post_url")
    return unresolved, warnings


def _cell_text(cell, cached_cell, label: str, warnings: list[str]) -> str:
    """Read saved formula results without attempting to calculate Excel formulas."""
    if cell.data_type != "f":
        return _text(cell.value)
    if cached_cell.value is None:
        warnings.append(f"Missing cached formula value for {label} ({cell.coordinate})")
        return ""
    return _text(cached_cell.value)


def load_entries(
    path: Path, sheet_name: str = DEFAULT_SHEET
) -> tuple[str, list[BPEntry]]:
    """Return the actual sheet name and BP rows, including rows needing URL repair.

    Header detection is restricted to the first 30 rows. Only the identified
    ``post_url`` column supplies campaign URLs; URLs in notes are ignored.
    Literal URL text takes precedence over potentially stale Excel hyperlinks.
    Other fields use saved formula results, including dates from array formulas.
    """
    path = Path(path)
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=False)
    cached_workbook = None
    try:
        if sheet_name in workbook.sheetnames:
            actual_name = sheet_name
        else:
            matches = [
                name for name in workbook.sheetnames
                if _normalized(name) == _normalized(sheet_name)
            ]
            if len(matches) != 1:
                available = ", ".join(workbook.sheetnames)
                reason = "Ambiguous worksheet name" if matches else "Worksheet not found"
                raise ValueError(f"{reason}: {sheet_name}. Available: {available}")
            actual_name = matches[0]

        sheet = workbook[actual_name]
        headers: dict[str, int] = {}
        header_labels: dict[int, str] = {}
        header_row = 0
        for row_number, row in enumerate(
            sheet.iter_rows(min_row=1, max_row=30), start=1
        ):
            candidates = {
                _normalized(_text(cell.value)): index
                for index, cell in enumerate(row)
                if cell.value is not None and cell.data_type != "f"
            }
            if "name" in candidates and "posturl" in candidates:
                headers = candidates
                header_row = row_number
                header_labels = {
                    index: _text(cell.value)
                    for index, cell in enumerate(row)
                    if cell.value is not None and cell.data_type != "f"
                }
                break
        if not header_row:
            raise ValueError(
                f"Could not find Name and post_url headers in the first 30 rows "
                f"of worksheet {actual_name}"
            )

        hyperlinks = _read_hyperlinks(path, actual_name)
        cached_workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        cached_sheet = cached_workbook[actual_name]
        entries: list[BPEntry] = []
        max_column = max(header_labels) + 1
        url_column = openpyxl.utils.get_column_letter(headers["posturl"] + 1)
        for row_number, (row, cached_row) in enumerate(
            zip(
                sheet.iter_rows(min_row=header_row + 1, max_col=max_column),
                cached_sheet.iter_rows(min_row=header_row + 1, max_col=max_column),
            ),
            start=header_row + 1,
        ):
            url_cell = row[headers["posturl"]]
            # Literal URLs and HYPERLINK formulas must still be read from source.
            # Array formula objects have no useful text representation.
            value = (
                _text(url_cell.value)
                if url_cell.data_type != "f" or isinstance(url_cell.value, str)
                else ""
            )
            field_warnings: list[str] = []
            resolved = {
                index: value if index == headers["posturl"] else _cell_text(
                    row[index], cached_row[index], label, field_warnings
                )
                for index, label in header_labels.items()
            }
            name = resolved[headers["name"]]
            hyperlink = hyperlinks.get(f"{url_column}{row_number}", "")
            if not name and not value and not hyperlink:
                continue
            url, warnings = _resolve_url(value, hyperlink)
            if not name and not _valid_url(url):
                # Numeric calculations and notes below the table are not BPs.
                continue
            if not name:
                warnings.append("Missing campaign Name")
            warnings.extend(field_warnings)
            metadata = {
                label: resolved[index]
                for index, label in header_labels.items()
            }
            entries.append(
                BPEntry(
                    row=row_number,
                    name=name,
                    url=url,
                    channel=resolved[headers["channel"]]
                    if "channel" in headers else "",
                    country=resolved[headers["countrycode"]]
                    if "countrycode" in headers else "",
                    metadata=metadata,
                    warnings=warnings,
                )
            )
        return actual_name, entries
    finally:
        if cached_workbook is not None:
            cached_workbook.close()
        workbook.close()
