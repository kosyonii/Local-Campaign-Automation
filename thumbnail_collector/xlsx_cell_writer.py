"""Add native cell images to an existing XLSX without starting Microsoft Excel.

XlsxWriter supplies a complete, canonical rich-value package. Only image cells,
package relationships and rich-value metadata are changed in the source ZIP;
all unrelated parts (including original styles and formula caches) are copied.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote
import uuid
from xml.dom import minidom
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from bp_workbook import _sheet_path
from cell_image_metadata import build_private_metadata
from incell_images import (LAYOUT, MAIN, REL, RICH, RICH_RELS, RELS, STRUCTURES,
                           VALUES, _read_cell_images, render_cell_image)

PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
RICH_REL_NS = "http://schemas.microsoft.com/office/spreadsheetml/2022/richvaluerel"
METADATA = "xl/metadata.xml"
VALUE_TYPES = "xl/richData/rdRichValueTypes.xml"
WORKBOOK_RELS = "xl/_rels/workbook.xml.rels"
CONTENT_TYPES = "[Content_Types].xml"
REQUIRED = {
    METADATA: (REL + "/sheetMetadata", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheetMetadata+xml"),
    VALUES: ("http://schemas.microsoft.com/office/2017/06/relationships/rdRichValue", "application/vnd.ms-excel.rdrichvalue+xml"),
    STRUCTURES: ("http://schemas.microsoft.com/office/2017/06/relationships/rdRichValueStructure", "application/vnd.ms-excel.rdrichvaluestructure+xml"),
    VALUE_TYPES: ("http://schemas.microsoft.com/office/2017/06/relationships/rdRichValueTypes", "application/vnd.ms-excel.rdrichvaluetypes+xml"),
    RICH_RELS: ("http://schemas.microsoft.com/office/2022/10/relationships/richValueRel", "application/vnd.ms-excel.richvaluerel+xml"),
}


def _children(node, namespace=None, name=None):
    return [child for child in node.childNodes if child.nodeType == child.ELEMENT_NODE
            and (namespace is None or child.namespaceURI == namespace)
            and (name is None or child.localName == name)]


def _one(node, namespace, name):
    found = _children(node, namespace, name)
    if len(found) > 1:
        raise ValueError(f"중복된 Excel XML 항목입니다: {name}")
    return found[0] if found else None


def _text(node):
    return "".join(child.nodeValue for child in node.childNodes
                   if child.nodeType in (child.TEXT_NODE, child.CDATA_SECTION_NODE))


def _set_text(node, text):
    for child in list(node.childNodes):
        node.removeChild(child)
    node.appendChild(node.ownerDocument.createTextNode(str(text)))


def _element(document, namespace, name):
    node = document.createElementNS(namespace, name)
    node.setAttribute("xmlns", namespace)
    return node


def _resolve(part, target):
    target = unquote(target)
    resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(
        posixpath.join(posixpath.dirname(part), target))
    if resolved == ".." or resolved.startswith("../") or "\\" in resolved:
        raise ValueError("잘못된 Excel 내부 파일 경로입니다.")
    return resolved


def _rels_path(part):
    directory, name = posixpath.split(part)
    return posixpath.join(directory, "_rels", name + ".rels")


def _source_part(relationship_part):
    directory, name = posixpath.split(relationship_part)
    if posixpath.basename(directory) != "_rels" or not name.endswith(".rels"):
        raise ValueError("잘못된 Excel 관계 파일입니다.")
    return posixpath.join(posixpath.dirname(directory), name[:-5])


def _blank_cell(cell):
    if cell is None:
        return True
    if cell.hasAttribute("vm") or _one(cell, MAIN, "f") is not None:
        return False
    value = _one(cell, MAIN, "v")
    inline = _one(cell, MAIN, "is")
    return (value is None or not _text(value)) and (inline is None or not inline.getElementsByTagNameNS(MAIN, "t")
            or all(not _text(n) for n in inline.getElementsByTagNameNS(MAIN, "t")))


def _column_number(address):
    match = re.fullmatch(r"([A-Z]+)[1-9][0-9]*", address)
    if not match:
        raise ValueError(f"잘못된 셀 주소입니다: {address}")
    result = 0
    for character in match[1]:
        result = result * 26 + ord(character) - 64
    return result


def _ensure_cell(document, row_number, column):
    from openpyxl.utils import get_column_letter
    data = _one(document.documentElement, MAIN, "sheetData")
    if data is None:
        raise ValueError("Excel 시트의 데이터 영역을 찾을 수 없습니다.")
    rows = _children(data, MAIN, "row")
    row = next((r for r in rows if int(r.getAttribute("r")) == row_number), None)
    if row is None:
        row = _element(document, MAIN, "row")
        row.setAttribute("r", str(row_number))
        following = next((r for r in rows if int(r.getAttribute("r")) > row_number), None)
        data.insertBefore(row, following)
    address = f"{get_column_letter(column)}{row_number}"
    cells = _children(row, MAIN, "c")
    cell = next((c for c in cells if c.getAttribute("r") == address), None)
    if cell is None:
        cell = _element(document, MAIN, "c")
        cell.setAttribute("r", address)
        following = next((c for c in cells if _column_number(c.getAttribute("r")) > column), None)
        row.insertBefore(cell, following)
    return cell


def _write_cell_value(cell, value, *, metadata_index=None):
    for child in list(_children(cell)):
        if child.namespaceURI == MAIN and child.localName in {"v", "is"}:
            cell.removeChild(child)
    if metadata_index is not None:
        cell.setAttribute("t", "e")
        cell.setAttribute("vm", str(metadata_index))
    else:
        cell.removeAttribute("t") if cell.hasAttribute("t") else None
    node = _element(cell.ownerDocument, MAIN, "v")
    node.appendChild(cell.ownerDocument.createTextNode(str(value)))
    cell.insertBefore(node, _one(cell, MAIN, "extLst"))


def _seed_package():
    """Use the maintained generator for all required extension declarations."""
    import xlsxwriter
    from PIL import Image
    picture, result = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (1, 1), "white").save(picture, format="PNG")
    with xlsxwriter.Workbook(result, {"in_memory": True}) as book:
        book.add_worksheet("images").embed_image("A1", "seed.png", {
            "image_data": picture, "description": "{}"})
    with ZipFile(result) as archive:
        # XlsxWriter 3.3.6 emits a leading slash on this one relationship part.
        return {info.filename.lstrip("/"): archive.read(info.filename) for info in archive.infolist()}


def _empty_seed(seed, part, namespace, child_name):
    document = minidom.parseString(seed[part])
    for child in list(_children(document.documentElement, namespace, child_name)):
        document.documentElement.removeChild(child)
    if document.documentElement.hasAttribute("count"):
        document.documentElement.setAttribute("count", "0")
    return document


def _metadata_node(document, seed_document, name, *, attribute=None):
    candidates = _children(document.documentElement, MAIN, name)
    if attribute:
        candidates = [node for node in candidates if node.getAttribute(attribute[0]) == attribute[1]]
    if len(candidates) > 1:
        raise ValueError(f"중복된 Excel 메타데이터입니다: {name}")
    if candidates:
        return candidates[0]
    source = next(n for n in _children(seed_document.documentElement, MAIN, name)
                  if not attribute or n.getAttribute(attribute[0]) == attribute[1])
    node = document.importNode(source, True)
    node.setAttribute("xmlns", MAIN)
    for child in list(node.childNodes):
        node.removeChild(child)
    if node.hasAttribute("count"):
        node.setAttribute("count", "0")
    order = {"metadataTypes": 0, "metadataStrings": 1, "mdxMetadata": 2,
             "futureMetadata": 3, "cellMetadata": 4, "valueMetadata": 5, "extLst": 6}
    following = next((n for n in _children(document.documentElement)
                      if order.get(n.localName, 6) > order[name]), None)
    document.documentElement.insertBefore(node, following)
    return node


def _remove_owned_floating(parts, sheet_part):
    """Migrate only pipeline-owned floating pictures, keeping foreign drawings."""
    relation_part = _rels_path(sheet_part)
    if relation_part not in parts:
        return {}
    sheet = ET.fromstring(parts[sheet_part])
    relations = {r.get("Id"): r for r in ET.fromstring(parts[relation_part])}
    changes = {}
    drawing_ns = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
    for drawing in sheet.findall(f"{{{MAIN}}}drawing"):
        relation = relations.get(drawing.get(f"{{{REL}}}id"))
        if relation is None or relation.get("TargetMode") == "External":
            continue
        part = _resolve(sheet_part, relation.get("Target"))
        document = minidom.parseString(parts[part])
        owned = []
        for anchor in _children(document.documentElement):
            properties = anchor.getElementsByTagNameNS(drawing_ns, "cNvPr")
            if any(node.getAttribute("name").startswith("slcc_local_") for node in properties):
                if any(not node.getAttribute("name").startswith("slcc_local_") for node in properties):
                    raise ValueError("기존 그림과 묶인 그룹 이미지는 자동 변환할 수 없습니다.")
                owned.append(anchor)
        if not owned:
            continue
        # A drawing shared with another worksheet must never be modified in place.
        for name, body in parts.items():
            if name.endswith(".rels") and name != relation_part:
                for other in ET.fromstring(body):
                    if (other.get("TargetMode") != "External" and other.get("Target")
                            and _resolve(_source_part(name), other.get("Target")) == part):
                        raise ValueError("여러 시트가 공유하는 기존 그림은 자동 변환할 수 없습니다.")
        for anchor in owned:
            document.documentElement.removeChild(anchor)
        changes[part] = document.toxml(encoding="utf-8")
    return changes


def _link_extensions(parts, documents, seed):
    relations = minidom.parseString(parts[WORKBOOK_RELS])
    content = minidom.parseString(parts[CONTENT_TYPES])
    seed_relations = minidom.parseString(seed[WORKBOOK_RELS])
    seed_content = minidom.parseString(seed[CONTENT_TYPES])
    for part, (kind, content_type) in REQUIRED.items():
        existing = [r for r in _children(relations.documentElement, PACKAGE, "Relationship")
                    if r.getAttribute("Type") == kind]
        if len(existing) > 1 or (existing and (existing[0].getAttribute("TargetMode") == "External"
                or _resolve("xl/workbook.xml", existing[0].getAttribute("Target")) != part)):
            raise ValueError(f"지원하지 않는 이미지 메타데이터 연결입니다: {part}")
        if not existing:
            source = next(r for r in _children(seed_relations.documentElement, PACKAGE, "Relationship")
                          if r.getAttribute("Type") == kind)
            node = relations.importNode(source, True)
            node.setAttribute("xmlns", PACKAGE)
            node.setAttribute("Id", "rIdCell" + uuid.uuid4().hex)
            relations.documentElement.appendChild(node)
        overrides = [n for n in _children(content.documentElement, CONTENT, "Override")
                     if n.getAttribute("PartName").lstrip("/") == part]
        if len(overrides) > 1 or (overrides and overrides[0].getAttribute("ContentType") != content_type):
            raise ValueError(f"지원하지 않는 이미지 파일 형식 선언입니다: {part}")
        if not overrides:
            source = next(n for n in _children(seed_content.documentElement, CONTENT, "Override")
                          if n.getAttribute("PartName").lstrip("/") == part)
            node = content.importNode(source, True)
            node.setAttribute("xmlns", CONTENT)
            content.documentElement.appendChild(node)
    documents[WORKBOOK_RELS] = relations
    documents[CONTENT_TYPES] = content


def edit_local_without_excel(path, sheet_name, images, *, header_row=6,
                             thumbnail_column=None, sort_updates=None, sort_column=10):
    """Edit only a private stage; no COM, desktop Excel or formula recalculation."""
    from embed_thumbnails import inspect_columns
    from excel_thumbnail_validation import _cell_dimensions
    path = Path(path)
    headers = inspect_columns(path, sheet_name, header_row)
    column = thumbnail_column or headers.get("localimage")
    if not column or not 1 <= column <= 16384 or headers.get("localimage") != column:
        raise ValueError("Campaign Image 또는 이미지 열이 있는 로컬 양식을 사용하세요.")
    if sort_updates and headers.get("displaysort") != sort_column:
        raise ValueError("display_sort 열의 위치가 맞지 않습니다.")
    rows = [item["row"] for item in images]
    if len(rows) != len(set(rows)) or len({i["stem"] for i in images}) != len(images):
        raise ValueError("캠페인 행 또는 이미지 이름이 중복됩니다.")
    if any(isinstance(row, bool) or not isinstance(row, int) or not header_row < row <= 1048576 for row in rows):
        raise ValueError("이미지를 넣을 캠페인 행이 올바르지 않습니다.")
    validate_cell_package(path, sheet_name)
    with ZipFile(path) as archive:
        infos = archive.infolist()
        parts = {info.filename: archive.read(info.filename) for info in infos}
        sheet_part = _sheet_path(archive, sheet_name)
    worksheet = minidom.parseString(parts[sheet_part])
    cells = {}
    for image in images:
        cell = _ensure_cell(worksheet, image["row"], column)
        if not _blank_cell(cell):
            raise ValueError(f"{image['row']}행의 기존 이미지 셀을 덮어쓸 수 없습니다.")
        cells[image["row"]] = cell
    for row, number in (sort_updates or {}).items():
        if (isinstance(row, bool) or not isinstance(row, int) or not header_row < row <= 1048576
                or isinstance(number, bool) or not isinstance(number, int) or number < 1):
            raise ValueError("display_sort는 양의 정수여야 합니다.")
        cell = _ensure_cell(worksheet, row, sort_column)
        if not _blank_cell(cell):
            raise ValueError(f"{row}행의 기존 정렬번호를 덮어쓸 수 없습니다.")
        _write_cell_value(cell, number)
    replacements = _remove_owned_floating(parts, sheet_part)
    documents, additions, private_records = {}, {}, []
    if images:
        width, hidden, sizes = _cell_dimensions(path, sheet_name, set(rows), column)
        # ISO/IEC 29500 column-width to pixels conversion, using Excel's standard
        # 7-pixel maximum digit width. The original XML dimensions stay unchanged.
        pixels = math.floor(((256 * float(width) + math.floor(128 / 7)) / 256) * 7) if width is not None else 64
        if hidden or pixels <= 0 or any(float(sizes[row][0]) <= 0 or sizes[row][1] for row in rows):
            raise ValueError("이미지 셀이 숨겨져 있거나 크기가 0입니다.")
        seed = _seed_package()
        seed_metadata = minidom.parseString(seed[METADATA])
        metadata = minidom.parseString(parts[METADATA]) if METADATA in parts else minidom.parseString(seed[METADATA])
        if METADATA not in parts:
            for child in list(metadata.documentElement.childNodes):
                metadata.documentElement.removeChild(child)
        types = _metadata_node(metadata, seed_metadata, "metadataTypes")
        type_nodes = _children(types, MAIN, "metadataType")
        rich_type = next((n for n in type_nodes if n.getAttribute("name") == "XLRICHVALUE"), None)
        if rich_type is None:
            rich_type = metadata.importNode(seed_metadata.getElementsByTagNameNS(MAIN, "metadataType")[0], True)
            rich_type.setAttribute("xmlns", MAIN)
            types.appendChild(rich_type)
        type_index = _children(types, MAIN, "metadataType").index(rich_type) + 1
        types.setAttribute("count", str(len(_children(types, MAIN, "metadataType"))))
        future = _metadata_node(metadata, seed_metadata, "futureMetadata", attribute=("name", "XLRICHVALUE"))
        value_metadata = _metadata_node(metadata, seed_metadata, "valueMetadata")
        documents[METADATA] = metadata
        for part, namespace, child in [(VALUES, RICH, "rv"), (STRUCTURES, RICH, "s"),
                                        (RICH_RELS, RICH_REL_NS, "rel"), (RELS, PACKAGE, "Relationship")]:
            documents[part] = minidom.parseString(parts[part]) if part in parts else _empty_seed(seed, part, namespace, child)
        if VALUE_TYPES not in parts:
            additions[VALUE_TYPES] = seed[VALUE_TYPES]
        structures = documents[STRUCTURES]
        structure_index = len(_children(structures.documentElement, RICH, "s"))
        seed_structure = minidom.parseString(seed[STRUCTURES]).documentElement
        structure = structures.importNode(_children(seed_structure, RICH, "s")[0], True)
        structure.setAttribute("xmlns", RICH)
        structures.documentElement.appendChild(structure)
        structures.documentElement.setAttribute("count", str(structure_index + 1))
        _link_extensions(parts, documents, seed)
        for image in images:
            rendered = Path(image["rendered_path"])
            rendered.parent.mkdir(parents=True, exist_ok=True)
            digest = render_cell_image(image["path"], rendered, pixels * 0.75, float(sizes[image["row"]][0]))
            image["rendered_sha256"] = digest
            media = "xl/media/cell_" + uuid.uuid4().hex + ".png"
            additions[media] = rendered.read_bytes()
            content = documents[CONTENT_TYPES]
            override = _element(content, CONTENT, "Override")
            override.setAttribute("PartName", "/" + media)
            override.setAttribute("ContentType", "image/png")
            content.documentElement.appendChild(override)
            relation_id = "rIdCell" + uuid.uuid4().hex
            relations = documents[RELS]
            relation = _element(relations, PACKAGE, "Relationship")
            for key, value in {"Id": relation_id, "Type": REL + "/image", "Target": posixpath.relpath(media, "xl/richData")}.items():
                relation.setAttribute(key, value)
            relations.documentElement.appendChild(relation)
            rich_relations = documents[RICH_RELS]
            relation_index = len(_children(rich_relations.documentElement, RICH_REL_NS, "rel"))
            rich_relation = _element(rich_relations, RICH_REL_NS, "rel")
            rich_relation.setAttributeNS(REL, "r:id", relation_id)
            # Imported documents may declare a different prefix for this namespace.
            rich_relation.setAttribute("xmlns:r", REL)
            rich_relations.documentElement.appendChild(rich_relation)
            provenance = {"pipeline": 2, "layout": LAYOUT, "stem": image["stem"],
                          "url": image["url"], "name": image["name"], "filename": Path(image["path"]).name,
                          "sha256": hashlib.sha256(Path(image["path"]).read_bytes()).hexdigest(), "rendered_sha256": digest}
            values = documents[VALUES]
            value_index = len(_children(values.documentElement, RICH, "rv"))
            value = _element(values, RICH, "rv")
            value.setAttribute("s", str(structure_index))
            for text in [relation_index, 5, str(image["name"])]:
                node = _element(values, RICH, "v")
                _set_text(node, text)
                value.appendChild(node)
            values.documentElement.appendChild(value)
            values.documentElement.setAttribute("count", str(value_index + 1))
            private_records.append({"sheet": sheet_part, "cell": cells[image["row"]].getAttribute("r"),
                                    "value_index": value_index, "media": media,
                                    "relation_id": relation_id, "metadata": provenance})
            future_index = len(_children(future, MAIN, "bk"))
            template = seed_metadata.getElementsByTagNameNS(MAIN, "futureMetadata")[0]
            block = metadata.importNode(_children(template, MAIN, "bk")[0], True)
            block.setAttribute("xmlns", MAIN)
            rvb = block.getElementsByTagNameNS(RICH, "rvb")[0]
            rvb.setAttribute("xmlns:xlrd", RICH)
            rvb.setAttribute("i", str(value_index))
            future.appendChild(block)
            future.setAttribute("count", str(future_index + 1))
            template = seed_metadata.getElementsByTagNameNS(MAIN, "valueMetadata")[0]
            block = metadata.importNode(_children(template, MAIN, "bk")[0], True)
            block.setAttribute("xmlns", MAIN)
            record = _children(block, MAIN, "rc")[0]
            record.setAttribute("t", str(type_index))
            record.setAttribute("v", str(future_index))
            value_metadata.appendChild(block)
            metadata_index = len(_children(value_metadata, MAIN, "bk"))
            value_metadata.setAttribute("count", str(metadata_index))
            _write_cell_value(cells[image["row"]], "#VALUE!", metadata_index=metadata_index)
    if images or sort_updates:
        documents[sheet_part] = worksheet
    if not documents and not replacements:
        return column
    replacements.update({part: document.toxml(encoding="utf-8") for part, document in documents.items()})
    replacements.update(build_private_metadata({**parts, **replacements, **additions}, private_records))
    temporary = path.parent / (".cell_writer_" + uuid.uuid4().hex + ".xlsx")
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            for info in infos:
                archive.writestr(info, replacements.pop(info.filename, parts[info.filename]))
            for part, body in {**replacements, **additions}.items():
                archive.writestr(part, body, compress_type=ZIP_DEFLATED)
        validate_cell_package(temporary, sheet_name)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return column


def validate_cell_package(path, sheet_name):
    """Validate OPC links and rich-value indices; return selected-sheet count.

This is structural validation, not a claim that a web viewer has been tested.
"""
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or any(name.startswith("/") for name in names):
            raise ValueError("Excel ZIP 내부 파일 이름이 중복되었거나 올바르지 않습니다.")
        known = set(names)
        for name in names:
            if not name.endswith(".rels"):
                continue
            ids = set()
            for relation in ET.fromstring(archive.read(name)):
                if relation.get("Id") in ids:
                    raise ValueError(f"Excel 내부 관계 ID가 중복됩니다: {name}")
                ids.add(relation.get("Id"))
                if relation.get("TargetMode") != "External":
                    target = _resolve(_source_part(name), relation.get("Target", ""))
                    if target not in known:
                        raise ValueError(f"Excel 내부 연결 파일이 없습니다: {target}")
        rich_present = any(part in known for part in (VALUES, STRUCTURES, VALUE_TYPES, RICH_RELS, RELS))
        if not rich_present:
            if METADATA in known:
                metadata = ET.fromstring(archive.read(METADATA))
                if metadata.find(f"{{{MAIN}}}futureMetadata[@name='XLRICHVALUE']") is not None:
                    raise ValueError("셀 이미지 메타데이터의 richData 파일이 없습니다.")
            return 0
        if not set(REQUIRED).union({RELS}).issubset(known):
            raise ValueError("셀 이미지에 필요한 Excel richData 파일이 누락되었습니다.")
        workbook_relations = ET.fromstring(archive.read(WORKBOOK_RELS))
        content = ET.fromstring(archive.read(CONTENT_TYPES))
        overrides = {n.get("PartName", "").lstrip("/"): n.get("ContentType") for n in content if n.tag == f"{{{CONTENT}}}Override"}
        for part, (kind, content_type) in REQUIRED.items():
            relations = [r for r in workbook_relations if r.get("Type") == kind]
            if len(relations) != 1 or _resolve("xl/workbook.xml", relations[0].get("Target", "")) != part:
                raise ValueError(f"셀 이미지의 통합 문서 연결이 올바르지 않습니다: {part}")
            if overrides.get(part) != content_type:
                raise ValueError(f"셀 이미지의 파일 형식 선언이 올바르지 않습니다: {part}")
        metadata = ET.fromstring(archive.read(METADATA))
        types = metadata.find(f"{{{MAIN}}}metadataTypes")
        future = metadata.find(f"{{{MAIN}}}futureMetadata[@name='XLRICHVALUE']")
        value_metadata = metadata.find(f"{{{MAIN}}}valueMetadata")
        values = ET.fromstring(archive.read(VALUES))
        structures = ET.fromstring(archive.read(STRUCTURES))
        if types is None or future is None or value_metadata is None:
            raise ValueError("셀 이미지 메타데이터의 연결 영역이 없습니다.")
        for node in [types, future, value_metadata, values, structures]:
            if int(node.get("count", "-1")) != len(node):
                raise ValueError("셀 이미지 메타데이터 개수가 일치하지 않습니다.")
        rich_relations = list(ET.fromstring(archive.read(RICH_RELS)))
        relationships = {r.get("Id"): r for r in ET.fromstring(archive.read(RELS))}
        def index(items, raw):
            number = int(raw)
            if number < 0 or number >= len(items):
                raise ValueError("셀 이미지 메타데이터 인덱스가 올바르지 않습니다.")
            return items[number]
        for value in values:
            structure = index(structures, value.get("s"))
            if structure.get("t") != "_localImage":
                continue
            keys = [key.get("n") for key in structure]
            if len(keys) != len(value) or "_rvRel:LocalImageIdentifier" not in keys:
                raise ValueError("셀 이미지 값의 구조가 올바르지 않습니다.")
            relation = index(rich_relations, value[keys.index("_rvRel:LocalImageIdentifier")].text)
            linked = relationships.get(relation.get(f"{{{REL}}}id"))
            if linked is None or linked.get("Type") != REL + "/image" or linked.get("TargetMode") == "External":
                raise ValueError("셀 이미지의 내장 파일 연결이 올바르지 않습니다.")
            if not _resolve(RICH_RELS, linked.get("Target", "")).startswith("xl/media/"):
                raise ValueError("셀 이미지의 미디어 경로가 올바르지 않습니다.")
        for block in value_metadata:
            for record in block:
                kind = index(types, int(record.get("t")) - 1)
                if kind.get("name") == "XLRICHVALUE":
                    item = index(future, record.get("v"))
                    rvb = item.find(f".//{{{RICH}}}rvb")
                    if rvb is None:
                        raise ValueError("셀 이미지 rich value 참조가 없습니다.")
                    index(values, rvb.get("i"))
        for relation in workbook_relations:
            if relation.get("Type") != REL + "/worksheet":
                continue
            part = _resolve("xl/workbook.xml", relation.get("Target"))
            with archive.open(part) as stream:
                for _, node in ET.iterparse(stream, events=("end",)):
                    if node.tag == f"{{{MAIN}}}c" and node.get("vm"):
                        index(value_metadata, int(node.get("vm")) - 1)
                    node.clear()
        return len(_read_cell_images(archive, sheet_name))
