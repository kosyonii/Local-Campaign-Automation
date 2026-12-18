"""Download one representative campaign thumbnail per BP workbook row."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from PIL import Image, UnidentifiedImageError

from bp_workbook import BPEntry, load_entries
from bp_naming import naming_for
from thumbnail_sources import PublicClient, candidates_for, platform_for, valid_url


ROOT = Path(__file__).resolve().parent
SUCCESS = {"downloaded", "cached", "existing"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
REPORT_COLUMNS = [
    "row", "name", "end_date", "display_sort", "platform", "channel", "country", "post_url", "status", "file",
    "width", "height", "source", "image_url", "image_origin_url", "sha256", "warnings", "error",
    "thumbdownloader_url",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def entry_key(entry: BPEntry, sheet: str) -> str:
    raw = json.dumps([sheet, entry.row, entry.name, entry.url], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def atomic_json(path: Path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def empty_result(entry: BPEntry) -> dict:
    from urllib.parse import quote

    return {
        "row": entry.row, "name": entry.name, "platform": platform_for(entry.url),
        "end_date": entry.metadata.get("end_date", ""), "display_sort": entry.metadata.get("display_sort", ""),
        "channel": entry.channel, "country": entry.country, "post_url": entry.url,
        "status": "pending", "file": "", "width": "", "height": "", "source": "",
        "image_url": "", "image_origin_url": "", "sha256": "", "warnings": " | ".join(entry.warnings), "error": "",
        "thumbdownloader_url": "https://www.thumbdownloader.com/ko/?u=" + quote(entry.url, safe=""),
    }


def valid_cached(previous: dict, output: Path) -> bool:
    if previous.get("status") not in SUCCESS or not previous.get("file"):
        return False
    target = (output / previous["file"]).resolve()
    if not target.is_relative_to(output.resolve()) or not target.is_file():
        return False
    try:
        if sha256_file(target) != previous.get("sha256"):
            return False
        with Image.open(target) as picture:
            picture.verify()
        with Image.open(target) as picture:
            picture.load()
        return True
    except (OSError, ValueError):
        return False


def image_path(entry: BPEntry, extension: str) -> Path:
    if extension.lower() not in IMAGE_EXTENSIONS:
        raise ValueError(f"Unsupported cached image extension: {extension}")
    return Path(naming_for(entry).stem + extension.lower())


def existing_images(output: Path, stem: str) -> list[Path]:
    return [path for path in output.glob(stem + ".*") if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS]


def reuse_existing(entry: BPEntry, output: Path) -> dict | None:
    spec = naming_for(entry)
    files = existing_images(output, spec.stem)
    if len(files) > 1:
        raise ValueError(f"Multiple images for one campaign: {spec.stem}")
    if not files:
        return None
    path = files[0]
    if not path.resolve().is_relative_to(output.resolve()):
        raise ValueError("Existing image path escapes the output directory")
    try:
        with Image.open(path) as picture:
            picture.verify()
        with Image.open(path) as picture:
            picture.load()
            width, height = picture.size
            expected = {"JPEG": {".jpg", ".jpeg"}, "PNG": {".png"}, "WEBP": {".webp"}, "GIF": {".gif"}}
            if width < 160 or height < 90 or path.suffix.lower() not in expected.get(picture.format, set()):
                return None
    except (OSError, ValueError):
        return None
    result = empty_result(entry)
    if "thumbnail_stem" not in entry.metadata and path.suffix.lower() != ".png":
        from image_formats import png_bytes
        body = png_bytes(path.read_bytes())
        relative = image_path(entry, ".png")
        save_image(output, relative, body, replace_owned=True)
        path = output / relative
    result.update(status="existing", file=path.name, end_date=spec.end_date, display_sort=spec.display_sort,
                  width=width, height=height, sha256=sha256_file(path), source="existing_file")
    return result


def save_image(output: Path, relative: Path, body: bytes, *, replace_owned=False):
    target = output / relative
    if not target.resolve().is_relative_to(output.resolve()):
        raise ValueError("Image path escapes the output directory")
    alternatives = [path for path in existing_images(target.parent, target.stem) if path != target]
    if alternatives and not replace_owned:
        raise FileExistsError(f"Another image already exists for this campaign: {alternatives[0]}")
    if target.exists():
        if target.read_bytes() == body:
            if replace_owned:
                for path in alternatives:
                    path.unlink()
            return
        if not replace_owned:
            raise FileExistsError(f"Refusing to overwrite a different image: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    temporary.write_bytes(body)
    os.replace(temporary, target)
    for path in alternatives:
        path.unlink()


def reuse_cached(entry: BPEntry, previous: dict, cache_root: Path, output: Path) -> dict | None:
    if previous.get("post_url") != entry.url or not valid_cached(previous, cache_root):
        return None
    body = (cache_root / previous["file"]).read_bytes()
    extension = Path(previous["file"]).suffix
    if "thumbnail_stem" not in entry.metadata:
        from image_formats import png_bytes
        body, extension = png_bytes(body), ".png"
    relative = image_path(entry, extension)
    owned = cache_root.resolve() == output.resolve() and Path(previous["file"]).stem == relative.stem
    save_image(output, relative, body, replace_owned=owned)
    result = empty_result(entry)
    for field in ("width", "height", "source", "image_url", "sha256"):
        result[field] = previous[field]
    spec = naming_for(entry)
    result["sha256"] = hashlib.sha256(body).hexdigest()
    result.update(status="cached", file=relative.as_posix(), end_date=spec.end_date, display_sort=spec.display_sort)
    result["image_origin_url"] = previous.get("image_origin_url") or entry.url
    if result["source"] == "x_quoted_post":
        result["warnings"] = " | ".join(filter(None, [
            result["warnings"], f"인용 게시물의 이미지 사용: {result['image_origin_url']}",
        ]))
    return result


def download_entry(entry: BPEntry, output: Path, args) -> dict:
    result = empty_result(entry)
    if entry.metadata.get("input_error"):
        result.update(status="failed", error=entry.metadata["input_error"])
        return result
    try:
        spec = naming_for(entry)
        result.update(end_date=spec.end_date, display_sort=spec.display_sort)
    except ValueError as exc:
        result.update(status="failed", error=str(exc))
        return result
    if not valid_url(entry.url):
        result.update(status="failed", error="Missing or invalid HTTP(S) post_url")
        return result
    errors: list[str] = []
    client = PublicClient(timeout=args.timeout, retries=args.retries)
    try:
        for candidate in candidates_for(entry.url, client, errors, use_fallback=not args.no_thumbdownloader):
            try:
                body, _, _ = client.get(candidate.url, max_bytes=20 * 1024 * 1024, referer=entry.url)
                with Image.open(io.BytesIO(body)) as picture:
                    width, height = picture.size
                    extension = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}.get(picture.format)
                    picture.verify()
                with Image.open(io.BytesIO(body)) as picture:
                    picture.load()
                if not extension or width < candidate.min_width or height < 90:
                    raise ValueError(f"Unsupported or placeholder image: {width}x{height}")
                if getattr(args, "png_only", "thumbnail_stem" not in entry.metadata):
                    from image_formats import png_bytes
                    body = png_bytes(body)
                    extension = ".png"
                relative = image_path(entry, extension)
                previous_file = Path(getattr(args, "_owned_files", {}).get(entry.row, ""))
                owned = getattr(args, "force", False) or (previous_file.parent == relative.parent and previous_file.stem == relative.stem)
                save_image(output, relative, body, replace_owned=owned)
                result.update(
                    status="downloaded", file=relative.as_posix(), width=width, height=height,
                    source=candidate.source, image_url=candidate.url,
                    image_origin_url=candidate.origin_url or entry.url,
                    sha256=hashlib.sha256(body).hexdigest(),
                )
                if candidate.origin_url and candidate.origin_url != entry.url:
                    result["warnings"] = " | ".join(filter(None, [
                        result["warnings"], f"인용 게시물의 이미지 사용: {candidate.origin_url}",
                    ]))
                return result
            except (OSError, ValueError, UnidentifiedImageError) as exc:
                errors.append(f"{candidate.source} image: {exc}")
        result.update(status="failed", error=" | ".join(errors) or "No public post image found")
        return result
    except Exception as exc:
        # One unavailable post must not stop the entire workbook.
        errors.append(f"{type(exc).__name__}: {exc}")
        result.update(status="failed", error=" | ".join(errors))
        return result
    finally:
        client.close()


def write_reports(output: Path, results: list[dict]):
    csv_path = output / "results.csv"
    csv_temp = output / "results.csv.tmp"
    # UTF-8 BOM lets Excel on Korean Windows open the CSV without mojibake.
    with csv_temp.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=REPORT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for result in results:
            writer.writerow({key: result.get(key, "") for key in REPORT_COLUMNS})
    os.replace(csv_temp, csv_path)

    book = Workbook()
    sheet = book.active
    sheet.title = "수집결과"
    sheet.append(REPORT_COLUMNS)
    for result in results:
        sheet.append([result.get(key, "") for key in REPORT_COLUMNS])
        # Keep original text literal even when a campaign name starts with '='.
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
        if result.get("file"):
            file_cell = sheet.cell(sheet.max_row, REPORT_COLUMNS.index("file") + 1)
            file_cell.hyperlink = result["file"]
            file_cell.style = "Hyperlink"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="264653")
    for column in sheet.columns:
        key = column[0].value
        sheet.column_dimensions[column[0].column_letter].width = (
            46 if key in {"name", "post_url", "file", "error", "warnings", "image_url"} else 20
        )
    temporary = output / "results.tmp.xlsx"
    book.save(temporary)
    book.close()
    os.replace(temporary, output / "results.xlsx")
    atomic_json(output / "failed.json", [row for row in results if row["status"] == "failed"])


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="BP Excel campaign thumbnail crawler")
    parser.add_argument("--input", type=Path, default=ROOT / "assets" / "slcc_unpk_bp.xlsx")
    parser.add_argument("--sheet", default="BP_List_최종", help="Spaces and underscores are treated equivalently")
    parser.add_argument("--output", type=Path, default=ROOT / "thumbnails")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--limit", type=int, help="Process only the first N selected rows")
    parser.add_argument("--rows", help="Excel row numbers, e.g. 7,10,13")
    parser.add_argument("--force", action="store_true", help="Download again, ignoring successful cached files")
    parser.add_argument("--no-thumbdownloader", action="store_true", help="Disable browser fallback")
    parser.add_argument("--dry-run", action="store_true", help="Inspect the workbook without network or output files")
    parser.add_argument("--ready-only", action="store_true", help="Select only rows with valid end_date and display_sort")
    parser.add_argument("--cache-from", type=Path, help="Reuse verified images from another output directory")
    parser.add_argument("--offline", action="store_true", help="Use cached images only; never make network requests")
    parser.add_argument("--keep-cache", action="store_true", help="Opt in to manifest and reports; default saves images only")
    args = parser.parse_args(argv)
    if not 1 <= args.workers <= 8 or args.timeout <= 0 or args.retries < 0:
        parser.error("Use workers=1..8, timeout>0, retries>=0")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.offline and args.force:
        parser.error("--offline cannot be combined with --force")
    if args.rows:
        try:
            args.rows = {int(value.strip()) for value in args.rows.split(",")}
            if not args.rows or min(args.rows) < 1:
                raise ValueError
        except ValueError:
            parser.error("--rows must contain positive comma-separated row numbers")
    return args


def run(args) -> int:
    input_path = args.input.resolve()
    original_hash = sha256_file(input_path)
    actual_sheet, entries = load_entries(input_path, args.sheet)
    naming_errors, stems = {}, {}
    for entry in entries:
        try:
            stem = naming_for(entry).stem
        except ValueError as exc:
            naming_errors[entry.row] = str(exc)
            continue
        if stem in stems:
            raise ValueError(f"Duplicate filename {stem}: rows {stems[stem]} and {entry.row}")
        stems[stem] = entry.row
    if args.rows:
        available = {entry.row for entry in entries}
        missing = args.rows - available
        if missing:
            raise ValueError(f"No BP entries at rows: {sorted(missing)}")
        entries = [entry for entry in entries if entry.row in args.rows]
    if args.ready_only:
        excluded = [entry.row for entry in entries if entry.row in naming_errors]
        entries = [entry for entry in entries if entry.row not in naming_errors]
        print(f"Excluded rows needing naming values: {len(excluded)}", flush=True)
    if args.limit:
        entries = entries[:args.limit]
    selected_errors = {entry.row: naming_errors[entry.row] for entry in entries if entry.row in naming_errors}
    if not entries:
        raise ValueError("No rows have usable naming values; fill end_date/display_sort or prepare a review workbook")
    if selected_errors and not args.dry_run:
        details = "; ".join(f"row {row}: {error}" for row, error in list(selected_errors.items())[:5])
        raise ValueError(f"Naming values required ({len(selected_errors)} rows): {details}. Use prepare_naming.py, then --input its review workbook and --ready-only")
    print(f"Sheet: {actual_sheet} | BP entries: {len(entries)}", flush=True)
    print("Platforms: " + json.dumps(dict(Counter(platform_for(entry.url) for entry in entries)), ensure_ascii=False), flush=True)
    for entry in entries:
        for warning in entry.warnings:
            print(f"WARNING row {entry.row}: {warning}", flush=True)
    if args.dry_run:
        for entry in entries:
            name = naming_errors.get(entry.row) or naming_for(entry).stem
            print(f"{entry.row:04d} | {entry.name.replace(chr(10), ' ')} | {name} | {entry.url}")
        if sha256_file(input_path) != original_hash:
            raise RuntimeError("Source workbook changed during inspection")
        print(f"Source workbook unchanged: {original_hash}")
        return 2 if selected_errors else 0

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        if len(existing_images(output, naming_for(entry).stem)) > 1:
            raise ValueError(f"Multiple images for one campaign: {naming_for(entry).stem}")
    manifest_path = output / "manifest.json"
    manifest = {"schema_version": 1, "entries": {}}
    if args.keep_cache and manifest_path.exists():
        # Do not silently discard a corrupted resume file.
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("schema_version") != 1 or not isinstance(manifest.get("entries"), dict):
            raise ValueError("Unsupported manifest.json format; choose another --output directory")
    manifest.update(input=str(input_path), sheet=actual_sheet, workbook_sha256=original_hash)
    external_cache = {}
    if args.cache_from:
        external_path = args.cache_from.resolve() / "manifest.json"
        external_manifest = json.loads(external_path.read_text(encoding="utf-8"))
        if external_manifest.get("schema_version") != 1 or not isinstance(external_manifest.get("entries"), dict):
            raise ValueError("Unsupported --cache-from manifest format")
        external_cache = external_manifest["entries"]
    results: dict[int, dict] = {}
    pending = []
    args._owned_files = {}
    for entry in entries:
        key = entry_key(entry, actual_sheet)
        previous = manifest["entries"].get(key, {})
        if previous.get("post_url") == entry.url:
            args._owned_files[entry.row] = previous.get("file", "")
        result = None
        if not args.force:
            result = reuse_cached(entry, previous, output, output)
            if result is None and args.cache_from:
                result = reuse_cached(entry, external_cache.get(key, {}), args.cache_from.resolve(), output)
            if result is None and not args.keep_cache:
                result = reuse_existing(entry, output)
                if result is None:
                    broken = existing_images(output, naming_for(entry).stem)
                    if len(broken) == 1:
                        args._owned_files[entry.row] = broken[0].name
        if result:
            results[entry.row] = result
            manifest["entries"][key] = result
            print(f"[{len(results)}/{len(entries)}] {result['status']} row {entry.row}: {entry.name.replace(chr(10), ' ')}", flush=True)
        else:
            if args.offline:
                result = empty_result(entry)
                result.update(status="failed", error="No verified cached image is available in offline mode")
                results[entry.row] = result
                manifest["entries"][key] = result
            else:
                pending.append(entry)
    try:
        if args.keep_cache:
            atomic_json(manifest_path, manifest)
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {executor.submit(download_entry, entry, output, args): entry for entry in pending}
            for future in as_completed(futures):
                entry = futures[future]
                result = future.result()
                results[entry.row] = result
                manifest["entries"][entry_key(entry, actual_sheet)] = result
                manifest["updated_at"] = datetime.now().astimezone().isoformat()
                if args.keep_cache:
                    atomic_json(manifest_path, manifest)
                print(f"[{len(results)}/{len(entries)}] {result['status']} row {entry.row}: {entry.name.replace(chr(10), ' ')} ({result['source'] or 'no image'})", flush=True)
    finally:
        ordered = [results.get(entry.row, empty_result(entry)) for entry in entries]
        if args.keep_cache:
            write_reports(output, ordered)
        if sha256_file(input_path) != original_hash:
            raise RuntimeError("Source workbook changed during execution")
    counts = Counter(result["status"] for result in ordered)
    print("Result: " + json.dumps(dict(counts), ensure_ascii=False), flush=True)
    print(f"Images: {output}", flush=True)
    if args.keep_cache:
        print(f"Report: {output / 'results.xlsx'}", flush=True)
    print(f"Source workbook unchanged: {original_hash}", flush=True)
    return 2 if counts["failed"] or counts["pending"] else 0


def main():
    # Console settings affect display only; all files use explicit Unicode encodings.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        return run(parse_args())
    except KeyboardInterrupt:
        print("Interrupted. Completed files are kept; run again to resume.", file=sys.stderr)
        return 130
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
