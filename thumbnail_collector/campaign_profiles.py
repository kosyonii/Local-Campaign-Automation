"""Workbook-specific planning for the shared thumbnail pipeline."""

import hashlib
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import openpyxl

from bp_workbook import BPEntry, _normalized, _resolve_url
from thumbnail_sources import valid_url


def local_url(value, hyperlink=""):
    text = str(value or "").strip()
    if text.startswith("="):
        resolved, _ = _resolve_url(text, hyperlink)
        text = resolved
    elif hyperlink:
        text = hyperlink
    marker = "[인플루언서 게시글]"
    if marker in text:
        text = text.split(marker, 1)[1].split("[", 1)[0]
    urls = list(dict.fromkeys(re.findall(r'https?://[^\s<>"\[\]]+', text)))
    normalized = []
    for url in urls:
        parts = urlsplit(url)
        if parts.hostname in {"www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"}:
            query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k not in {"lc", "si", "feature"}])
            url = urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
        if url not in normalized:
            normalized.append(url)
    if len(normalized) > 1:
        # 게시물 링크와 댓글(/c/) 링크가 함께 적힌 셀은 게시물 링크를 대표로 쓴다.
        normalized = [u for u in normalized if "/c/" not in urlsplit(u).path] or normalized
    if len(normalized) != 1 or not valid_url(normalized[0]):
        raise ValueError("대표 게시물 URL을 하나로 특정할 수 없습니다.")
    return normalized[0]


def local_plan(path: Path, sheet_name=None):
    book = openpyxl.load_workbook(path, read_only=False, data_only=False)
    try:
        matches = []
        for sheet in book:
            if sheet_name and sheet.title != sheet_name:
                continue
            for row in sheet.iter_rows(max_row=min(30, sheet.max_row)):
                headers = {}
                aliases = {"campaignimage": "image", "이미지": "image", "campaignname": "name",
                           "캠페인명": "name", "url": "url"}
                for cell in row:
                    key = aliases.get(_normalized(str(cell.value or "")))
                    if key:
                        if key in headers:
                            raise ValueError(f"{sheet.title}: 중복 열 제목 {cell.value}")
                        headers[key] = cell.column
                if set(headers) == {"image", "name", "url"}:
                    matches.append((sheet, row[0].row, headers))
        if len(matches) != 1:
            raise ValueError("이미지·캠페인명·URL 열이 있는 시트를 하나 지정하세요(--sheet).")
        sheet, header_row, columns = matches[0]
        from excel_thumbnail_validation import _snapshot
        pictures = _snapshot(path).sheets[sheet.title].pictures
        occupied = {p["row"] + 1 for p in pictures
                    if p["column"] == columns["image"] - 1 and p["row"] is not None
                    and not p["name"].startswith("slcc_local_")}
        entries = []
        for row in range(header_row + 1, sheet.max_row + 1):
            name = sheet.cell(row, columns["name"]).value
            cell = sheet.cell(row, columns["url"])
            if name is None and cell.value is None:
                continue
            error = ""
            try:
                url = local_url(cell.value, cell.hyperlink.target if cell.hyperlink else "")
                if not isinstance(name, str) or not name.strip() or name.startswith("="):
                    raise ValueError("캠페인명을 텍스트로 입력하세요.")
            except ValueError as exc:
                url, error = "", str(exc)
            identity = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
            entries.append(BPEntry(row, str(name or "").strip(), url, "", "", {
                "thumbnail_stem": f"slcc_local_{identity}_{row}", "input_error": error,
                "preserve_image": "1" if row in occupied or sheet.cell(row, columns["image"]).value is not None else "",
            }))
        if not entries:
            raise ValueError("로컬 캠페인 데이터가 없습니다.")
        return {"sheet": sheet.title, "entries": entries, "sort_updates": {}, "assigned_count": 0,
                "header_row": header_row, "sort_column": 10, "thumbnail_column": columns["image"]}
    finally:
        book.close()
