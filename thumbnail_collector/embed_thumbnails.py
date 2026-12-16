"""Create image-filled XLSX files without Excel; retain legacy diagnostic helpers."""

from __future__ import annotations

import argparse
from dataclasses import replace
import gc
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import sys
import time
import tempfile
import subprocess
import uuid
from xml.etree import ElementTree as ET
from xml.dom import minidom
from zipfile import ZipFile

sys.dont_write_bytecode = True

from PIL import Image

from bp_naming import _end_date, naming_for
from bp_workbook import DEFAULT_SHEET, _normalized, _sheet_path, load_entries
from excel_thumbnail_validation import validate_embedding


def read_shared(path: Path) -> bytes:
    """Allow reads when a Windows process has requested delete sharing."""
    try:
        return path.read_bytes()
    except PermissionError:
        if os.name != "nt":
            raise
        import win32con
        import win32file

        handle = win32file.CreateFile(
            str(path.resolve()), win32con.GENERIC_READ,
            win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
            None, win32con.OPEN_EXISTING, 0, None,
        )
        try:
            return win32file.ReadFile(handle, win32file.GetFileSize(handle))[1]
        finally:
            handle.Close()


def build_image_mapping(
    source: Path, review: Path, image_dir: Path, sheet_name: str = DEFAULT_SHEET,
) -> tuple[str, list[dict], int]:
    """Match reviewed filenames to the current source by campaign identity."""
    actual_name, entries = load_entries(source, sheet_name)
    _, reviewed = load_entries(review, sheet_name)
    by_identity: dict[tuple[str, str, str], list] = {}
    for entry in reviewed:
        date = entry.metadata.get("end_date")
        if date:
            key = (entry.url, entry.name, _end_date(date))
            by_identity.setdefault(key, []).append(entry)

    images = []
    used_stems: set[str] = set()
    extensions = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
    for entry in entries:
        date = entry.metadata.get("end_date")
        if not date:
            continue
        dated = _end_date(date)
        resolved = entry
        if not entry.metadata.get("display_sort"):
            matches = by_identity.get((entry.url, entry.name, dated), [])
            if len(matches) != 1:
                raise ValueError(f"Row {entry.row}: no unique matching reviewed campaign")
            resolved = replace(entry, metadata={
                **entry.metadata,
                "display_sort": matches[0].metadata.get("display_sort", ""),
            })
        stem = naming_for(resolved).stem
        if stem in used_stems:
            raise ValueError(f"Duplicate filename: {stem}")
        used_stems.add(stem)
        paths = [p for p in image_dir.iterdir()
                 if p.is_file() and p.stem == stem and p.suffix.lower() in extensions]
        if len(paths) > 1:
            raise ValueError(f"Multiple images for {stem}")
        if not paths:
            continue
        with Image.open(paths[0]) as picture:
            picture.load()
            if min(picture.size) < 1:
                raise ValueError(f"Invalid image dimensions: {paths[0]}")
        images.append({
            "row": entry.row, "path": paths[0].resolve(), "name": entry.name,
            "url": entry.url, "stem": stem,
        })
    return actual_name, images, len(entries)


def inspect_columns(path: Path, sheet_name: str, header_row: int = 6) -> dict[str, int]:
    """Read the header without loading Excel drawings or the entire workbook."""
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        sheet = workbook[sheet_name]
        values = next(sheet.iter_rows(min_row=header_row, max_row=header_row, values_only=True))
        result = {}
        for column, value in enumerate(values, 1):
            if value is None:
                continue
            normalized = _normalized(str(value))
            if normalized in {"campaignimage", "이미지"}:
                result["localimage"] = column
            normalized = {"campaignname": "name", "캠페인명": "name", "url": "posturl",
                          "campaignimage": "thumbnail", "이미지": "thumbnail"}.get(normalized, normalized)
            if normalized in result and normalized in {"name", "posturl", "displaysort", "thumbnail"}:
                raise ValueError(f"Duplicate workbook header: {value}")
            result[normalized] = column
        if "posturl" not in result or "name" not in result:
            raise ValueError("Expected Name and post_url headers")
        return result
    finally:
        workbook.close()


def _delete_owned_shapes(sheet) -> None:
    """Delete only this pipeline's pictures, including renamed/deleted campaigns."""
    for index in range(sheet.Shapes.Count, 0, -1):
        shape = sheet.Shapes.Item(index)
        if shape.Name.startswith(("slcc_unpk_", "slcc_local_")):
            shape.Delete()


def edit_with_excel(
    path: Path, sheet_name: str, images: list[dict], *,
    sort_updates: dict[int, int] | None = None, header_row: int = 6,
    sort_column: int = 10, thumbnail_column: int | None = None, _worker: bool = False,
) -> int:
    """Use a private Excel instance; never close a user's running workbook."""
    import pythoncom
    import win32com.client

    # Excel may lock even our private staging file against normal Python opens.
    # Read the saved headers before opening it through COM.
    headers = inspect_columns(path, sheet_name, header_row)
    if "localimage" in headers and not _worker:
        job = path.parent / (".excel_job_" + uuid.uuid4().hex + ".json")
        payload = {"path": str(path.resolve()), "sheet": sheet_name, "images": images,
                   "options": {"sort_updates": sort_updates, "header_row": header_row,
                               "sort_column": sort_column, "thumbnail_column": thumbnail_column}}
        try:
            job.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "--edit-worker", str(job)],
                                    capture_output=True, encoding="utf-8", errors="strict", timeout=900,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if result.returncode:
                raise ValueError("셀 내부 이미지 생성에 실패했습니다.\n" + result.stderr.strip())
            return json.loads(result.stdout)["column"]
        finally:
            job.unlink(missing_ok=True)
    pythoncom.CoInitialize()
    excel = workbook = sheet = shape = cell = process_handle = None
    try:
        excel = win32com.client.DispatchEx("Excel.Application")
        if os.name == "nt":
            try:
                import win32api
                import win32con
                import win32process
                _, process_id = win32process.GetWindowThreadProcessId(excel.Hwnd)
                process_handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, process_id)
            except (AttributeError, OSError):
                process_handle = None
        excel.Visible = False
        excel.DisplayAlerts = False
        excel.EnableEvents = False
        excel.AskToUpdateLinks = False
        excel.AutomationSecurity = 3
        excel.ScreenUpdating = False
        workbook = excel.Workbooks.Open(str(path.resolve()), UpdateLinks=0, ReadOnly=False)
        if workbook.ReadOnly:
            raise ValueError("Excel opened the staging workbook read-only")
        excel.Calculation = -4135  # xlCalculationManual
        excel.CalculateBeforeSave = False
        sheet = workbook.Worksheets(sheet_name)
        column = thumbnail_column or headers.get("thumbnail") or headers["posturl"] + 1
        if headers.get("thumbnail") not in {None, column}:
            raise ValueError("A thumbnail column already exists in another location")
        for row, value in (sort_updates or {}).items():
            if isinstance(row, bool) or not isinstance(row, int) or row <= header_row:
                raise ValueError(f"Invalid display_sort row: {row!r}")
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"Invalid display_sort at row {row}: {value!r}")
            cell = sheet.Cells(row, sort_column)
            old = cell.Value
            blank = old is None or (isinstance(old, str) and not old.strip())
            if cell.HasFormula or (not blank and (isinstance(old, bool) or old != value)):
                raise ValueError(f"Refusing to overwrite existing display_sort at row {row}")
            if blank:
                cell.Value = value
        cell = None
        if "thumbnail" not in headers:
            sheet.Columns(column).Insert(Shift=-4161, CopyOrigin=0)
        if "thumbnail" not in headers:
            sheet.Cells(header_row, column).Value = "thumbnail"
        local_layout = "localimage" in headers
        if local_layout:
            # PlacePictureInCell acts on the active selection and silently
            # leaves a floating shape behind when screen updating is disabled.
            excel.ScreenUpdating = True
        if not local_layout:
            sheet.Columns(column).ColumnWidth = 32

        _delete_owned_shapes(sheet)
        shape = None
        for item in images:
            row = item["row"]
            if not local_layout:
                sheet.Rows(row).RowHeight = max(float(sheet.Rows(row).RowHeight), 112.0)
            cell = sheet.Cells(row, column)
            with Image.open(item["path"]) as picture:
                width, height = picture.size
            cell_width, cell_height = float(cell.Width), float(cell.Height)
            if cell_width <= 0 or cell_height <= 0:
                raise ValueError(f"{row}행 이미지 셀이 숨겨져 있거나 크기가 0입니다.")
            if local_layout:
                from incell_images import render_cell_image
                render_cell_image(item["path"], item["rendered_path"], cell_width, cell_height)
                shape = sheet.Shapes.AddPicture(str(item["rendered_path"]), 0, -1,
                                                float(cell.Left), float(cell.Top), cell_width, cell_height)
                shape.Name = item["stem"]
                sheet.Activate()
                shape.Select()
                count = sheet.Shapes.Count
                try:
                    shape.PlacePictureInCell()
                except Exception as error:
                    raise ValueError("현재 Excel에서 셀 내부 이미지 변환에 실패했습니다. Microsoft 365 또는 Excel 2024의 셀에 배치 기능이 필요합니다.") from error
                shape = None
                if sheet.Shapes.Count != count - 1 or cell.Value is None:
                    raise ValueError(f"{row}행이 실제 셀 내부 이미지로 변환되지 않았습니다.")
                cell = None
                continue
            scale = min((cell_width - 8) / width, (cell_height - 8) / height)
            width_pt, height_pt = width * scale, height * scale
            left = float(cell.Left) + (float(cell.Width) - width_pt) / 2
            top = float(cell.Top) + (float(cell.Height) - height_pt) / 2
            shape = sheet.Shapes.AddPicture(
                str(item["path"]), 0, -1, left, top, width_pt, height_pt,
            )
            shape.Name = item["stem"]
            shape.AlternativeText = json.dumps({
                "pipeline": 1, "url": item["url"], "name": item["name"],
                "filename": Path(item["path"]).name,
                "sha256": hashlib.sha256(Path(item["path"]).read_bytes()).hexdigest(),
            }, ensure_ascii=False)
            shape.LockAspectRatio = -1
            shape.Placement = 1  # xlMoveAndSize
            if shape.TopLeftCell.Row != row or shape.TopLeftCell.Column != column:
                raise ValueError(f"Image anchor mismatch for {item['stem']}")
            cell = None
        shape = None
        # Show the edited sheet when this workbook is next opened.
        sheet.Activate()
        workbook.Save()
        return column
    finally:
        shape = sheet = cell = crop = None
        gc.collect()
        try:
            if workbook is not None:
                workbook.Close(SaveChanges=False)
        finally:
            workbook = None
            gc.collect()
            try:
                if excel is not None:
                    excel.Quit()
            finally:
                excel = None
                gc.collect()
                if process_handle is not None:
                    import win32event
                    win32event.WaitForSingleObject(process_handle, 5000)
                    process_handle.Close()
                    process_handle = None
                pythoncom.CoUninitialize()


def check_desktop_image_cells(sheet, addresses):
    """A cached #VALUE! in XML is normal; an error displayed by Excel is not."""
    for address in addresses:
        cell = sheet.Range(address)
        try:
            rich = cell.HasRichDataType
        except AttributeError as error:
            raise ValueError("현재 Excel은 셀 내부 이미지를 확인할 수 없습니다. 셀에 배치를 지원하는 Excel이 필요합니다.") from error
        if rich is not True or str(cell.Text).strip() in {"#VALUE!", "#UNKNOWN!", "#NAME?", "#REF!"}:
            raise ValueError(f"{address} 셀의 이미지를 데스크톱 Excel에서 표시하지 못합니다. 기존 결과는 교체하지 않았습니다.")
    return len(addresses)


def verify_desktop_cell_images(path, sheet_name, *, normalize=False, _worker=False):
    """Roundtrip only a private stage; reopen and check native image recognition."""
    from incell_images import read_cell_images
    addresses = list(read_cell_images(path, sheet_name))
    if not addresses:
        return 0
    if not _worker:
        job = path.parent / (".desktop_job_" + uuid.uuid4().hex + ".json")
        try:
            job.write_text(json.dumps({"path": str(path.resolve()), "sheet": sheet_name,
                                       "normalize": normalize}, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()),
                                     "--desktop-check", str(job)], capture_output=True,
                                    encoding="utf-8", errors="strict", timeout=900,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if result.returncode:
                raise ValueError("데스크톱 Excel 이미지 재열기 검증에 실패했습니다.\n" + result.stderr.strip())
            checked = json.loads(result.stdout)["checked"]
            if normalize:
                # A fresh Excel process must also recognize the saved file;
                # reopening in the writing instance can reuse its image cache.
                return verify_desktop_cell_images(path, sheet_name)
            return checked
        finally:
            job.unlink(missing_ok=True)
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    excel = workbook = sheet = None
    process_handle = None
    try:
        excel = win32com.client.DispatchEx("Excel.Application")
        if os.name == "nt":
            import win32api
            import win32con
            import win32process
            _, process_id = win32process.GetWindowThreadProcessId(excel.Hwnd)
            process_handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, process_id)
        excel.Visible = False
        excel.DisplayAlerts = False
        excel.EnableEvents = False
        excel.AskToUpdateLinks = False
        excel.AutomationSecurity = 3
        workbook = excel.Workbooks.Open(str(path.resolve()), UpdateLinks=0, ReadOnly=not normalize)
        sheet = workbook.Worksheets(sheet_name)
        check_desktop_image_cells(sheet, addresses)
        if normalize:
            if workbook.ReadOnly:
                raise ValueError("검증용 임시 엑셀이 읽기 전용으로 열렸습니다.")
            excel.Calculation = -4135
            excel.CalculateBeforeSave = False
            workbook.Save()
            sheet = None
            workbook.Close(SaveChanges=False)
            workbook = None
            workbook = excel.Workbooks.Open(str(path.resolve()), UpdateLinks=0, ReadOnly=True)
            sheet = workbook.Worksheets(sheet_name)
        return check_desktop_image_cells(sheet, addresses)
    finally:
        sheet = None
        try:
            if workbook is not None:
                workbook.Close(SaveChanges=False)
        finally:
            workbook = None
            gc.collect()
            try:
                if excel is not None:
                    excel.Quit()
            finally:
                excel = None
                gc.collect()
                if process_handle is not None:
                    import win32event
                    win32event.WaitForSingleObject(process_handle, 5000)
                    process_handle.Close()
                pythoncom.CoUninitialize()


def preserve_embedded_originals(
    path: Path, images: list[dict], sheet_name: str | None = None,
) -> None:
    """Restore exact downloaded bytes if Excel recompressed inserted pictures.

    Restore original bytes and, when Excel changed format, use a new media part
    with its own content type and picture relationship. Cell XML is untouched.
    """
    drawing_ns = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
    image_ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
    relation_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    if os.name == "nt":
        from pipeline_support import ensure_replaceable
        deadline = time.monotonic() + 5
        while True:
            try:
                ensure_replaceable(path)
                with path.open("rb") as stream:
                    stream.read(1)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                # Excel can release a just-saved picture workbook shortly
                # after Quit returns. Wait only for this private staging file.
                time.sleep(0.1)
    expected = {image["stem"]: image for image in images}
    found: set[str] = set()
    replacements: dict[str, bytes] = {}
    additions: dict[str, bytes] = {}
    converted: dict[str, list[tuple[str, str, str]]] = {}
    temporary = path.with_suffix(".media.xlsx")
    try:
        with ZipFile(path) as archive:
            drawing_parts = None
            if sheet_name is not None:
                sheet_part = _sheet_path(archive, sheet_name)
                folder, filename = posixpath.split(sheet_part)
                sheet_relpath = posixpath.join(folder, "_rels", filename + ".rels")
                sheet_relations = (
                    ET.fromstring(archive.read(sheet_relpath))
                    if sheet_relpath in archive.namelist() else []
                )
                drawing_parts = {
                    relation.attrib["Target"].lstrip("/")
                    if relation.attrib["Target"].startswith("/") else
                    posixpath.normpath(posixpath.join(folder, relation.attrib["Target"]))
                    for relation in sheet_relations
                    if relation.attrib.get("Type", "").endswith("/drawing")
                    and relation.attrib.get("TargetMode") != "External"
                }
            for part in archive.namelist():
                if not part.startswith("xl/drawings/") or not part.endswith(".xml"):
                    continue
                if drawing_parts is not None and part not in drawing_parts:
                    continue
                folder, filename = posixpath.split(part)
                relpath = posixpath.join(folder, "_rels", filename + ".rels")
                if relpath not in archive.namelist():
                    continue
                relations = {r.attrib["Id"]: r.attrib for r in ET.fromstring(archive.read(relpath))}
                root = ET.fromstring(archive.read(part))
                for picture in root.findall(f".//{{{drawing_ns}}}pic"):
                    properties = picture.find(f"{{{drawing_ns}}}nvPicPr/{{{drawing_ns}}}cNvPr")
                    name = properties.attrib.get("name") if properties is not None else None
                    if name not in expected:
                        continue
                    if name in found:
                        raise ValueError(f"Duplicate embedded image name: {name}")
                    found.add(name)
                    blip = picture.find(f"{{{drawing_ns}}}blipFill/{{{image_ns}}}blip")
                    relation = relations[blip.attrib[f"{{{relation_ns}}}embed"]]
                    if relation.get("TargetMode") == "External":
                        raise ValueError(f"Unexpected external image: {name}")
                    target = relation["Target"]
                    media = (target.lstrip("/") if target.startswith("/") else
                             posixpath.normpath(posixpath.join(folder, target)))
                    if not media.startswith("xl/media/"):
                        raise ValueError(f"Unexpected image part: {media}")
                    original = Path(expected[name]["path"]).read_bytes()
                    current = archive.read(media)
                    with Image.open(io.BytesIO(original)) as before, Image.open(io.BytesIO(current)) as after:
                        if before.format != after.format:
                            formats = {"JPEG": (".jpg", "image/jpeg"), "PNG": (".png", "image/png")}
                            if before.format not in formats:
                                raise ValueError(f"Unsupported original image format: {name}")
                            extension, content_type = formats[before.format]
                            restored = f"xl/media/original_{uuid.uuid4().hex}{extension}"
                            if restored in archive.namelist() or restored in additions:
                                raise ValueError("Duplicate restored media path")
                            additions[restored] = original
                            converted.setdefault(part, []).append((name, restored, content_type))
                            continue
                    if media in replacements and replacements[media] != original:
                        raise ValueError(f"Different pictures share the same media part: {media}")
                    replacements[media] = original
            if found != set(expected):
                raise ValueError("Some inserted images are missing from the saved workbook")
            if converted:
                content_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
                package_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
                content = minidom.parseString(archive.read("[Content_Types].xml"))
                # DOM preserves namespace declarations, including Excel's unused
                # extension prefixes referenced by mc:Ignorable attributes.
                for part, items in converted.items():
                    folder, filename = posixpath.split(part)
                    relpath = posixpath.join(folder, "_rels", filename + ".rels")
                    drawing = minidom.parseString(archive.read(part))
                    relations = minidom.parseString(archive.read(relpath))
                    by_name = {}
                    for pic in drawing.getElementsByTagNameNS(drawing_ns, "pic"):
                        props = pic.getElementsByTagNameNS(drawing_ns, "cNvPr")
                        if props:
                            by_name[props[0].getAttribute("name")] = pic
                    for name, media, content_type in items:
                        blip = by_name[name].getElementsByTagNameNS(image_ns, "blip")[0]
                        attribute = blip.getAttributeNodeNS(relation_ns, "embed")
                        rid = "rIdOriginal" + uuid.uuid4().hex
                        blip.setAttributeNS(relation_ns, attribute.name, rid)
                        rel_root = relations.documentElement
                        prefix = rel_root.prefix + ":" if rel_root.prefix else ""
                        rel = relations.createElementNS(package_ns, prefix + "Relationship")
                        rel.setAttribute("Id", rid)
                        rel.setAttribute("Type", relation_ns + "/image")
                        rel.setAttribute("Target", posixpath.relpath(media, folder))
                        rel_root.appendChild(rel)
                        content_root = content.documentElement
                        prefix = content_root.prefix + ":" if content_root.prefix else ""
                        override = content.createElementNS(content_ns, prefix + "Override")
                        override.setAttribute("PartName", "/" + media)
                        override.setAttribute("ContentType", content_type)
                        content_root.appendChild(override)
                    replacements[part] = drawing.toxml(encoding="utf-8")
                    replacements[relpath] = relations.toxml(encoding="utf-8")
                replacements["[Content_Types].xml"] = content.toxml(encoding="utf-8")
            with ZipFile(temporary, "w") as output:
                for info in archive.infolist():
                    data = replacements[info.filename] if info.filename in replacements else archive.read(info.filename)
                    output.writestr(info, data)
                for part, data in additions.items():
                    output.writestr(part, data)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def embed(source: Path, review: Path, image_dir: Path, sheet_name: str) -> dict:
    source = source.resolve()
    original = read_shared(source)
    original_hash = hashlib.sha256(original).hexdigest()
    backup_dir = source.parent / "backups"
    backup_dir.mkdir(exist_ok=True)
    backup = backup_dir / f"{source.stem}_before_thumbnails_{original_hash[:8]}.xlsx"
    if backup.exists():
        if backup.read_bytes() != original:
            raise ValueError("Existing backup does not match the source")
    else:
        with backup.open("xb") as stream:
            stream.write(original)
    actual_name, images, total = build_image_mapping(backup, review, image_dir, sheet_name)
    if not images:
        raise ValueError("No matching downloaded thumbnails found")
    print(f"Matched {len(images)}/{total} campaigns; backup: {backup}", flush=True)
    stage = source.parent / f".thumbnail_embed_{uuid.uuid4().hex}.xlsx"
    try:
        stage.write_bytes(original)
        column = edit_with_excel(stage, actual_name, images)
        preserve_embedded_originals(stage, images, actual_name)
        print("Excel saved; checking all original cells, links and embedded images...", flush=True)
        validation = validate_embedding(backup, stage, actual_name, column, images)
        if hashlib.sha256(read_shared(source)).hexdigest() != original_hash:
            raise ValueError("Source changed during editing; refusing to replace it")
        try:
            os.replace(stage, source)
            output = source
        except PermissionError:
            # Preserve a verified result if the source is locked in another app.
            output = source.with_name(f"{source.stem}_with_thumbnails.xlsx")
            if output.exists():
                raise ValueError(f"Source is locked and output already exists: {output}")
            stage.rename(output)
        return {
            "output": str(output), "backup": str(backup),
            "embedded": len(images), "without_image": total - len(images),
            "validation": validation,
        }
    finally:
        if stage.exists():
            stage.unlink()


def edit_without_excel(
    path: Path, sheet_name: str, images: list[dict], *,
    sort_updates: dict[int, int] | None = None, header_row: int = 6,
    sort_column: int = 10, thumbnail_column: int | None = None,
) -> int:
    """Edit only a private XLSX copy; never start a desktop application."""
    headers = inspect_columns(path, sheet_name, header_row)
    if "localimage" in headers:
        from xlsx_cell_writer import edit_local_without_excel
        writer = edit_local_without_excel
    else:
        from xlsx_drawing_writer import edit_bp_without_excel
        writer = edit_bp_without_excel
    return writer(path, sheet_name, images, sort_updates=sort_updates,
                  header_row=header_row, sort_column=sort_column,
                  thumbnail_column=thumbnail_column)


def validate_without_excel(before, after, sheet_name, column, images, **options):
    """Validate preservation and package relationships without COM."""
    from xlsx_package_validation import validate_preserved_parts
    from xlsx_cell_writer import validate_cell_package
    validate_preserved_parts(before, after, sheet_name, images,
                             sort_updates=options.get("sort_updates"),
                             sort_column=options.get("sort_column", 10),
                             preserve_dimensions=options.get("require_cell_fill", False),
                             thumbnail_column=column)
    cell_count = validate_cell_package(after, sheet_name)
    result = validate_embedding(before, after, sheet_name, column, images, **options)
    result["package_cell_images"] = cell_count
    result["writer"] = "xlsx_direct"
    return result


def apply_pipeline_workbook(
    source: Path, sheet_name: str, images: list[dict], sort_updates: dict[int, int],
    header_row: int = 6, sort_column: int = 10, thumbnail_column: int | None = None,
    *, expected_source_hash: str | None = None, output_path: Path | None = None,
) -> dict:
    """Commit one verified update; original remains intact on any failed check.

    Image paths may point to pipeline staging files. Their filenames and bytes
    are retained in the workbook. Only blank display_sort values are filled.
    Existing pipeline pictures are replaced as a set, so removed campaigns do
    not leave stale thumbnails. An unchanged workbook is never resaved.
    With output_path, the input is preserved and an existing output is backed up.
    """
    source = Path(source).resolve()
    original = read_shared(source)
    original_hash = hashlib.sha256(original).hexdigest()
    if expected_source_hash is not None and original_hash != expected_source_hash:
        raise ValueError("The source workbook changed during the run. Close Excel and run again.")
    output = Path(output_path).resolve() if output_path is not None else source
    if output_path is not None and output == source:
        raise ValueError("The output workbook must differ from the input workbook")
    output.parent.mkdir(parents=True, exist_ok=True)
    previous = original if output == source else read_shared(output) if output.exists() else None
    snapshot = output.parent / f".thumbnail_source_{uuid.uuid4().hex}.xlsx"
    comparison = (snapshot if output == source else
                  output.parent / f".thumbnail_previous_{uuid.uuid4().hex}.xlsx"
                  if previous is not None else None)
    try:
        snapshot.write_bytes(original)
        if comparison is not None and comparison != snapshot:
            comparison.write_bytes(previous)
        return _apply_pipeline_snapshot(
            source, snapshot, original, original_hash, sheet_name, images,
            sort_updates, header_row, sort_column, thumbnail_column,
            output, previous, comparison,
        )
    finally:
        if comparison is not None and comparison != snapshot and comparison.exists():
            comparison.unlink()
        if snapshot.exists():
            snapshot.unlink()


def _apply_pipeline_snapshot(
    source: Path, snapshot: Path, original: bytes, original_hash: str,
    sheet_name: str, images: list[dict], sort_updates: dict[int, int],
    header_row: int, sort_column: int, thumbnail_column: int | None,
    output: Path, previous: bytes | None, comparison: Path | None,
) -> dict:
    # Standard Python file opens do not request FILE_SHARE_DELETE on Windows.
    # Inspect only this private copy; read_shared handles the original workbook.
    headers = inspect_columns(snapshot, sheet_name, header_row)
    if sort_updates and headers.get("displaysort") != sort_column:
        raise ValueError("display_sort column does not match the current workbook header")
    if "localimage" in headers:
        column = thumbnail_column or headers["thumbnail"]
    else:
        from xlsx_drawing_writer import choose_bp_thumbnail_column
        column = thumbnail_column or choose_bp_thumbnail_column(snapshot, sheet_name, header_row)
    if not 1 <= column < 16384:
        raise ValueError("Invalid thumbnail column")
    if headers.get("thumbnail") not in {None, column}:
        raise ValueError("A thumbnail column already exists in another location")
    seen_rows: set[int] = set()
    seen_names: set[str] = set()
    for image in images:
        row, stem = image["row"], image["stem"]
        if not isinstance(row, int) or isinstance(row, bool) or row <= header_row:
            raise ValueError(f"Invalid thumbnail row: {row!r}")
        if re.fullmatch(r"(?:slcc_unpk_[0-9]{8}|slcc_local_[a-f0-9]{20})_[1-9][0-9]*", stem) is None:
            raise ValueError(f"Invalid thumbnail name: {stem}")
        if row in seen_rows or stem in seen_names:
            raise ValueError(f"Duplicate campaign row or thumbnail name: {row}, {stem}")
        seen_rows.add(row)
        seen_names.add(stem)
        with Image.open(image["path"]) as picture:
            picture.verify()

    validation_options = {
        "sort_updates": sort_updates, "header_row": header_row, "sort_column": sort_column,
        "require_provenance_hash": True,
        "require_cell_fill": "localimage" in headers,
        "require_incell": "localimage" in headers,
        "append_thumbnail_column": "thumbnail" not in headers,
        "require_bp_previews": "localimage" not in headers,
        "require_private_provenance": "localimage" in headers,
    }
    previous_hash = hashlib.sha256(previous).hexdigest() if previous is not None else None

    def check_unchanged(phase):
        if hashlib.sha256(read_shared(source)).hexdigest() != original_hash:
            raise ValueError(f"The source workbook changed during {phase}. Run again.")
        if output != source:
            current_hash = hashlib.sha256(read_shared(output)).hexdigest() if output.exists() else None
            if current_hash != previous_hash:
                raise ValueError(f"The output workbook changed during {phase}. Run again.")

    if comparison is not None:
        try:
            validation = validate_without_excel(snapshot, comparison, sheet_name, column, images, **validation_options)
        except ValueError:
            # The completed stage must pass every preservation check below.
            pass
        else:
            check_unchanged("validation")
            return {
                "output": str(output), "backup": None, "embedded": len(images),
                "updated_sorts": 0, "changed": False, "validation": validation,
            }

    check_unchanged("validation")
    backup = None
    if previous is not None:
        backup_dir = output.parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup = backup_dir / f"{output.stem}_before_pipeline_{previous_hash[:12]}.xlsx"
        if backup.exists():
            if backup.read_bytes() != previous:
                raise ValueError("Existing backup does not match the output workbook")
        else:
            with backup.open("xb") as stream:
                stream.write(previous)
    stage = output.parent / f".thumbnail_embed_{uuid.uuid4().hex}.xlsx"
    rendering = tempfile.TemporaryDirectory(prefix=".incell_", dir=output.parent) if "localimage" in headers else None
    if rendering is not None:
        images = [{**image, "rendered_path": Path(rendering.name) / (image["stem"] + ".png")} for image in images]
    try:
        stage.write_bytes(original)
        actual_column = edit_without_excel(
            stage, sheet_name, images, sort_updates=sort_updates,
            header_row=header_row, sort_column=sort_column, thumbnail_column=column,
        )
        print("  Excel 실행 없이 만든 파일의 이미지·서식·한글·수식 보존을 검증합니다.", flush=True)
        validation = validate_without_excel(
            snapshot, stage, sheet_name, actual_column, images, **validation_options,
        )
        check_unchanged("editing")
        try:
            os.replace(stage, output)
        except PermissionError as error:
            raise PermissionError(
                "The output workbook is open or locked. Close it in Excel and run again. "
                "The existing workbook has not been replaced."
            ) from error
        return {
            "output": str(output), "backup": str(backup) if backup is not None else None,
            "embedded": len(images),
            "updated_sorts": validation["updated_sorts"], "changed": True,
            "validation": validation,
        }
    finally:
        if rendering is not None:
            rendering.cleanup()
        if stage.exists():
            stage.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--review", type=Path, default=Path("review/bp_naming_plan_v2.xlsx"))
    parser.add_argument("--images", type=Path, default=Path("thumbnails"))
    parser.add_argument("--sheet", default=DEFAULT_SHEET)
    args = parser.parse_args()
    try:
        print(embed(args.input, args.review, args.images, args.sheet))
    except Exception as error:
        print(f"Embedding failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--desktop-check":
        job = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        checked = verify_desktop_cell_images(Path(job["path"]), job["sheet"],
                                             normalize=job["normalize"], _worker=True)
        print(json.dumps({"checked": checked}))
    elif len(sys.argv) == 3 and sys.argv[1] == "--edit-worker":
        job = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        options = job["options"]
        options["sort_updates"] = {int(row): value for row, value in (options["sort_updates"] or {}).items()}
        column = edit_with_excel(Path(job["path"]), job["sheet"], job["images"], _worker=True, **options)
        print(json.dumps({"column": column}))
    else:
        raise SystemExit(main())
