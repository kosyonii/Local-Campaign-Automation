"""Preservation checks for direct XLSX editing, independent of desktop Excel."""

import posixpath
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from bp_workbook import _sheet_path

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _rels(part):
    folder, name = posixpath.split(part)
    return posixpath.join(folder, "_rels", name + ".rels")


def _resolve(part, target):
    return target.lstrip("/") if target.startswith("/") else posixpath.normpath(
        posixpath.join(posixpath.dirname(part), target))


def _editable_parts(archive, sheet):
    result = {"[Content_Types].xml", "xl/_rels/workbook.xml.rels",
              "xl/metadata.xml", sheet, _rels(sheet)}
    result.update(name for name in archive.namelist() if name.startswith("xl/richData/"))
    if _rels(sheet) in archive.namelist():
        for relation in ET.fromstring(archive.read(_rels(sheet))):
            if relation.get("Type", "").endswith("/drawing") and relation.get("TargetMode") != "External":
                drawing = _resolve(sheet, relation.get("Target", ""))
                result.update((drawing, _rels(drawing)))
    return result


def _fingerprint(element, preserve_space=False):
    # Unknown extension XML can contain meaningful mixed content or explicitly
    # preserved whitespace. Ignore serializer indentation only when it is safe.
    inherited_space = preserve_space
    setting = element.get("{http://www.w3.org/XML/1998/namespace}space")
    if setting is not None:
        preserve_space = setting == "preserve"
    return (element.tag, tuple(sorted(element.attrib.items())),
            element.text if element.text and (preserve_space or element.text.strip()) else "",
            tuple(_fingerprint(child, preserve_space) for child in element),
            element.tail if element.tail and (inherited_space or element.tail.strip()) else "")


def _sheet_layout(archive, part):
    cells, rows, sections, columns = {}, {}, [], {}
    root_attributes = None
    mutable = {"sheetData", "cols", "drawing", "dimension"}
    with archive.open(part) as stream:
        depth = 0
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                depth += 1
                if depth == 1:
                    root_attributes = dict(element.attrib)
                continue
            if element.tag == f"{{{MAIN}}}c":
                cells[element.get("r")] = dict(element.attrib)
                element.clear()
            elif element.tag == f"{{{MAIN}}}row":
                rows[element.get("r")] = dict(element.attrib)
                element.clear()
            elif element.tag == f"{{{MAIN}}}col":
                first, last = int(element.get("min")), int(element.get("max"))
                if not 1 <= first <= last <= 16384:
                    raise ValueError("Invalid original worksheet column range")
                attributes = {key: value for key, value in element.attrib.items()
                              if key not in {"min", "max"}}
                for column in range(first, last + 1):
                    columns[column] = attributes
                element.clear()
            elif depth == 2:
                if element.tag.removeprefix("{" + MAIN + "}") not in mutable:
                    sections.append(_fingerprint(element))
                element.clear()
            depth -= 1
    return cells, rows, sections, columns, root_attributes


def validate_preserved_parts(before, after, sheet_name, images, *, sort_updates=None,
                             thumbnail_column=None, sort_column=10, preserve_dimensions=False):
    """Reject style, unsupported-feature or unrelated-part loss before publishing."""
    from openpyxl.utils import get_column_letter
    with ZipFile(before) as original, ZipFile(after) as result:
        names = result.namelist()
        if len(names) != len(set(names)) or any(name.startswith("/") for name in names):
            raise ValueError("Invalid or duplicate XLSX package paths")
        part = _sheet_path(original, sheet_name)
        if _sheet_path(result, sheet_name) != part:
            raise ValueError("Original worksheet relationship changed")
        editable = _editable_parts(original, part)
        for name in original.namelist():
            if name not in names:
                raise ValueError(f"Original workbook part disappeared: {name}")
            if name not in editable and original.read(name) != result.read(name):
                raise ValueError(f"Original workbook format or data part changed: {name}")
        old_cells, old_rows, old_sections, old_columns, old_root = _sheet_layout(original, part)
        new_cells, new_rows, new_sections, new_columns, new_root = _sheet_layout(result, part)
        if old_root != new_root:
            raise ValueError("Original worksheet root settings changed")
        if old_sections != new_sections:
            raise ValueError("Original worksheet settings, links or formatting changed")
        # A writer may split a column range to resize the BP image column.
        # Compare effective per-column attributes so a harmless split passes,
        # while widths, visibility and styles of all other columns stay fixed.
        for column in old_columns.keys() | new_columns.keys():
            allowed = {"width", "customWidth"} if not preserve_dimensions and column == thumbnail_column else set()
            expected = {key: value for key, value in old_columns.get(column, {}).items() if key not in allowed}
            actual = {key: value for key, value in new_columns.get(column, {}).items() if key not in allowed}
            if expected != actual:
                raise ValueError(f"Original column settings changed: {column}")
        image_addresses = {f"{get_column_letter(thumbnail_column)}{image['row']}" for image in images}
        sort_addresses = {f"{get_column_letter(sort_column)}{row}" for row in (sort_updates or {})}
        for address, attributes in old_cells.items():
            current = new_cells.get(address)
            if current is None:
                raise ValueError(f"Original styled cell disappeared: {address}")
            allowed = {"t", "vm"} if address in image_addresses else set()
            # Changing a blank sort cell to a number may remove its string type.
            if address in sort_addresses:
                allowed.add("t")
            expected = {key: value for key, value in attributes.items() if key not in allowed}
            actual = {key: value for key, value in current.items() if key not in allowed}
            if expected != actual:
                raise ValueError(f"Original cell style or metadata changed: {address}")
        image_rows = {str(image["row"]) for image in images}
        for row, attributes in old_rows.items():
            if row not in new_rows:
                raise ValueError(f"Original worksheet row disappeared: {row}")
            # BP displays pictures in taller rows; local heights remain checked.
            allowed = {"spans"} | ({"ht", "customHeight"} if not preserve_dimensions and row in image_rows else set())
            expected = {key: value for key, value in attributes.items() if key not in allowed}
            actual = {key: value for key, value in new_rows[row].items() if key not in allowed}
            if expected != actual:
                raise ValueError(f"Original row settings changed: {row}")
    return True
