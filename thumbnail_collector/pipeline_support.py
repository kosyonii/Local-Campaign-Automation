"""Planning, image provenance and Korean operation reports for the local runner."""

from __future__ import annotations

from collections import Counter
import csv
from dataclasses import replace
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image
import openpyxl

from bp_naming import _display_sort, _end_date, naming_for, propose_sorts
from bp_workbook import DEFAULT_SHEET, _normalized, _sheet_path, load_entries
from thumbnail_sources import valid_url


GENERATED_IMAGE = re.compile(r"(?:slcc_unpk_[0-9]{8}|slcc_local_[a-f0-9]{20})_[1-9][0-9]*\.(?:jpg|jpeg|png|webp|gif)\Z", re.I)
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def ensure_replaceable(path: Path) -> None:
    """Probe replacement access without writing, renaming or deleting anything."""
    if os.name != "nt":
        return
    import win32con
    import win32file
    import pywintypes

    try:
        handle = win32file.CreateFile(
            str(path.resolve()), win32con.DELETE,
            win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
            None, win32con.OPEN_EXISTING, 0, None,
        )
    except pywintypes.error as error:
        raise PermissionError(
            f"{path.name} 파일을 교체할 수 없습니다. Excel과 파일 미리보기를 닫고 다시 실행하세요."
        ) from error
    handle.Close()


def discover_input(root: Path, requested: Path | None = None) -> Path:
    if requested is not None:
        path = requested if requested.is_absolute() else root / requested
        if not path.is_file() or path.suffix.lower() != ".xlsx":
            raise ValueError(f"입력 엑셀을 찾을 수 없습니다: {path}")
        return path.resolve()
    candidates = sorted(p for p in (root / "assets").glob("*.xlsx")
                        if not p.name.startswith(("~$", ".")))
    if len(candidates) != 1:
        names = ", ".join(p.name for p in candidates) or "없음"
        raise ValueError(
            f"assets 폴더에는 작업할 엑셀(.xlsx)을 하나만 두세요. 현재: {names}. "
            "백업은 assets/backups에 두면 됩니다."
        )
    return candidates[0].resolve()


def plan_workbook(
    snapshot: Path, sheet_name: str = DEFAULT_SHEET, previous: Path | None = None,
) -> dict:
    try:
        actual, entries = load_entries(snapshot, sheet_name)
    except ValueError as error:
        raise ValueError("BP List_최종 시트와 Name·post_url 열 제목을 확인하세요.\n" + str(error)) from error
    if not entries:
        raise ValueError("BP 캠페인을 찾지 못했습니다. Name과 post_url 열을 확인하세요.")
    originals = entries
    recovered: set[int] = set()
    if previous is not None:
        _, old_entries = load_entries(previous, sheet_name)
        by_post: dict[tuple[str, str], list] = {}
        for old in old_entries:
            try:
                spec = naming_for(old)
            except ValueError:
                continue
            by_post.setdefault((old.url, spec.end_date), []).append(old)
        entries = []
        for entry in originals:
            candidate = entry
            if not entry.metadata.get("display_sort"):
                try:
                    date = _end_date(entry.metadata.get("end_date"))
                except ValueError:
                    date = ""
                matches = by_post.get((entry.url, date), [])
                if len(matches) > 1:
                    matches = [old for old in matches if old.name == entry.name]
                if len(matches) == 1:
                    candidate = replace(entry, metadata={**entry.metadata,
                                        "display_sort": matches[0].metadata["display_sort"]})
                    recovered.add(entry.row)
            entries.append(candidate)
    errors = []
    explicit = {}
    for entry in entries:
        if not entry.name:
            errors.append(f"{entry.row}행: Name(캠페인명)을 입력하세요.")
        if not valid_url(entry.url):
            errors.append(f"{entry.row}행: post_url에 https://로 시작하는 게시물 주소를 입력하세요.")
        try:
            date = _end_date(entry.metadata.get("end_date"))
        except ValueError:
            errors.append(f"{entry.row}행: end_date를 날짜로 입력하고 Excel에서 저장하세요(예: 2026-07-23).")
            continue
        value = entry.metadata.get("display_sort")
        if value:
            try:
                number = _display_sort(value)
            except ValueError:
                errors.append(f"{entry.row}행: display_sort는 양의 정수 또는 빈칸이어야 합니다.")
                continue
            key = (date, number)
            if key in explicit:
                errors.append(f"{explicit[key]}행과 {entry.row}행: 같은 end_date에 display_sort={number}가 중복됩니다.")
            explicit[key] = entry.row
    if errors:
        raise ValueError("입력값을 수정한 뒤 다시 실행하세요.\n" + "\n".join(errors))
    planned, _ = propose_sorts(entries)
    updates = {e.row: naming_for(e).display_sort for e, original in zip(planned, originals)
               if not original.metadata.get("display_sort")}
    book = openpyxl.load_workbook(snapshot, read_only=True, data_only=True)
    try:
        sheet = book[actual]
        for row, cells in enumerate(sheet.iter_rows(min_row=1, max_row=30, values_only=True), 1):
            columns = {_normalized(str(v)): i for i, v in enumerate(cells, 1) if v is not None}
            if "name" in columns and "posturl" in columns:
                if "displaysort" not in columns:
                    raise ValueError("display_sort 열이 없습니다. 원본 양식의 열 제목을 복원하세요.")
                return {"sheet": actual, "entries": planned, "sort_updates": updates,
                        "assigned_count": len(set(updates) - recovered),
                        "header_row": row, "sort_column": columns["displaysort"]}
    finally:
        book.close()
    raise ValueError("엑셀의 열 제목을 확인할 수 없습니다.")


def read_provenance(snapshot: Path, sheet_name: str) -> dict[str, dict]:
    """Read workbook image provenance, including legacy alternative-text records."""
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    x = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    result = {}
    with ZipFile(snapshot) as archive:
        def relationships(part):
            directory, name = posixpath.split(part)
            relpath = posixpath.join(directory, "_rels", name + ".rels")
            if relpath not in archive.namelist():
                return {}
            return {item.attrib["Id"]: item.attrib for item in ET.fromstring(archive.read(relpath))}

        def resolve(part, target):
            return target.lstrip("/") if target.startswith("/") else posixpath.normpath(
                posixpath.join(posixpath.dirname(part), target))

        part = _sheet_path(archive, sheet_name)
        rels = relationships(part)
        sheet = ET.fromstring(archive.read(part))
        for drawing in sheet.findall(f"{{{s}}}drawing"):
            link = rels[drawing.attrib[f"{{{r}}}id"]]
            if link.get("TargetMode") == "External":
                continue
            drawing_part = resolve(part, link["Target"])
            picture_rels = relationships(drawing_part)
            for picture in ET.fromstring(archive.read(drawing_part)).findall(f".//{{{x}}}pic"):
                properties = picture.find(f"{{{x}}}nvPicPr/{{{x}}}cNvPr")
                blip = picture.find(f"{{{x}}}blipFill/{{{a}}}blip")
                if properties is None or blip is None:
                    continue
                stem = properties.attrib.get("name", "")
                if not stem.startswith(("slcc_unpk_", "slcc_local_")):
                    continue
                if stem in result:
                    raise ValueError(f"엑셀 안의 썸네일 이름이 중복됩니다: {stem}")
                description = properties.attrib.get("descr", "")
                try:
                    metadata = json.loads(description)
                    if not isinstance(metadata, dict) or metadata.get("pipeline") != 1:
                        metadata = {}
                except (ValueError, TypeError):
                    pieces = description.rsplit(" | ", 2)
                    metadata = dict(zip(("name", "filename", "url"), pieces)) if len(pieces) == 3 else {}
                relationship = picture_rels.get(blip.attrib.get(f"{{{r}}}embed", ""), {})
                media = None
                if relationship.get("Target") and relationship.get("TargetMode") != "External":
                    media = resolve(drawing_part, relationship["Target"])
                result[stem] = {**metadata, "media": media}
    from incell_images import _read_cell_images
    with ZipFile(snapshot) as archive:
        for record in _read_cell_images(archive, sheet_name).values():
            metadata = record["metadata"]
            stem = metadata.get("stem", "")
            if metadata.get("pipeline") == 2 and stem.startswith("slcc_local_"):
                if stem in result:
                    raise ValueError(f"엑셀 안의 썸네일 이름이 중복됩니다: {stem}")
                # Native cells hold a cropped display copy. Only an original
                # thumbnail with matching SHA can be reused as a source image.
                result[stem] = {**metadata, "media": None}
    return result


def verify_image(path: Path) -> tuple[str, int, int]:
    with Image.open(path) as picture:
        picture.verify()
    with Image.open(path) as picture:
        picture.load()
        allowed = {"JPEG": {".jpg", ".jpeg"}, "PNG": {".png"}}
        if path.suffix.lower() not in allowed.get(picture.format, set()):
            raise ValueError("Excel용 이미지는 JPG 또는 PNG로 준비하세요.")
        if picture.width < 160 or picture.height < 90:
            raise ValueError("이미지는 가로 160px, 세로 90px 이상이어야 합니다.")
        return hashlib.sha256(path.read_bytes()).hexdigest(), picture.width, picture.height


def trusted_image(entry, provenance: dict, snapshot: Path, output: Path, stage: Path) -> dict | None:
    """Reuse only the same post and recorded bytes; recover from embedded media."""
    spec = naming_for(entry)
    record = provenance.get(spec.stem, {})
    filename, digest = record.get("filename", ""), record.get("sha256", "")
    if (record.get("url") != entry.url or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not GENERATED_IMAGE.fullmatch(filename) or Path(filename).stem != spec.stem):
        return None
    target = output / filename
    body = None
    if target.is_file() and not target.is_symlink() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        body = target.read_bytes()
    elif record.get("media"):
        try:
            with ZipFile(snapshot) as archive:
                candidate = archive.read(record["media"])
            if hashlib.sha256(candidate).hexdigest() == digest:
                body = candidate
        except (KeyError, OSError):
            return None
    if body is None:
        return None
    staged = stage / filename
    staged.write_bytes(body)
    try:
        actual, width, height = verify_image(staged)
    except (OSError, ValueError):
        staged.unlink(missing_ok=True)
        return None
    return {"row": entry.row, "name": entry.name, "post_url": entry.url,
            "file": filename, "sha256": actual, "width": width, "height": height,
            "status": "existing", "source": "verified_workbook", "error": ""}


def failure_guidance(error: str) -> tuple[str, str]:
    if "캠페인명" in error:
        return "캠페인명 확인 필요", "해당 행의 Campaign Name(캠페인명)을 텍스트로 입력한 뒤 다시 실행하세요."
    if "대표 게시물 URL" in error:
        return "대표 게시물 URL 확인 필요", "URL을 하나 입력하거나 [인플루언서 게시글] 구간에 대표 게시물 링크를 지정하세요."
    lower = error.lower()
    if "no image" in lower or "no public post image" in lower or "썸네일이 없습니다" in error:
        return "공개 썸네일 없음", "게시물에 이미지가 없다면 빈칸으로 두세요. 보유한 JPG/PNG가 있으면 manual 폴더에 넣고 다시 실행하세요."
    if "captcha" in lower or "login" in lower or "로그인" in error:
        return "로그인 또는 접근 확인 필요", "브라우저에서 게시물을 확인하고 보유한 JPG/PNG를 manual 폴더에 넣으세요."
    if "browser" in lower or "playwright" in lower:
        return "브라우저 실행 실패", "Chrome 또는 Edge 설치를 확인하고 다시 실행하세요."
    if "excel" in lower or "jpg" in lower or "png" in lower:
        return "이미지 형식 확인 필요", "가로 160px·세로 90px 이상의 JPG/PNG를 manual 폴더에 넣으세요."
    return "이미지 수집 실패", "인터넷 연결과 post_url을 확인한 뒤 다시 실행하세요. 계속 실패하면 JPG/PNG를 manual 폴더에 넣으세요."


def write_reports(root: Path, rows: list[dict], summary: str) -> None:
    directory = root / "reports"
    directory.mkdir(exist_ok=True)
    text_path = directory / "latest.txt"
    csv_path = directory / "latest.csv"
    temporary_text = directory / "latest.txt.tmp"
    temporary_csv = directory / "latest.csv.tmp"
    try:
        temporary_text.write_text(summary + "\n", encoding="utf-8-sig")
        with temporary_csv.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["원본 행", "캠페인명", "결과", "파일명", "게시물 URL", "사유", "조치 방법", "상세 오류"])
            labels = {"existing": "기존 이미지 사용", "downloaded": "수집 완료", "manual": "직접 제공한 이미지 사용",
                      "preserved": "입력의 기존 이미지/셀 유지",
                      "failed": "이미지 없음/확인 필요", "kept": "갱신 실패·기존 이미지 유지"}
            for row in rows:
                reason, action = failure_guidance(row.get("error", "")) if row.get("error") else ("", "")
                values = [row.get("row", ""), row.get("name", ""), labels.get(row.get("status"), row.get("status", "")),
                          row.get("file") or row.get("expected_file", ""), row.get("post_url", ""), reason, action,
                          row.get("error", "")]
                # CSV is opened directly in Excel by operators; keep formula-like text literal.
                writer.writerow(["'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value for value in values])
        os.replace(temporary_text, text_path)
        os.replace(temporary_csv, csv_path)
    finally:
        temporary_text.unlink(missing_ok=True)
        temporary_csv.unlink(missing_ok=True)
