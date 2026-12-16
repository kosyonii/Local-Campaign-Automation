"""Edit BP thumbnail drawings directly inside a private XLSX stage.

The workbook is never round-tripped through Excel or openpyxl. Untouched ZIP
parts retain their original contents, including extension namespaces, macros,
formula caches and drawings belonging to other worksheets.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import posixpath
import re
import tempfile
import uuid
from xml.dom import Node, minidom
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageOps

from bp_workbook import _normalized, _sheet_path


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
DRAWING = "http://schemas.openxmlformats.org/drawingml/2006/main"
XMLNS = "http://www.w3.org/2000/xmlns/"
DRAWING_TYPE = "application/vnd.openxmlformats-officedocument.drawing+xml"
OWNED = ("slcc_unpk_", "slcc_local_")
ADDRESS = re.compile(r"\$?([A-Z]+)\$?([1-9][0-9]*)\Z")
BP_PREVIEW_MAX_PIXELS = 1024


def bp_display_bytes(path):
    """Return a deterministic 1024px preview, leaving the downloaded file intact.

    Small images retain their exact original bytes. Larger images are oriented,
    scaled proportionally and stored as PNG without incidental image metadata.
    """
    original = Path(path).read_bytes()
    with Image.open(BytesIO(original)) as picture:
        picture.load()
        if max(picture.size) <= BP_PREVIEW_MAX_PIXELS:
            return original
        displayed = ImageOps.exif_transpose(picture)
        transparent = "A" in displayed.mode or "transparency" in displayed.info
        displayed = displayed.convert("RGBA" if transparent else "RGB")
        displayed.thumbnail((BP_PREVIEW_MAX_PIXELS, BP_PREVIEW_MAX_PIXELS), Image.Resampling.LANCZOS)
        displayed.info.clear()
        target = BytesIO()
        displayed.save(target, format="PNG")
        return target.getvalue()


def _children(node, namespace=None, local=None):
    return [child for child in node.childNodes
            if child.nodeType == Node.ELEMENT_NODE
            and (namespace is None or child.namespaceURI == namespace)
            and (local is None or child.localName == local)]


def _text(node):
    return "".join(child.data if child.nodeType in {Node.TEXT_NODE, Node.CDATA_SECTION_NODE}
                   else _text(child) for child in node.childNodes)


def _coordinate(address):
    match = ADDRESS.fullmatch(address)
    if match is None:
        raise ValueError(f"Invalid worksheet cell address: {address}")
    column = 0
    for letter in match[1]:
        column = column * 26 + ord(letter) - 64
    return column, int(match[2])


def _letters(column):
    result = ""
    while column:
        column, remainder = divmod(column - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _main(document, local):
    prefix = document.documentElement.prefix
    return document.createElementNS(MAIN, f"{prefix}:{local}" if prefix else local)


def _same_ns(document, local):
    root = document.documentElement
    return document.createElementNS(root.namespaceURI,
                                    f"{root.prefix}:{local}" if root.prefix else local)


def _prefix(document, preferred, namespace):
    root = document.documentElement
    prefix = preferred
    suffix = 0
    while root.hasAttribute("xmlns:" + prefix) and root.getAttribute("xmlns:" + prefix) != namespace:
        suffix += 1
        prefix = preferred + str(suffix)
    root.setAttributeNS(XMLNS, "xmlns:" + prefix, namespace)
    return prefix


def _relationship_part(part):
    folder, filename = posixpath.split(part)
    return posixpath.join(folder, "_rels", filename + ".rels")


def _unique_part(names, folder, extension):
    stem = "slcc_" + uuid.uuid4().hex
    number = 0
    while True:
        suffix = "" if number == 0 else "_" + str(number)
        candidate = posixpath.join(folder, stem + suffix + "." + extension)
        if candidate not in names and _relationship_part(candidate) not in names:
            names.add(candidate)
            names.add(_relationship_part(candidate))
            return candidate
        number += 1


def _resolve(part, target):
    return target.lstrip("/") if target.startswith("/") else posixpath.normpath(
        posixpath.join(posixpath.dirname(part), target))


def _rels_document(archive, part):
    name = _relationship_part(part)
    if name in archive.namelist():
        return minidom.parseString(archive.read(name))
    return minidom.parseString(f'<Relationships xmlns="{PACKAGE}"/>')


def _new_relationship(document, relation_type, target):
    used = {element.getAttribute("Id") for element in _children(document.documentElement)}
    number = 1
    while f"rId{number}" in used:
        number += 1
    element = _same_ns(document, "Relationship")
    for key, value in {"Id": f"rId{number}", "Type": REL + "/" + relation_type,
                       "Target": target}.items():
        element.setAttribute(key, value)
    document.documentElement.appendChild(element)
    return element


def _strings(archive):
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    document = minidom.parseString(archive.read("xl/sharedStrings.xml"))
    values = []
    for item in _children(document.documentElement, MAIN, "si"):
        values.append(_string_value(item))
    return values


def _string_value(node):
    # Phonetic annotations are not the cell's displayed text.
    return "".join(_text(child) if child.localName == "t" else
                   "".join(_text(text) for text in _children(child, MAIN, "t"))
                   for child in _children(node, MAIN) if child.localName in {"t", "r"})


def _value(cell, strings):
    if _children(cell, MAIN, "f"):
        return "formula", None
    kind = cell.getAttribute("t") or "n"
    if kind == "inlineStr":
        inline = _children(cell, MAIN, "is")
        return "text", _string_value(inline[0]) if inline else ""
    values = _children(cell, MAIN, "v")
    value = _text(values[0]) if values else ""
    if kind == "s":
        return "text", strings[int(value)] if value else ""
    if kind == "str":
        return "text", value
    if kind == "n" and not value:
        return "blank", None
    if kind == "n":
        try:
            return "number", Decimal(value)
        except InvalidOperation as error:
            raise ValueError(f"Invalid numeric cell: {cell.getAttribute('r')}") from error
    return kind, value


def _worksheet(archive, sheet_name, header_row):
    part = _sheet_path(archive, sheet_name)
    document = minidom.parseString(archive.read(part))
    strings = _strings(archive)
    headers = {}
    last_column = 0
    for cell in document.getElementsByTagNameNS(MAIN, "c"):
        column, row = _coordinate(cell.getAttribute("r"))
        last_column = max(last_column, column)
        if row == header_row:
            kind, value = _value(cell, strings)
            if kind == "text" and value:
                label = _normalized(value)
                if label in headers and label in {"thumbnail", "displaysort", "name", "posturl"}:
                    raise ValueError(f"Duplicate workbook header: {value}")
                headers[label] = column
    for local in ("dimension", "mergeCell"):
        for element in document.getElementsByTagNameNS(MAIN, local):
            if element.getAttribute("ref"):
                last_column = max(last_column, *(_coordinate(address)[0]
                                  for address in element.getAttribute("ref").split(":")))
    return part, document, strings, headers, last_column


def choose_bp_thumbnail_column(path, sheet_name, header_row=6):
    """Reuse thumbnail; otherwise append after the last used column, never shift."""
    with ZipFile(path) as archive:
        _, _, _, headers, last_column = _worksheet(archive, sheet_name, header_row)
    column = headers.get("thumbnail") or last_column + 1
    if not 1 <= column < 16384:
        raise ValueError("No available column for the thumbnail header")
    return column


def _sheet_child(document, element, before_names):
    root = document.documentElement
    following = next((child for child in _children(root, MAIN)
                      if child.localName in before_names), None)
    root.insertBefore(element, following)


def _row(document, number):
    data = _children(document.documentElement, MAIN, "sheetData")
    if len(data) != 1:
        raise ValueError("Worksheet needs exactly one sheetData element")
    for row in _children(data[0], MAIN, "row"):
        index = int(row.getAttribute("r"))
        if index == number:
            return row
        if index > number:
            new = _main(document, "row")
            new.setAttribute("r", str(number))
            data[0].insertBefore(new, row)
            return new
    new = _main(document, "row")
    new.setAttribute("r", str(number))
    data[0].appendChild(new)
    return new


def _cell(document, row, column):
    for cell in _children(row, MAIN, "c"):
        index, _ = _coordinate(cell.getAttribute("r"))
        if index == column:
            return cell
        if index > column:
            new = _main(document, "c")
            new.setAttribute("r", _letters(column) + row.getAttribute("r"))
            row.insertBefore(new, cell)
            return new
    new = _main(document, "c")
    new.setAttribute("r", _letters(column) + row.getAttribute("r"))
    row.insertBefore(new, next(iter(_children(row, MAIN, "extLst")), None))
    return new


def _cell_content(document, cell, local, text):
    for old in list(_children(cell, MAIN)):
        if old.localName in {"is", "v"}:
            cell.removeChild(old)
    element = _main(document, local)
    element.appendChild(document.createTextNode(text))
    cell.insertBefore(element, next(iter(_children(cell, MAIN, "extLst")), None))


def _set_column_width(document, column):
    roots = _children(document.documentElement, MAIN, "cols")
    if len(roots) > 1:
        raise ValueError("Ambiguous worksheet column dimensions")
    if roots:
        root = roots[0]
    else:
        root = _main(document, "cols")
        _sheet_child(document, root, {"sheetData"})
    matched = False
    for element in list(_children(root, MAIN, "col")):
        lower, upper = int(element.getAttribute("min")), int(element.getAttribute("max"))
        if not lower <= column <= upper:
            continue
        if element.getAttribute("hidden") in {"1", "true"}:
            raise ValueError("The thumbnail column is hidden")
        if matched:
            raise ValueError("Overlapping thumbnail column dimensions")
        matched = True
        if lower < column:
            left = element.cloneNode(True)
            left.setAttribute("max", str(column - 1))
            root.insertBefore(left, element)
        target = element.cloneNode(True)
        target.setAttribute("min", str(column))
        target.setAttribute("max", str(column))
        target.setAttribute("width", "32")
        target.setAttribute("customWidth", "1")
        root.insertBefore(target, element)
        if upper > column:
            right = element.cloneNode(True)
            right.setAttribute("min", str(column + 1))
            root.insertBefore(right, element)
        root.removeChild(element)
    if not matched:
        target = _main(document, "col")
        for key, value in {"min": str(column), "max": str(column), "width": "32", "customWidth": "1"}.items():
            target.setAttribute(key, value)
        before = next((element for element in _children(root, MAIN, "col")
                       if int(element.getAttribute("min")) > column), None)
        root.insertBefore(target, before)


def _remove_owned_pictures(document):
    for picture in list(document.getElementsByTagNameNS(XDR, "pic")):
        properties = picture.getElementsByTagNameNS(XDR, "cNvPr")
        if not properties or not properties[0].getAttribute("name").startswith(OWNED):
            continue
        parent = picture.parentNode
        parent.removeChild(picture)
        if parent.localName in {"oneCellAnchor", "twoCellAnchor", "absoluteAnchor"}:
            payloads = [node for node in _children(parent)
                        if node.localName not in {"from", "to", "ext", "pos", "clientData"}]
            if not payloads:
                parent.parentNode.removeChild(parent)


def _drawing(archive, sheet_part, sheet_doc, replacements, names):
    sheet_rels = _rels_document(archive, sheet_part)
    references = _children(sheet_doc.documentElement, MAIN, "drawing")
    if len(references) > 1:
        raise ValueError("Multiple worksheet drawing references are unsupported")
    drawing_part = _unique_part(names, "xl/drawings", "xml")
    if references:
        drawing_ref = references[0]
        relation_id = drawing_ref.getAttributeNS(REL, "id")
        relations = [element for element in _children(sheet_rels.documentElement)
                     if element.getAttribute("Id") == relation_id]
        if len(relations) != 1 or relations[0].getAttribute("TargetMode") == "External":
            raise ValueError("Invalid or external worksheet drawing")
        old_part = _resolve(sheet_part, relations[0].getAttribute("Target"))
        drawing_doc = minidom.parseString(archive.read(old_part))
        drawing_rels = _rels_document(archive, old_part)
        for relation in _children(drawing_rels.documentElement):
            if relation.getAttribute("TargetMode") != "External":
                target = _resolve(old_part, relation.getAttribute("Target"))
                relation.setAttribute("Target", posixpath.relpath(target, posixpath.dirname(drawing_part)))
        # Cloning the drawing protects any other sheet sharing the original part.
        relations[0].setAttribute("Target", posixpath.relpath(drawing_part, posixpath.dirname(sheet_part)))
    else:
        drawing_doc = minidom.parseString(f'<xdr:wsDr xmlns:xdr="{XDR}"/>')
        drawing_rels = minidom.parseString(f'<Relationships xmlns="{PACKAGE}"/>')
        relation = _new_relationship(sheet_rels, "drawing", posixpath.relpath(drawing_part, posixpath.dirname(sheet_part)))
        drawing_ref = _main(sheet_doc, "drawing")
        prefix = _prefix(sheet_doc, "r", REL)
        drawing_ref.setAttributeNS(REL, prefix + ":id", relation.getAttribute("Id"))
        _sheet_child(sheet_doc, drawing_ref, {"legacyDrawing", "legacyDrawingHF", "picture", "oleObjects",
                                            "controls", "webPublishItems", "tableParts", "extLst"})
    replacements[_relationship_part(sheet_part)] = sheet_rels.toxml(encoding="utf-8")
    _remove_owned_pictures(drawing_doc)
    return drawing_part, drawing_doc, drawing_rels


def _picture(document, item, column, row_height, relation_id, identity):
    prefixes = {XDR: _prefix(document, "xdr", XDR), DRAWING: _prefix(document, "a", DRAWING)}
    relation_prefix = _prefix(document, "r", REL)

    def element(namespace, local, parent, attrs=None, text=None):
        node = document.createElementNS(namespace, prefixes[namespace] + ":" + local)
        for key, value in (attrs or {}).items():
            node.setAttribute(key, str(value))
        if text is not None:
            node.appendChild(document.createTextNode(str(text)))
        parent.appendChild(node)
        return node

    # Excel's common 7-pixel digit metric, plus its 5-pixel column padding.
    cell_width = (32 * 7 + 5) * 72 / 96
    scale = min((cell_width - 8) / item["width"], (row_height - 8) / item["height"])
    width, height = item["width"] * scale, item["height"] * scale
    cx, cy = round(width * 12700), round(height * 12700)
    anchor = element(XDR, "oneCellAnchor", document.documentElement)
    origin = element(XDR, "from", anchor)
    for key, value in {"col": column - 1, "colOff": round((cell_width - width) / 2 * 12700),
                       "row": item["row"] - 1, "rowOff": round((row_height - height) / 2 * 12700)}.items():
        element(XDR, key, origin, text=value)
    element(XDR, "ext", anchor, {"cx": cx, "cy": cy})
    picture = element(XDR, "pic", anchor)
    properties = element(XDR, "nvPicPr", picture)
    metadata = {"pipeline": 1, "name": item["name"], "filename": item["path"].name,
                "url": item["url"], "sha256": item["original_sha256"]}
    if item["preview"]:
        metadata.update(embedded_sha256=hashlib.sha256(item["bytes"]).hexdigest(),
                        preview_max_pixels=BP_PREVIEW_MAX_PIXELS)
    element(XDR, "cNvPr", properties, {"id": identity, "name": item["stem"],
                                       "descr": json.dumps(metadata, ensure_ascii=False)})
    locks = element(XDR, "cNvPicPr", properties)
    element(DRAWING, "picLocks", locks, {"noChangeAspect": 1})
    fill = element(XDR, "blipFill", picture)
    blip = element(DRAWING, "blip", fill)
    blip.setAttributeNS(REL, relation_prefix + ":embed", relation_id)
    element(DRAWING, "fillRect", element(DRAWING, "stretch", fill))
    shape = element(XDR, "spPr", picture)
    transform = element(DRAWING, "xfrm", shape)
    element(DRAWING, "off", transform, {"x": 0, "y": 0})
    element(DRAWING, "ext", transform, {"cx": cx, "cy": cy})
    element(DRAWING, "avLst", element(DRAWING, "prstGeom", shape, {"prst": "rect"}))
    element(XDR, "clientData", anchor)


def _content_type(document, part, content_type):
    name = "/" + part
    existing = [element for element in _children(document.documentElement, CONTENT, "Override")
                if element.getAttribute("PartName") == name]
    if existing:
        if any(element.getAttribute("ContentType") != content_type for element in existing):
            raise ValueError("Conflicting package content type")
        return
    entry = _same_ns(document, "Override")
    entry.setAttribute("PartName", name)
    entry.setAttribute("ContentType", content_type)
    document.documentElement.appendChild(entry)


def edit_bp_without_excel(path, sheet_name, images, *, sort_updates=None, header_row=6,
                          sort_column=10, thumbnail_column=None):
    """Edit a caller-owned stage, preserving original cells and foreign parts.

    A new thumbnail column is appended rather than inserted. Call
    choose_bp_thumbnail_column before preservation validation to use that policy.
    """
    path = Path(path)
    prepared = []
    seen_rows, seen_stems = set(), set()
    for image in images:
        row, stem, image_path = image["row"], image["stem"], Path(image["path"])
        if isinstance(row, bool) or not isinstance(row, int) or not header_row < row <= 1048576:
            raise ValueError(f"Invalid thumbnail row: {row!r}")
        if not re.fullmatch(r"slcc_unpk_[0-9]{8}_[1-9][0-9]*", stem):
            raise ValueError(f"Invalid BP thumbnail name: {stem}")
        if row in seen_rows or stem in seen_stems:
            raise ValueError("Duplicate BP thumbnail row or filename")
        seen_rows.add(row)
        seen_stems.add(stem)
        with Image.open(image_path) as picture:
            picture.verify()
        original_sha256 = hashlib.sha256(image_path.read_bytes()).hexdigest()
        body = bp_display_bytes(image_path)
        with Image.open(BytesIO(body)) as picture:
            picture.load()
            if picture.format not in {"PNG", "JPEG"}:
                raise ValueError("BP thumbnails must be PNG or JPEG")
            extension, mime = ("png", "image/png") if picture.format == "PNG" else ("jpeg", "image/jpeg")
            prepared.append({**image, "path": image_path, "bytes": body,
                             "width": picture.width, "height": picture.height,
                             "extension": extension, "mime": mime,
                             "original_sha256": original_sha256,
                             "preview": hashlib.sha256(body).hexdigest() != original_sha256})

    replacements = {}
    with ZipFile(path) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError("Duplicate ZIP parts in source workbook")
        names = set(archive.namelist())
        part, document, strings, headers, last_column = _worksheet(archive, sheet_name, header_row)
        if "name" not in headers or "posturl" not in headers:
            raise ValueError("Expected Name and post_url headers")
        expected_column = headers.get("thumbnail") or last_column + 1
        column = thumbnail_column if thumbnail_column is not None else expected_column
        if column != expected_column or not 1 <= column < 16384:
            raise ValueError("New BP thumbnail columns must be appended after the last used column")
        if sort_updates and headers.get("displaysort") != sort_column:
            raise ValueError("display_sort column does not match the workbook header")
        for row, value in (sort_updates or {}).items():
            if isinstance(row, bool) or not isinstance(row, int) or not header_row < row <= 1048576:
                raise ValueError(f"Invalid display_sort row: {row!r}")
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"Invalid display_sort value at row {row}")
            cell = _cell(document, _row(document, row), sort_column)
            kind, old = _value(cell, strings)
            blank = kind == "blank" or (kind == "text" and not old.strip())
            if not blank:
                if kind != "number" or old != value:
                    raise ValueError(f"Refusing to overwrite existing display_sort at row {row}")
                continue
            cell.setAttribute("t", "n")
            _cell_content(document, cell, "v", str(value))

        if "thumbnail" not in headers:
            cell = _cell(document, _row(document, header_row), column)
            cell.setAttribute("t", "inlineStr")
            inline = _main(document, "is")
            text = _main(document, "t")
            text.appendChild(document.createTextNode("thumbnail"))
            inline.appendChild(text)
            cell.appendChild(inline)
        _set_column_width(document, column)
        dimensions = _children(document.documentElement, MAIN, "dimension")
        if dimensions:
            first, *rest = dimensions[0].getAttribute("ref").split(":")
            last = rest[-1] if rest else first
            _, bottom = _coordinate(last)
            dimensions[0].setAttribute("ref", first + ":" + _letters(max(last_column, column)) + str(max(bottom, header_row)))
        drawing_part, drawing_doc, drawing_rels = _drawing(archive, part, document, replacements, names)
        identities = [int(node.getAttribute("id")) for node in drawing_doc.getElementsByTagName("*")
                      if node.localName == "cNvPr" and node.getAttribute("id").isdigit()]
        identity = max(identities, default=0)
        content = minidom.parseString(archive.read("[Content_Types].xml"))
        format_properties = _children(document.documentElement, MAIN, "sheetFormatPr")
        default_height = float(format_properties[0].getAttribute("defaultRowHeight") or 15) if format_properties else 15
        for image in prepared:
            row = _row(document, image["row"])
            if row.getAttribute("hidden") in {"1", "true"}:
                raise ValueError(f"Thumbnail row is hidden: {image['row']}")
            height = max(float(row.getAttribute("ht") or default_height), 112)
            row.setAttribute("ht", format(height, ".15g"))
            row.setAttribute("customHeight", "1")
            media = _unique_part(names, "xl/media", image["extension"])
            relation = _new_relationship(drawing_rels, "image", posixpath.relpath(media, posixpath.dirname(drawing_part)))
            identity += 1
            _picture(drawing_doc, image, column, height, relation.getAttribute("Id"), identity)
            replacements[media] = image["bytes"]
            _content_type(content, media, image["mime"])
        replacements[part] = document.toxml(encoding="utf-8")
        replacements[drawing_part] = drawing_doc.toxml(encoding="utf-8")
        replacements[_relationship_part(drawing_part)] = drawing_rels.toxml(encoding="utf-8")
        _content_type(content, drawing_part, DRAWING_TYPE)
        replacements["[Content_Types].xml"] = content.toxml(encoding="utf-8")

        with tempfile.NamedTemporaryFile(prefix=".bp_drawing_", suffix=".xlsx", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as destination:
                for entry in archive.infolist():
                    destination.writestr(entry, replacements.pop(entry.filename, None)
                                         if entry.filename in replacements else archive.read(entry.filename))
                for name, body in replacements.items():
                    destination.writestr(name, body)
            # The source archive must release the Windows handle before replace.
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return column
