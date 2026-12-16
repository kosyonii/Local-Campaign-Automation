"""Durable, URL-verified downloads independent of workbook names and row order."""

import hashlib
import json
import os
from pathlib import Path
import re
from threading import Lock
import uuid

from bp_naming import naming_for
from pipeline_support import GENERATED_IMAGE, verify_image


def atomic_bytes(path: Path, body: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"안전한 이미지 저장 경로가 아닙니다: {path.name}")
    temporary = path.parent / (".image_" + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def publish_thumbnail(stage: Path, output: Path, result: dict):
    """Publish each completed row immediately; never trust the filename alone."""
    filename = result.get("file")
    if not filename:
        return
    if not GENERATED_IMAGE.fullmatch(filename):
        raise ValueError("잘못된 썸네일 파일명입니다.")
    source = stage / filename
    verify_image(source)
    destination = output / filename
    if destination.is_symlink() or not destination.resolve().is_relative_to(output.resolve()):
        raise ValueError("안전한 썸네일 저장 경로가 아닙니다.")
    body = source.read_bytes()
    if not destination.exists() or destination.read_bytes() != body:
        atomic_bytes(destination, body)


class DownloadStore:
    """Only automatic downloads enter this cross-workbook store, never manuals.

    Images are immutable by byte hash. Publish each URL's JSON record last
    so a crash cannot associate a URL with a partially written image.
    """

    def __init__(self, directory: Path):
        self.directory = directory
        self._lock = Lock()

    @staticmethod
    def key(url):
        return hashlib.sha256(url.encode("utf-8")).hexdigest()

    def save(self, entry, stage: Path, result: dict):
        with self._lock:
            return self._save(entry, stage, result)

    def _save(self, entry, stage: Path, result: dict):
        if result.get("status") != "downloaded" or not result.get("file"):
            return
        source = stage / result["file"]
        digest, width, height = verify_image(source)
        key = self.key(entry.url)
        filename = f"{digest}{source.suffix.lower()}"
        target = self.directory / filename
        body = source.read_bytes()
        if target.is_symlink():
            raise ValueError("안전한 이미지 기록 경로가 아닙니다.")
        if not target.exists() or target.read_bytes() != body:
            atomic_bytes(target, body)
        record = {"version": 1, "kind": "automatic", "url": entry.url, "file": filename,
                  "sha256": digest, "width": width, "height": height,
                  "image_url": result.get("image_url", ""),
                  "image_origin_url": result.get("image_origin_url", entry.url),
                  "source": result.get("source", ""), "warnings": result.get("warnings", "")}
        atomic_bytes(self.directory / (key + ".json"),
                     json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8"))

    def restore(self, entry, stage: Path):
        with self._lock:
            return self._restore(entry, stage)

    def _restore(self, entry, stage: Path):
        key = self.key(entry.url)
        record_path = self.directory / (key + ".json")
        try:
            if record_path.is_symlink():
                return None
            record = json.loads(record_path.read_text(encoding="utf-8"))
            if not isinstance(record, dict) or record.get("version") != 1 or record.get("kind") != "automatic" or record.get("url") != entry.url:
                return None
            filename = record.get("file", "")
            digest = record.get("sha256", "")
            if not isinstance(filename, str) or not isinstance(digest, str):
                return None
            if not re.fullmatch(r"[a-f0-9]{64}", digest) or not re.fullmatch(re.escape(digest) + r"\.(?:jpg|jpeg|png)", filename):
                return None
            source = self.directory / filename
            if source.is_symlink() or not source.resolve().is_relative_to(self.directory.resolve()):
                return None
            actual, width, height = verify_image(source)
            if actual != digest:
                return None
            target = stage / (naming_for(entry).stem + source.suffix.lower())
            target.write_bytes(source.read_bytes())
            return {"row": entry.row, "name": entry.name, "post_url": entry.url,
                    "file": target.name, "sha256": actual, "width": width, "height": height,
                    "status": "existing", "source": "verified_download", "error": "",
                    "image_url": record.get("image_url", ""),
                    "image_origin_url": record.get("image_origin_url", entry.url),
                    "warnings": record.get("warnings", "")}
        except (OSError, ValueError, TypeError):
            return None
