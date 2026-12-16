"""Read, render and verify native Excel rich-value cell images."""

import hashlib
import json
from pathlib import Path
import posixpath
import uuid
from xml.dom import minidom
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image, ImageOps
from bp_workbook import _sheet_path
from cell_image_metadata import (build_private_metadata, lookup_private_metadata,
                                 read_private_metadata)

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RICH = "http://schemas.microsoft.com/office/spreadsheetml/2017/richdata"
VALUES = "xl/richData/rdrichvalue.xml"
STRUCTURES = "xl/richData/rdrichvaluestructure.xml"
RICH_RELS = "xl/richData/richValueRel.xml"
RELS = "xl/richData/_rels/richValueRel.xml.rels"
LAYOUT = "in_cell_fill_v1"


def _at(items, index):
    index = int(index)
    if index < 0 or index >= len(items):
        raise ValueError("Invalid native cell-image metadata index")
    return items[index]


def read_cell_images(path, sheet_name):
    with ZipFile(path) as archive:
        return _read_cell_images(archive, sheet_name)


def _read_cell_images(archive, sheet_name):
    if "xl/metadata.xml" not in archive.namelist() or VALUES not in archive.namelist():
        return {}
    metadata = ET.fromstring(archive.read("xl/metadata.xml"))
    types = metadata.find(f"{{{MAIN}}}metadataTypes")
    future = metadata.find(f"{{{MAIN}}}futureMetadata[@name='XLRICHVALUE']")
    value_metadata = metadata.find(f"{{{MAIN}}}valueMetadata")
    if types is None or future is None or value_metadata is None:
        return {}
    values = list(ET.fromstring(archive.read(VALUES)))
    structures = list(ET.fromstring(archive.read(STRUCTURES)))
    rich_rels = list(ET.fromstring(archive.read(RICH_RELS)))
    relations = {e.get("Id"): e for e in ET.fromstring(archive.read(RELS))}
    private_records = read_private_metadata(archive)
    sheet_part = _sheet_path(archive, sheet_name)
    result = {}
    with archive.open(sheet_part) as stream:
        for _, cell in ET.iterparse(stream, events=("end",)):
            if cell.tag == f"{{{MAIN}}}c" and cell.get("vm"):
                try:
                    block = _at(value_metadata, int(cell.get("vm")) - 1)
                    records = [rc for rc in block if _at(types, int(rc.get("t")) - 1).get("name") == "XLRICHVALUE"]
                    if not records:
                        continue
                    record = records[0]
                    rvb = _at(future, record.get("v")).find(f".//{{{RICH}}}rvb")
                    value_index = int(rvb.get("i"))
                    value = _at(values, value_index)
                    structure = _at(structures, value.get("s"))
                    if structure.get("t") != "_localImage":
                        continue
                    keys = [key.get("n") for key in structure]
                    relation_index = int(value[keys.index("_rvRel:LocalImageIdentifier")].text)
                    relation_id = _at(rich_rels, relation_index).get(f"{{{REL}}}id")
                    relation = relations[relation_id]
                    if relation.get("TargetMode") == "External":
                        raise ValueError("Externally linked cell image")
                    target = relation.get("Target")
                    media = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl/richData", target))
                    if not media.startswith("xl/media/"):
                        raise ValueError("Invalid cell image media path")
                    text_index = keys.index("Text") if "Text" in keys else None
                    text = (value[text_index].text or "") if text_index is not None else ""
                    rendered_digest = hashlib.sha256(archive.read(media)).hexdigest()
                    provenance = lookup_private_metadata(
                        private_records, sheet=sheet_part, cell=cell.get("r"), value_index=value_index,
                        media=media, relation_id=relation_id, rendered_sha256=rendered_digest, alt_text=text)
                    metadata_source = "custom_xml" if provenance is not None else ""
                    if provenance is None:
                        try:
                            provenance = json.loads(text or "")
                            if not isinstance(provenance, dict):
                                provenance = {}
                        except ValueError:
                            provenance = {}
                        if provenance:
                            metadata_source = "legacy_text"
                    result[cell.get("r")] = {
                        "media": media, "sha256": rendered_digest,
                        "metadata": provenance, "value_index": value_index,
                        "text_index": text_index, "relation_id": relation_id,
                        "alt_text": text, "metadata_source": metadata_source,
                    }
                except (IndexError, KeyError, TypeError, AttributeError) as exc:
                    raise ValueError(f"Invalid native cell image at {cell.get('r')}") from exc
                cell.clear()
            elif cell.tag == f"{{{MAIN}}}row":
                cell.clear()
    return result


def render_cell_image(source, target, width_points, height_points):
    """Crop a display copy; downloaded originals stay in thumbnails/cache."""
    size = (max(1, round(width_points * 4)), max(1, round(height_points * 4)))
    with Image.open(source) as original:
        image = ImageOps.exif_transpose(original)
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        image = ImageOps.fit(image, size, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        image.save(target, format="PNG")
    return hashlib.sha256(Path(target).read_bytes()).hexdigest()


def finalize_cell_images(path, sheet_name, column, images):
    """Restore rendered PNGs with human alt text and private Custom XML provenance."""
    from openpyxl.utils import get_column_letter
    temporary = path.with_suffix(".incell.xlsx")
    replacements, additions, private_records = {}, {}, []
    try:
        with ZipFile(path) as archive:
            records = _read_cell_images(archive, sheet_name)
            if not images:
                return
            values = minidom.parseString(archive.read(VALUES))
            structures = minidom.parseString(archive.read(STRUCTURES))
            relations = minidom.parseString(archive.read(RELS))
            rich_rels = minidom.parseString(archive.read(RICH_RELS))
            metadata = minidom.parseString(archive.read("xl/metadata.xml"))
            sheet_part = _sheet_path(archive, sheet_name)
            worksheet = minidom.parseString(archive.read(sheet_part))
            cells = {cell.getAttribute("r"): cell for cell in worksheet.getElementsByTagNameNS(MAIN, "c")}
            metadata_types = metadata.getElementsByTagNameNS(MAIN, "metadataType")
            type_index = next(i + 1 for i, node in enumerate(metadata_types) if node.getAttribute("name") == "XLRICHVALUE")
            future = next(node for node in metadata.getElementsByTagNameNS(MAIN, "futureMetadata") if node.getAttribute("name") == "XLRICHVALUE")
            value_metadata = metadata.getElementsByTagNameNS(MAIN, "valueMetadata")[0]
            content = minidom.parseString(archive.read("[Content_Types].xml"))
            rows = values.documentElement.getElementsByTagNameNS(RICH, "rv")
            structure_nodes = structures.documentElement.getElementsByTagNameNS(RICH, "s")
            for image in images:
                address = f"{get_column_letter(column)}{image['row']}"
                record = records.get(address)
                if not record:
                    raise ValueError(f"실제 셀 내부 이미지로 변환되지 않았습니다: {address}")
                body = Path(image["rendered_path"]).read_bytes()
                rendered_digest = hashlib.sha256(body).hexdigest()
                media = f"xl/media/cell_{uuid.uuid4().hex}.png"
                additions[media] = body
                # Always allocate a private rich value and relation. Excel may
                # deduplicate equal pictures across unrelated rows/workbooks.
                rid = "rIdCell" + uuid.uuid4().hex
                rel = relations.createElementNS(REL.replace("officeDocument", "package"), "Relationship")
                rel.setAttribute("xmlns", REL.replace("officeDocument", "package"))
                rel.setAttribute("Id", rid)
                rel.setAttribute("Type", REL + "/image")
                rel.setAttribute("Target", posixpath.relpath(media, "xl/richData"))
                relations.documentElement.appendChild(rel)
                rich_relation_index = len(rich_rels.documentElement.getElementsByTagNameNS("http://schemas.microsoft.com/office/spreadsheetml/2022/richvaluerel", "rel"))
                rich_rel = rich_rels.createElementNS("http://schemas.microsoft.com/office/spreadsheetml/2022/richvaluerel", "rel")
                rich_rel.setAttribute("xmlns", "http://schemas.microsoft.com/office/spreadsheetml/2022/richvaluerel")
                rich_rel.setAttribute("xmlns:r", REL)
                rich_rel.setAttributeNS(REL, "r:id", rid)
                rich_rels.documentElement.appendChild(rich_rel)
                override = content.createElementNS(content.documentElement.namespaceURI, "Override")
                override.setAttribute("PartName", "/" + media)
                override.setAttribute("ContentType", "image/png")
                content.documentElement.appendChild(override)
                provenance = {"pipeline": 2, "layout": LAYOUT, "stem": image["stem"],
                              "url": image["url"], "name": image["name"],
                              "filename": Path(image["path"]).name,
                              "sha256": hashlib.sha256(Path(image["path"]).read_bytes()).hexdigest(),
                              "rendered_sha256": rendered_digest}
                value_node = rows[record["value_index"]]
                structure_index = int(value_node.getAttribute("s"))
                structure = structure_nodes[structure_index]
                keys = [key.getAttribute("n") for key in structure.getElementsByTagNameNS(RICH, "k")]
                if "Text" not in keys:
                    key_node = structures.createElementNS(RICH, "k")
                    key_node.setAttribute("xmlns", RICH)
                    key_node.setAttribute("n", "Text")
                    key_node.setAttribute("t", "s")
                    structure.appendChild(key_node)
                    for value_row in rows:
                        if int(value_row.getAttribute("s")) == structure_index:
                            empty_value = values.createElementNS(RICH, "v")
                            empty_value.setAttribute("xmlns", RICH)
                            value_row.appendChild(empty_value)
                    keys.append("Text")
                new_value = value_node.cloneNode(True)
                new_value.getElementsByTagNameNS(RICH, "v")[keys.index("_rvRel:LocalImageIdentifier")].firstChild.nodeValue = str(rich_relation_index)
                node = new_value.getElementsByTagNameNS(RICH, "v")[keys.index("Text")]
                for child in list(node.childNodes):
                    node.removeChild(child)
                node.appendChild(values.createTextNode(str(image["name"])))
                new_value_index = len(values.documentElement.getElementsByTagNameNS(RICH, "rv"))
                values.documentElement.appendChild(new_value)
                values.documentElement.setAttribute("count", str(new_value_index + 1))
                private_records.append({"sheet": sheet_part, "cell": address,
                                        "value_index": new_value_index, "media": media,
                                        "relation_id": rid, "metadata": provenance})
                future_index = len(future.getElementsByTagNameNS(MAIN, "bk"))
                block = metadata.createElementNS(MAIN, "bk")
                block.setAttribute("xmlns", MAIN)
                ext_list = metadata.createElementNS(MAIN, "extLst")
                ext = metadata.createElementNS(MAIN, "ext")
                ext.setAttribute("uri", "{3e2802c4-a4d2-4d8b-9148-e3be6c30e623}")
                rvb = metadata.createElementNS(RICH, "xlrd:rvb")
                rvb.setAttribute("xmlns:xlrd", RICH)
                rvb.setAttribute("i", str(new_value_index))
                ext.appendChild(rvb)
                ext_list.appendChild(ext)
                block.appendChild(ext_list)
                future.appendChild(block)
                future.setAttribute("count", str(future_index + 1))
                block = metadata.createElementNS(MAIN, "bk")
                block.setAttribute("xmlns", MAIN)
                rc = metadata.createElementNS(MAIN, "rc")
                rc.setAttribute("t", str(type_index))
                rc.setAttribute("v", str(future_index))
                block.appendChild(rc)
                value_metadata.appendChild(block)
                count = len(value_metadata.getElementsByTagNameNS(MAIN, "bk"))
                value_metadata.setAttribute("count", str(count))
                cells[address].setAttribute("vm", str(count))
                image["rendered_sha256"] = rendered_digest
            replacements[VALUES] = values.toxml(encoding="utf-8")
            replacements[STRUCTURES] = structures.toxml(encoding="utf-8")
            replacements[RELS] = relations.toxml(encoding="utf-8")
            replacements[RICH_RELS] = rich_rels.toxml(encoding="utf-8")
            replacements["xl/metadata.xml"] = metadata.toxml(encoding="utf-8")
            replacements[sheet_part] = worksheet.toxml(encoding="utf-8")
            replacements["[Content_Types].xml"] = content.toxml(encoding="utf-8")
            original_parts = {info.filename: archive.read(info.filename) for info in archive.infolist()}
            private_parts = build_private_metadata({**original_parts, **replacements, **additions}, private_records)
            for part, body in private_parts.items():
                if part in original_parts:
                    replacements[part] = body
                else:
                    additions[part] = body
            with ZipFile(temporary, "w") as output:
                for info in archive.infolist():
                    output.writestr(info, replacements.get(info.filename, archive.read(info.filename)))
                for name, body in additions.items():
                    output.writestr(name, body)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
