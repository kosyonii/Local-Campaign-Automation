"""Read-only checks for adding embedded thumbnails with native Excel.

Worksheet XML is streamed because the supplied workbook contains a worksheet
with approximately one million formatted, otherwise empty rows. No workbook is
loaded or saved through openpyxl; its formula translator is used only if Excel
stores an existing formula as a shared formula.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile


_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_CELL = re.compile(r"(\$?)([A-Z]+)(\$?)([0-9]+)\Z")
_NS = {"s": _S, "xdr": _XDR, "a": _A}


def _coordinate(address: str) -> tuple[int, int]:
    match = _CELL.fullmatch(address)
    if match is None:
        raise ValueError(f"Unsupported cell address: {address}")
    column = 0
    for letter in match[2]:
        column = column * 26 + ord(letter) - ord("A") + 1
    return column, int(match[4])


def _column_name(number: int) -> str:
    letters = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _shift_address(address: str, column: int, amount: int) -> str:
    result = []
    for endpoint in address.split(":"):
        match = _CELL.fullmatch(endpoint)
        if match is None:
            raise ValueError(f"Unsupported cell range: {address}")
        col, row = _coordinate(endpoint)
        if col >= column:
            col += amount
        result.append(f"{match[1]}{_column_name(col)}{match[3]}{row}")
    return ":".join(result)


def _resolve(part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(part), target))


def _relationships(archive: ZipFile, part: str) -> dict[str, dict[str, str]]:
    folder, filename = posixpath.split(part)
    path = posixpath.join(folder, "_rels", filename + ".rels")
    if path not in archive.namelist():
        return {}
    root = ET.fromstring(archive.read(path))
    return {item.attrib["Id"]: dict(item.attrib) for item in root}


def _text(element: ET.Element | None) -> str:
    """Read plain/rich string text without phonetic pronunciation annotations."""
    if element is None:
        return ""
    chunks = []
    for child in element:
        if child.tag == f"{{{_S}}}t":
            chunks.append(child.text or "")
        elif child.tag == f"{{{_S}}}r":
            chunks.extend(t.text or "" for t in child.findall(f"{{{_S}}}t"))
    return "".join(chunks)


def _shared_strings(archive: ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    result = []
    with archive.open("xl/sharedStrings.xml") as stream:
        stack: list[ET.Element] = []
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                stack.append(element)
                continue
            if element.tag == f"{{{_S}}}si":
                result.append(_text(element))
                if len(stack) > 1:
                    stack[-2].remove(element)
            stack.pop()
    return result


@dataclass
class _Sheet:
    cells: dict[tuple[int, int], tuple[str, object]]
    hyperlinks: Counter
    comments: Counter
    pictures: list[dict]
    cell_images: dict = field(default_factory=dict)


@dataclass
class _Workbook:
    sheets: dict[str, _Sheet]
    media_hashes: set[str]
    media_parts: dict[str, str]
    media_references: dict[str, set[tuple[str, str]]]


def _read_cells_and_links(
    archive: ZipFile, part: str, strings: list[str], relationships: dict
) -> tuple[dict, Counter, list[str]]:
    cells: dict[tuple[int, int], tuple[str, object]] = {}
    links: Counter = Counter()
    drawings = []
    shared_formulas: dict[str, tuple[str, str]] = {}
    pending: list[tuple[str, str]] = []
    array_ranges: list[tuple[int, int, int, int, tuple[int, int]]] = []
    with archive.open(part) as stream:
        stack: list[ET.Element] = []
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                stack.append(element)
                continue
            if element.tag == f"{{{_S}}}c":
                address = element.attrib["r"]
                coordinate = _coordinate(address)
                formula = element.find(f"{{{_S}}}f")
                value = element.find(f"{{{_S}}}v")
                kind = element.attrib.get("t", "n")
                if formula is not None and formula.text and formula.attrib.get("t") == "array":
                    endpoints = formula.attrib.get("ref", address).split(":")
                    first_col, first_row = _coordinate(endpoints[0])
                    last_col, last_row = _coordinate(endpoints[-1])
                    array_ranges.append((first_col, first_row, last_col, last_row, coordinate))
                if (formula is not None and not (formula.text or "").strip()
                        and formula.attrib == {"ca": "1"}
                        and any(first_col <= coordinate[0] <= last_col
                                and first_row <= coordinate[1] <= last_row
                                and coordinate != anchor
                                for first_col, first_row, last_col, last_row, anchor in array_ranges)):
                    # Excel adds this empty recalculate marker to dynamic-array
                    # spill results. It is not an independent formula. Compare
                    # the saved value below; only the array anchor owns a formula.
                    formula = None
                if formula is not None:
                    if formula.attrib.get("t") == "shared":
                        index = formula.attrib["si"]
                        if formula.text:
                            shared_formulas[index] = (address, formula.text)
                            cells[coordinate] = ("formula", formula.text)
                        else:
                            pending.append((address, index))
                    elif formula.text:
                        cells[coordinate] = ("formula", formula.text)
                    else:
                        # Preserve the semantics of data-table formulas too.
                        cells[coordinate] = (
                            "formula_attributes", tuple(sorted(formula.attrib.items()))
                        )
                elif kind == "inlineStr":
                    text = _text(element.find(f"{{{_S}}}is"))
                    if text:
                        cells[coordinate] = ("text", text)
                elif value is not None and value.text is not None:
                    if kind == "s":
                        text = strings[int(value.text)]
                        if text:
                            cells[coordinate] = ("text", text)
                    elif kind in {"str", "d", "e"}:
                        cells[coordinate] = (
                            "text" if kind == "str" else kind, value.text
                        )
                    elif kind == "b":
                        cells[coordinate] = ("boolean", value.text in {"1", "true"})
                    else:
                        try:
                            number = Decimal(value.text)
                        except InvalidOperation as error:
                            raise ValueError(f"Invalid numeric value at {part}!{address}") from error
                        cells[coordinate] = ("number", number)
                element.clear()
            elif element.tag == f"{{{_S}}}row":
                # Removing rows, rather than just clearing them, bounds memory.
                if len(stack) > 1:
                    stack[-2].remove(element)
            elif element.tag == f"{{{_S}}}hyperlink":
                relation_id = element.attrib.get(f"{{{_R}}}id")
                relationship = relationships.get(relation_id, {})
                target = relationship.get("Target", "")
                location = element.attrib.get("location", "")
                if relation_id and not target:
                    raise ValueError(f"Missing hyperlink relationship in {part}")
                links[(element.attrib["ref"], target, location)] += 1
            elif element.tag == f"{{{_S}}}drawing":
                relation_id = element.attrib[f"{{{_R}}}id"]
                relationship = relationships[relation_id]
                if relationship.get("TargetMode") == "External":
                    raise ValueError(f"External drawing in {part}")
                drawings.append(_resolve(part, relationship["Target"]))
            stack.pop()
    if pending:
        from openpyxl.formula.translate import Translator

        for address, index in pending:
            if index not in shared_formulas:
                raise ValueError(f"Missing shared formula {index} in {part}")
            origin, formula = shared_formulas[index]
            expanded = Translator("=" + formula, origin=origin).translate_formula(address)
            cells[_coordinate(address)] = ("formula", expanded[1:])
    return cells, links, drawings


def _pictures(archive: ZipFile, parts: list[str]) -> list[dict]:
    pictures = []
    for part in parts:
        relationships = _relationships(archive, part)
        root = ET.fromstring(archive.read(part))
        for anchor in root:
            origin = anchor.find("xdr:from", _NS)
            for picture in anchor.findall(".//xdr:pic", _NS):
                properties = picture.find("xdr:nvPicPr/xdr:cNvPr", _NS)
                blip = picture.find("xdr:blipFill/a:blip", _NS)
                if properties is None or blip is None:
                    continue
                embed_id = blip.attrib.get(f"{{{_R}}}embed")
                relation = relationships.get(embed_id, {})
                external = bool(blip.attrib.get(f"{{{_R}}}link")) or (
                    relation.get("TargetMode") == "External"
                )
                target = relation.get("Target")
                digest = None
                if target and not external:
                    digest = hashlib.sha256(archive.read(_resolve(part, target))).hexdigest()
                pictures.append({
                    "name": properties.attrib.get("name", ""),
                    "description": properties.attrib.get("descr", ""),
                    "column": int(origin.findtext("xdr:col", namespaces=_NS))
                    if origin is not None else None,
                    "row": int(origin.findtext("xdr:row", namespaces=_NS))
                    if origin is not None else None,
                    "external": external,
                    "sha256": digest,
                    "media_part": _resolve(part, target) if target and not external else None,
                    "relationship": (part, embed_id),
                    "crop": tuple(int(picture.find("xdr:blipFill/a:srcRect", _NS).get(side, "0"))
                                  if picture.find("xdr:blipFill/a:srcRect", _NS) is not None else 0
                                  for side in ("l", "r", "t", "b")),
                })
    return pictures


def _snapshot(path: Path) -> _Workbook:
    with ZipFile(path) as archive:
        strings = _shared_strings(archive)
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships = _relationships(archive, "xl/workbook.xml")
        sheets = {}
        for sheet in workbook.findall("s:sheets/s:sheet", _NS):
            name = sheet.attrib["name"]
            relation = relationships[sheet.attrib[f"{{{_R}}}id"]]
            part = _resolve("xl/workbook.xml", relation["Target"])
            sheet_relationships = _relationships(archive, part)
            cells, hyperlinks, drawings = _read_cells_and_links(
                archive, part, strings, sheet_relationships
            )
            comments: Counter = Counter()
            for link in sheet_relationships.values():
                if link.get("Type", "").endswith("/comments"):
                    comments_root = ET.fromstring(archive.read(_resolve(part, link["Target"])))
                    for comment in comments_root.findall("s:commentList/s:comment", _NS):
                        comments[(comment.attrib["ref"], _text(comment.find("s:text", _NS)))] += 1
            from incell_images import _read_cell_images
            cell_images = {_coordinate(address): record for address, record in _read_cell_images(archive, name).items()}
            for coordinate, record in cell_images.items():
                cells[coordinate] = ("cell_image", record["sha256"])
            sheets[name] = _Sheet(cells, hyperlinks, comments, _pictures(archive, drawings), cell_images)
        media_parts = {
            name: hashlib.sha256(archive.read(name)).hexdigest()
            for name in archive.namelist() if name.startswith("xl/media/") and not name.endswith("/")
        }
        media_references: dict[str, set[tuple[str, str]]] = {}
        for relationship_path in archive.namelist():
            if not relationship_path.endswith(".rels") or "/_rels/" not in relationship_path:
                continue
            folder, filename = relationship_path.rsplit("/_rels/", 1)
            owner = posixpath.join(folder, filename[:-5])
            for relation in ET.fromstring(archive.read(relationship_path)):
                if relation.attrib.get("TargetMode") == "External":
                    continue
                target = _resolve(owner, relation.attrib["Target"])
                if target in media_parts:
                    media_references.setdefault(target, set()).add((owner, relation.attrib["Id"]))
        return _Workbook(sheets, set(media_parts.values()), media_parts, media_references)


def _assert_same(expected: dict | Counter, actual: dict | Counter, label: str) -> None:
    if expected == actual:
        return
    changed = [key for key in expected if key not in actual or expected[key] != actual[key]]
    extra = [key for key in actual if key not in expected]
    raise ValueError(
        f"{label} changed: {len(changed)} missing/modified, {len(extra)} unexpected; "
        f"first affected keys: {(changed + extra)[:5]!r}"
    )


def _cell_dimensions(path, sheet_name, rows, column):
    """Read effective target-cell sizes without loading image data in Excel."""
    from bp_workbook import _sheet_path
    height, width, hidden = Decimal(15), None, False
    row_sizes = {}
    with ZipFile(path) as archive:
        with archive.open(_sheet_path(archive, sheet_name)) as stream:
            for _, element in ET.iterparse(stream, events=("end",)):
                if element.tag == f"{{{_S}}}sheetFormatPr":
                    height = Decimal(element.get("defaultRowHeight", "15"))
                    if element.get("defaultColWidth"):
                        width = Decimal(element.get("defaultColWidth"))
                elif element.tag == f"{{{_S}}}col" and int(element.get("min")) <= column <= int(element.get("max")):
                    if element.get("width"):
                        width = Decimal(element.get("width"))
                    hidden = element.get("hidden", "0") in {"1", "true"}
                elif element.tag == f"{{{_S}}}row" and int(element.get("r")) in rows:
                    row_sizes[int(element.get("r"))] = (Decimal(element.get("ht", str(height))), element.get("hidden", "0") in {"1", "true"})
                element.clear()
    return width, hidden, {row: row_sizes.get(row, (height, False)) for row in rows}


def validate_embedding(
    before: Path,
    after: Path,
    sheet_name: str,
    thumbnail_column: int,
    images: list[dict],
    *,
    sort_updates: dict[int, int] | None = None,
    header_row: int = 6,
    sort_column: int = 10,
    require_provenance_hash: bool = False,
    require_cell_fill: bool = False,
    require_incell: bool = False,
    append_thumbnail_column: bool = False,
    require_bp_previews: bool = False,
    require_private_provenance: bool = False,
) -> dict:
    """Validate preservation, campaign placement and genuinely embedded images.

    ``thumbnail_column`` is one-based. Each image supplies ``row``, ``path``,
    ``name``, ``url`` and ``stem``; its Excel shape must be named exactly ``stem``.
    A pre-existing ``thumbnail`` header supports idempotent reruns.
    Formula results may recalculate, but the formula expressions must survive.
    """
    if not 1 <= thumbnail_column < 16384:
        raise ValueError("thumbnail_column must allow insertion within Excel columns")
    source, result = _snapshot(Path(before)), _snapshot(Path(after))
    if list(source.sheets) != list(result.sheets):
        raise ValueError("Worksheet names or order changed")
    if sheet_name not in source.sheets:
        raise ValueError(f"Worksheet not found: {sheet_name}")
    header = (thumbnail_column, header_row)
    from bp_workbook import _normalized
    original_header = source.sheets[sheet_name].cells.get(header)
    local = (original_header is not None and original_header[0] == "text"
             and _normalized(str(original_header[1])) in {"campaignimage", "이미지"})
    expected_header = original_header if local else ("text", "thumbnail")
    existing = local or original_header == ("text", "thumbnail")
    if append_thumbnail_column and not existing:
        occupied = [coordinate for coordinate in source.sheets[sheet_name].cells
                    if coordinate[0] >= thumbnail_column]
        if occupied:
            raise ValueError("New thumbnail column must be after existing cells")
    shift = 0 if existing or append_thumbnail_column else 1
    if result.sheets[sheet_name].cells.get(header) != expected_header:
        raise ValueError("Missing thumbnail header at the requested column/header row")
    if require_cell_fill:
        rows = {image["row"] for image in images}
        old_width, old_hidden, old_rows = _cell_dimensions(before, sheet_name, rows, thumbnail_column)
        new_width, new_hidden, new_rows = _cell_dimensions(after, sheet_name, rows, thumbnail_column)
        if old_hidden != new_hidden or (old_width is not None and (new_width is None or abs(old_width - new_width) > Decimal("0.000001"))):
            raise ValueError("Original image column width changed")
        _assert_same(old_rows, new_rows, "Original image row heights")

    changed_sorts = 0
    approved_sorts: dict[tuple[int, int], tuple[str, object]] = {}
    source_cells = source.sheets[sheet_name].cells
    if sort_updates:
        from bp_workbook import _normalized

        sort_header = source_cells.get((sort_column, header_row), ("", ""))
        if sort_header[0] != "text" or _normalized(str(sort_header[1])) != "displaysort":
            raise ValueError("Missing display_sort header at the requested column")
    for row, value in (sort_updates or {}).items():
        if isinstance(row, bool) or not isinstance(row, int) or row <= header_row:
            raise ValueError(f"Invalid display_sort row: {row!r}")
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"Invalid display_sort at row {row}: {value!r}")
        old = source_cells.get((sort_column, row))
        blank = old is None or (old[0] == "text" and not str(old[1]).strip())
        if blank:
            new_column = sort_column + shift if sort_column >= thumbnail_column else sort_column
            approved_sorts[(new_column, row)] = ("number", Decimal(value))
            changed_sorts += 1
        elif old != ("number", Decimal(value)):
            raise ValueError(f"Refusing to overwrite existing display_sort at row {row}")

    for name, original in source.sheets.items():
        updated = result.sheets[name]
        offset = shift if name == sheet_name else 0
        expected_cells = {
            (col + offset if col >= thumbnail_column else col, row): value
            for (col, row), value in original.cells.items()
        }
        if name == sheet_name and not existing:
            expected_cells[header] = ("text", "thumbnail")
        if name == sheet_name:
            expected_cells.update(approved_sorts)
            if require_incell:
                for image in images:
                    coordinate = (thumbnail_column, image["row"])
                    if coordinate in original.cells:
                        raise ValueError(f"Refusing to overwrite existing image cell at row {image['row']}")
                    record = updated.cell_images.get(coordinate)
                    if record is None:
                        raise ValueError(f"Missing native in-cell image at row {image['row']}")
                    expected_cells[coordinate] = ("cell_image", record["sha256"])
        _assert_same(expected_cells, updated.cells, f"Cell values/formulas in {name!r}")
        expected_links = Counter({
            (_shift_address(ref, thumbnail_column, offset), target, location): count
            for (ref, target, location), count in original.hyperlinks.items()
        })
        _assert_same(expected_links, updated.hyperlinks, f"Hyperlinks in {name!r}")
        expected_comments = Counter({
            (_shift_address(ref, thumbnail_column, offset), text): count
            for (ref, text), count in original.comments.items()
        })
        _assert_same(expected_comments, updated.comments, f"Comments in {name!r}")

    original_owned = [p for p in source.sheets[sheet_name].pictures
                      if p["name"].startswith(("slcc_unpk_", "slcc_local_"))]
    owned_references = {p["relationship"] for p in original_owned}
    owned_parts = {p["media_part"] for p in original_owned}
    required_media = {
        digest for part, digest in source.media_parts.items()
        if part not in owned_parts or
        source.media_references.get(part, set()) - owned_references
    }
    if not required_media.issubset(result.media_hashes):
        raise ValueError("One or more pre-existing workbook images changed or disappeared")
    for name, original in source.sheets.items():
        def preserved_pictures(pictures, shifted):
            return Counter(
                (picture["name"],
                 picture["column"] + shifted
                 if picture["column"] is not None and picture["column"] >= thumbnail_column - 1
                 else picture["column"],
                 picture["row"], picture["external"], picture["sha256"], picture["description"])
                for picture in pictures
                if not (name == sheet_name and picture["name"].startswith(("slcc_unpk_", "slcc_local_")))
            )
        _assert_same(
            preserved_pictures(original.pictures, shift if name == sheet_name else 0),
            preserved_pictures(result.sheets[name].pictures, 0),
            f"Pre-existing picture placement in {name!r}",
        )
    expected_names = [image["stem"] for image in images]
    if len(expected_names) != len(set(expected_names)):
        raise ValueError("Duplicate thumbnail stems in the requested images")
    if len({image["row"] for image in images}) != len(images):
        raise ValueError("More than one requested thumbnail for a campaign row")
    target = result.sheets[sheet_name]
    owned = [p for p in target.pictures if p["name"].startswith(("slcc_unpk_", "slcc_local_"))]
    if Counter(p["name"] for p in owned) != Counter([] if require_incell else expected_names):
        raise ValueError("Embedded thumbnail shape names/count do not match the campaigns")
    by_name = {picture["name"]: picture for picture in owned}
    for image in images:
        if require_incell:
            from incell_images import LAYOUT
            record = target.cell_images.get((thumbnail_column, image["row"]))
            if record is None:
                raise ValueError(f"Missing native in-cell image: {image['stem']}")
            provenance = record["metadata"]
            if provenance.get("layout") != LAYOUT or provenance.get("stem") != image["stem"]:
                raise ValueError(f"Invalid native cell-image identity: {image['stem']}")
            if require_private_provenance:
                if record.get("metadata_source") != "custom_xml":
                    raise ValueError(f"Cell-image provenance must be stored outside alternative text: {image['stem']}")
                if record.get("alt_text") != image["name"]:
                    raise ValueError(f"Cell-image alternative text must match the campaign name: {image['stem']}")
            if provenance.get("rendered_sha256") != record["sha256"]:
                raise ValueError(f"In-cell image bytes differ from rendered image: {image['stem']}")
            if image.get("rendered_sha256", record["sha256"]) != record["sha256"]:
                raise ValueError(f"In-cell image does not match prepared crop: {image['stem']}")
            picture = {"row": image["row"] - 1, "column": thumbnail_column - 1,
                       "external": False, "sha256": provenance.get("sha256"),
                       "description": json.dumps(provenance, ensure_ascii=False), "crop": (0, 0, 0, 0)}
        else:
            picture = by_name[image["stem"]]
        if picture["external"] or not picture["sha256"]:
            raise ValueError(f"Thumbnail is externally linked or missing: {image['stem']}")
        if (picture["column"], picture["row"]) != (thumbnail_column - 1, image["row"] - 1):
            raise ValueError(f"Thumbnail anchored to the wrong campaign: {image['stem']}")
        digest = hashlib.sha256(Path(image["path"]).read_bytes()).hexdigest()
        embedded_digest = digest
        try:
            preview_metadata = json.loads(picture["description"])
        except (ValueError, TypeError):
            preview_metadata = {}
        if not isinstance(preview_metadata, dict):
            preview_metadata = {}
        preview_limit = preview_metadata.get("preview_max_pixels")
        if not require_incell and (require_bp_previews or preview_limit is not None):
            from xlsx_drawing_writer import bp_display_bytes
            expected_preview = hashlib.sha256(bp_display_bytes(image["path"])).hexdigest()
            if preview_limit is not None:
                if preview_limit != 1024 or preview_metadata.get("embedded_sha256") != expected_preview:
                    raise ValueError(f"Invalid BP display-image metadata: {image['stem']}")
                embedded_digest = expected_preview
            elif require_bp_previews and expected_preview != digest:
                raise ValueError(f"Missing BP display-image metadata: {image['stem']}")
        if picture["sha256"] != embedded_digest:
            raise ValueError(f"Embedded thumbnail bytes differ from the original: {image['stem']}")
        description = picture["description"]
        provenance = None
        try:
            provenance = json.loads(description)
        except (ValueError, TypeError):
            pieces = description.rsplit(" | ", 2)
            description_url = pieces[-1] if len(pieces) == 3 else ""
        else:
            description_url = provenance.get("url", "") if isinstance(provenance, dict) else ""
        if description_url != image["url"]:
            raise ValueError(f"Embedded thumbnail URL provenance differs: {image['stem']}")
        metadata_hash = provenance.get("sha256") if isinstance(provenance, dict) else None
        if (metadata_hash is not None or require_provenance_hash) and metadata_hash != digest:
            raise ValueError(f"Embedded thumbnail SHA provenance differs: {image['stem']}")
        if require_cell_fill and (not isinstance(provenance, dict) or provenance.get("layout") != ("in_cell_fill_v1" if require_incell else "cell_fill_v1")):
            raise ValueError(f"Thumbnail must fill the original cell: {image['stem']}")
        if require_cell_fill:
            left, right, top, bottom = picture["crop"]
            if min(left, right, top, bottom) < -2 or abs(left - right) > 2 or abs(top - bottom) > 2:
                raise ValueError(f"Thumbnail must use a centered crop: {image['stem']}")
        # Campaign identity is checked again independently of the shape name.
        # The reader trims surrounding whitespace for names and literal URLs;
        # cell preservation above still compares their complete original text.
        from bp_workbook import _normalized, _resolve_url

        headers = {_normalized(str(value)): col
                   for (col, row), (kind, value) in source_cells.items()
                   if row == header_row and kind == "text"}
        if local:
            headers["name"] = headers.get("campaignname", headers.get("캠페인명"))
            headers["posturl"] = headers.get("url")
        if "name" not in headers or "posturl" not in headers:
            raise ValueError("Missing Name/post_url campaign headers")
        source_name = source_cells.get((headers["name"], image["row"]), ("", None))
        if source_name[0] != "text" or source_name[1].strip() != image["name"].strip():
            raise ValueError(f"Campaign name mapping differs at row {image['row']}")
        url_column = headers["posturl"]
        source_url = source_cells.get((url_column, image["row"]), ("", ""))
        value = ("=" if source_url[0] == "formula" else "") + str(source_url[1])
        address = f"{_column_name(url_column)}{image['row']}"
        hyperlinks = source.sheets[sheet_name].hyperlinks
        hyperlink = next((target for (ref, target, _) in hyperlinks if ref == address), "")
        if local:
            from campaign_profiles import local_url
            resolved_url = local_url(value.strip(), hyperlink.strip())
        else:
            resolved_url, _ = _resolve_url(value.strip(), hyperlink.strip())
        if resolved_url != image["url"].strip():
            raise ValueError(f"Campaign URL mapping differs at row {image['row']}")

    text_values = [
        value for sheet in source.sheets.values()
        for kind, value in sheet.cells.values() if kind in {"text", "formula"}
    ] + [
        text for sheet in source.sheets.values() for (_, text) in sheet.comments
    ]
    korean_values = sum(any("\uac00" <= char <= "\ud7a3" for char in value) for value in text_values)
    return {
        "worksheets": len(source.sheets),
        "preserved_cells": sum(len(sheet.cells) for sheet in source.sheets.values()),
        "preserved_formulas": sum(
            kind.startswith("formula") for sheet in source.sheets.values()
            for kind, _ in sheet.cells.values()
        ),
        "preserved_hyperlinks": sum(sum(sheet.hyperlinks.values()) for sheet in source.sheets.values()),
        "preserved_comments": sum(sum(sheet.comments.values()) for sheet in source.sheets.values()),
        "preserved_korean_text_values": korean_values,
        "preserved_original_media": len(required_media),
        "embedded_thumbnails": len(images),
        "in_cell_images": len(images) if require_incell else 0,
        "private_image_metadata_checked": bool(require_private_provenance),
        "column_inserted": bool(shift),
        "column_appended": bool(append_thumbnail_column and not existing),
        "updated_sorts": changed_sorts,
    }
