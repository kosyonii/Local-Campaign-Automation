"""Private cell-image provenance in standard workbook Custom XML parts.

The rich value's Text is visible alt text, not a metadata storage channel.
Each write adds an immutable custom XML item and its standard properties part.
Record hashes detect accidental payload corruption; they are not signatures.
"""

import hashlib
import json
import posixpath
import re
from urllib.parse import unquote
import uuid
from xml.dom import minidom
from xml.etree import ElementTree as ET


NAMESPACE = "urn:slcc:thumbnail-crawler:cell-image-provenance:v1"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
PROPERTIES = "http://schemas.openxmlformats.org/officeDocument/2006/customXml"
PROPERTIES_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.customXmlProperties+xml"
WORKBOOK_RELS = "xl/_rels/workbook.xml.rels"
CONTENT_TYPES = "[Content_Types].xml"
BINDINGS = ("sheet", "cell", "value_index", "media", "relation_id")


def _resolve(part, target):
    target = unquote(target)
    result = target.lstrip("/") if target.startswith("/") else posixpath.normpath(
        posixpath.join(posixpath.dirname(part), target))
    if "\\" in result or result.startswith("../"):
        raise ValueError("잘못된 셀 이미지 메타데이터 경로입니다.")
    return result


def _relation_part(part):
    folder, name = posixpath.split(part)
    return posixpath.join(folder, "_rels", name + ".rels")


def _digest(record):
    body = {key: record[key] for key in (*BINDINGS, "metadata")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _check(record):
    if (not isinstance(record.get("sheet"), str) or not record["sheet"].startswith("xl/worksheets/")
            or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]*", record.get("cell", ""))
            or type(record.get("value_index")) is not int or record["value_index"] < 0
            or not isinstance(record.get("media"), str) or not record["media"].startswith("xl/media/")
            or not isinstance(record.get("relation_id"), str) or not record["relation_id"]):
        raise ValueError("셀 이미지의 비공개 메타데이터 연결이 올바르지 않습니다.")
    metadata = record.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("pipeline") != 2 or metadata.get("layout") != "in_cell_fill_v1":
        raise ValueError("셀 이미지의 비공개 메타데이터 형식이 올바르지 않습니다.")
    for key in ("sha256", "rendered_sha256"):
        if not isinstance(metadata.get(key), str) or not re.fullmatch(r"[a-f0-9]{64}", metadata[key]):
            raise ValueError("셀 이미지의 비공개 메타데이터 SHA-256이 올바르지 않습니다.")
    for key in ("name", "url", "stem", "filename"):
        if not isinstance(metadata.get(key), str):
            raise ValueError("셀 이미지의 비공개 메타데이터 값이 올바르지 않습니다.")
    if (not metadata["filename"] or any(c in metadata["filename"] for c in "/\\")
            or not metadata["stem"].startswith("slcc_local_")):
        raise ValueError("셀 이미지의 비공개 파일명이 올바르지 않습니다.")


def _new_element(document, namespace, name):
    result = document.createElementNS(namespace, name)
    result.setAttribute("xmlns", namespace)
    return result


def build_private_metadata(parts, records):
    """Return changed/new ZIP parts; every existing Custom XML item stays intact."""
    if not records:
        return {}
    for record in records:
        _check(record)
    identifier = uuid.uuid4()
    suffix = identifier.hex
    item = f"customXml/item_slcc_{suffix}.xml"
    properties = f"customXml/itemProps_slcc_{suffix}.xml"
    item_relations = _relation_part(item)
    if any(name in parts for name in (item, properties, item_relations)):
        raise ValueError("셀 이미지 메타데이터 파일 이름이 충돌했습니다.")
    root = ET.Element(f"{{{NAMESPACE}}}images", version="1")
    for record in records:
        entry = ET.SubElement(root, f"{{{NAMESPACE}}}image", {
            key: str(record[key]) for key in BINDINGS})
        entry.set("sha256", _digest(record))
        ET.SubElement(entry, f"{{{NAMESPACE}}}provenance").text = json.dumps(
            record["metadata"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    props = ET.Element(f"{{{PROPERTIES}}}datastoreItem", {
        f"{{{PROPERTIES}}}itemID": "{" + str(identifier).upper() + "}"})
    refs = ET.SubElement(props, f"{{{PROPERTIES}}}schemaRefs")
    ET.SubElement(refs, f"{{{PROPERTIES}}}schemaRef", {f"{{{PROPERTIES}}}uri": NAMESPACE})
    item_rels = ET.Element(f"{{{PACKAGE}}}Relationships")
    ET.SubElement(item_rels, f"{{{PACKAGE}}}Relationship", Id="rIdProperties",
                  Type=REL + "/customXmlProps", Target=posixpath.basename(properties))
    workbook_rels = minidom.parseString(parts[WORKBOOK_RELS])
    relation = _new_element(workbook_rels, PACKAGE, "Relationship")
    for name, value in {"Id": "rIdSlcc" + suffix, "Type": REL + "/customXml", "Target": "../" + item}.items():
        relation.setAttribute(name, value)
    workbook_rels.documentElement.appendChild(relation)
    content = minidom.parseString(parts[CONTENT_TYPES])
    for part, mime in [(item, "application/xml"), (properties, PROPERTIES_CONTENT_TYPE)]:
        override = _new_element(content, CONTENT, "Override")
        override.setAttribute("PartName", "/" + part)
        override.setAttribute("ContentType", mime)
        content.documentElement.appendChild(override)
    return {item: ET.tostring(root, encoding="utf-8", xml_declaration=True),
            properties: ET.tostring(props, encoding="utf-8", xml_declaration=True),
            item_relations: ET.tostring(item_rels, encoding="utf-8", xml_declaration=True),
            WORKBOOK_RELS: workbook_rels.toxml(encoding="utf-8"),
            CONTENT_TYPES: content.toxml(encoding="utf-8")}


def read_private_metadata(archive):
    """Read only linked, recognized Custom XML items and validate their payloads."""
    if WORKBOOK_RELS not in archive.namelist():
        return []
    result, seen_items = [], set()
    content = ET.fromstring(archive.read(CONTENT_TYPES))
    overrides = {e.get("PartName", "").lstrip("/"): e.get("ContentType") for e in content
                 if e.tag == f"{{{CONTENT}}}Override"}
    defaults = {e.get("Extension"): e.get("ContentType") for e in content if e.tag == f"{{{CONTENT}}}Default"}
    for relationship in ET.fromstring(archive.read(WORKBOOK_RELS)):
        if relationship.get("Type") != REL + "/customXml" or relationship.get("TargetMode") == "External":
            continue
        part = _resolve("xl/workbook.xml", relationship.get("Target", ""))
        try:
            root = ET.fromstring(archive.read(part))
        except (KeyError, ET.ParseError) as error:
            if posixpath.basename(part).startswith("item_slcc_"):
                raise ValueError("셀 이미지의 비공개 XML 파일이 손상되었습니다.") from error
            continue
        if root.tag != f"{{{NAMESPACE}}}images":
            continue
        if part in seen_items:
            raise ValueError("셀 이미지의 비공개 XML 연결이 중복됩니다.")
        seen_items.add(part)
        if root.get("version") != "1" or overrides.get(part, defaults.get("xml")) != "application/xml":
            raise ValueError("셀 이미지의 비공개 XML 버전 또는 파일 형식이 올바르지 않습니다.")
        try:
            relations = [r for r in ET.fromstring(archive.read(_relation_part(part)))
                         if r.get("Type") == REL + "/customXmlProps"]
            if len(relations) != 1 or relations[0].get("TargetMode") == "External":
                raise ValueError("Invalid customXmlProps relationship")
            properties_part = _resolve(part, relations[0].get("Target", ""))
            properties = ET.fromstring(archive.read(properties_part))
            uuid.UUID(properties.get(f"{{{PROPERTIES}}}itemID", "").strip("{}"))
            refs = properties.findall(f"{{{PROPERTIES}}}schemaRefs/{{{PROPERTIES}}}schemaRef")
            if (properties.tag != f"{{{PROPERTIES}}}datastoreItem"
                    or not any(r.get(f"{{{PROPERTIES}}}uri") == NAMESPACE for r in refs)
                    or overrides.get(properties_part) != PROPERTIES_CONTENT_TYPE):
                raise ValueError("Invalid custom XML properties")
        except (KeyError, ET.ParseError, ValueError) as error:
            raise ValueError("셀 이미지의 비공개 XML 속성 연결이 올바르지 않습니다.") from error
        for entry in root:
            if entry.tag != f"{{{NAMESPACE}}}image":
                raise ValueError("지원하지 않는 비공개 셀 이미지 기록입니다.")
            try:
                record = {key: entry.attrib[key] for key in BINDINGS}
                record["value_index"] = int(record["value_index"])
                payloads = entry.findall(f"{{{NAMESPACE}}}provenance")
                if len(payloads) != 1:
                    raise ValueError("Missing or duplicate provenance")
                record["metadata"] = json.loads(payloads[0].text or "")
                _check(record)
                if _digest(record) != entry.get("sha256"):
                    raise ValueError("Payload checksum differs")
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError("셀 이미지의 비공개 메타데이터가 손상되었거나 변경되었습니다.") from error
            result.append(record)
    return result


def lookup_private_metadata(records, *, sheet, cell, value_index, media, relation_id,
                            rendered_sha256, alt_text):
    binding = {"sheet": sheet, "cell": cell, "value_index": value_index,
               "media": media, "relation_id": relation_id}
    matches = [record for record in records if all(record[key] == binding[key] for key in BINDINGS)]
    if len(matches) > 1:
        raise ValueError("현재 셀 이미지의 비공개 기록이 중복됩니다.")
    if not matches:
        return None
    metadata = matches[0]["metadata"]
    if metadata["rendered_sha256"] != rendered_sha256:
        raise ValueError("Native cell image bytes differ from private metadata SHA-256")
    if metadata["name"] != alt_text:
        raise ValueError("Native cell image alt text differs from private metadata")
    return dict(metadata)
