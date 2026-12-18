"""Immutable per-run output archives grouped by the Korean calendar date."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from threading import Lock
import traceback

from persistent_images import atomic_bytes


def korean_now():
    return datetime.now(timezone(timedelta(hours=9)))


class RunArchive:
    def __init__(self, result_root: Path, profile: str):
        started = korean_now()
        parent = result_root / started.strftime("%Y-%m-%d")
        parent.mkdir(parents=True, exist_ok=True)
        label = started.strftime("%H%M%S_%f")
        counter = 1
        while True:
            self.directory = parent / (label if counter == 1 else f"{label}_{counter}")
            try:
                self.directory.mkdir()
                break
            except FileExistsError:
                counter += 1
        self._lock = Lock()
        self.images = {}
        self.metadata = {"version": 1, "profile": profile, "started_at": started.isoformat(),
                         "status": "running", "input": None, "source_sha256": None}
        self._save()

    def _save(self):
        body = json.dumps({**self.metadata, "images": list(self.images.values())}, ensure_ascii=False, indent=2)
        atomic_bytes(self.directory / "run.json", body.encode("utf-8"))

    def set_input(self, source, digest):
        self.metadata.update(input=str(source), input_name=source.name, source_sha256=digest)
        self._save()

    def add_image(self, stage, result):
        filename = result.get("file")
        if not filename:
            return
        # Stage paths and names have already passed publish_thumbnail checks.
        body = (stage / filename).read_bytes()
        digest = hashlib.sha256(body).hexdigest()
        with self._lock:
            if self.images.get(filename, {}).get("sha256") != digest:
                atomic_bytes(self.directory / "thumbnails" / filename, body)
            self.images[filename] = {"file": filename, "sha256": digest,
                                     "row": result.get("row"), "url": result.get("post_url"),
                                     "name": result.get("name")}

    def finish(self, result_root, workbook, code):
        from embed_thumbnails import read_shared
        body = read_shared(workbook)
        atomic_bytes(self.directory / workbook.name, body)
        for name in ("latest.txt", "latest.csv"):
            source = result_root / "reports" / name
            atomic_bytes(self.directory / "reports" / name, source.read_bytes())
        self.metadata.update(status="complete" if code == 0 else "partial", exit_code=code,
                             finished_at=korean_now().isoformat(), workbook=workbook.name,
                             workbook_sha256=hashlib.sha256(body).hexdigest())
        self._save()

    def fail(self, error):
        self.metadata.update(status="failed", finished_at=korean_now().isoformat(),
                             error=str(error), exit_code=130 if isinstance(error, KeyboardInterrupt) else 1)
        diagnostic = "실행이 완료되지 않았습니다.\n" + traceback.format_exc()
        atomic_bytes(self.directory / "reports" / "error.txt", diagnostic.encode("utf-8-sig"))
        self._save()
