"""BP·로컬 캠페인 입력을 보존하고 이미지를 채운 결과 엑셀을 만드는 공통 실행기."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import traceback

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent


@contextmanager
def single_run(root: Path):
    """An OS lock releases automatically even after a crash."""
    path = root / ".pipeline.lock"
    with path.open("a+b") as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("이미 실행 중입니다. 먼저 열린 실행 창이 끝날 때까지 기다리세요.") from error
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)
    # Keeping the tiny lock file avoids a race with an immediately following run.


def run(args, root: Path = ROOT) -> int:
    from run_archive import RunArchive
    profile = getattr(args, "type", None)
    archive = RunArchive(root / "output" / profile, profile) if profile and not args.check else None
    try:
        return _run_current(args, root, archive)
    except BaseException as error:
        if archive is not None:
            try:
                archive.fail(error)
            except OSError as archive_error:
                print(f"실행 이력 기록 실패: {archive_error}", file=sys.stderr, flush=True)
        raise


def _run_current(args, root: Path, archive=None) -> int:
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from types import SimpleNamespace

    from bp_naming import naming_for
    from embed_thumbnails import apply_pipeline_workbook, read_shared
    from pipeline_support import (GENERATED_IMAGE, discover_input, ensure_replaceable, failure_guidance, plan_workbook,
                                  read_provenance, trusted_image, verify_image, write_reports)
    from thumbnail_crawler import download_entry
    from persistent_images import DownloadStore, publish_thumbnail
    from image_formats import normalize_png

    profile = getattr(args, "type", None)
    local = profile == "local"
    result_root = root / "output" / profile if profile else root
    if profile:
        input_dir = root / "assets" / profile / "input"
        candidates = sorted(p for p in input_dir.glob("*.xlsx") if p.is_file() and not p.name.startswith(("~$", ".")))
        if args.input:
            source = discover_input(root, args.input)
        elif len(candidates) == 1:
            source = candidates[0].resolve()
        else:
            names = ", ".join(p.name for p in candidates) or "없음"
            raise ValueError(f"{input_dir} 폴더에 입력 엑셀을 하나만 두세요. 현재: {names}. 여러 개 중 하나를 처리하려면 --input으로 지정하세요.")
    else:
        source = discover_input(root, args.input)
    print(f"[1/4] 입력 확인: {source.name}", flush=True)
    completed = ((result_root / (source.stem + "_이미지완료.xlsx" if local else "slcc_with_thumbnails.xlsx"))
                 if profile else root / "output" / "slcc_with_thumbnails.xlsx")
    if source.resolve() == completed.resolve():
        raise ValueError("입력과 결과 파일을 같게 지정할 수 없습니다. 입력 엑셀은 assets에 두세요.")
    if not args.check and completed.exists():
        ensure_replaceable(completed)
    original = read_shared(source)
    source_hash = hashlib.sha256(original).hexdigest()
    if archive is not None:
        archive.set_input(source, source_hash)
    previous_hash = None
    output = result_root / "thumbnails"
    manual = root / "assets" / profile / "manual" if profile else root / "manual"
    with tempfile.TemporaryDirectory(prefix=".bp_run_", dir=root) as working:
        working = Path(working).resolve()
        if working.parent != root.resolve():
            raise ValueError("임시 폴더의 위치가 올바르지 않습니다.")
        snapshot = working / "input.xlsx"
        snapshot.write_bytes(original)
        previous = None
        if completed.exists():
            previous = working / "previous.xlsx"
            prior_bytes = read_shared(completed)
            previous.write_bytes(prior_bytes)
            previous_hash = hashlib.sha256(prior_bytes).hexdigest()
        if local:
            from campaign_profiles import local_plan
            plan = local_plan(snapshot, args.sheet)
        else:
            plan = plan_workbook(snapshot, args.sheet or "BP_List_최종", previous=previous)
        entries = plan["entries"]
        provenance_source = previous or snapshot
        if previous and not local:
            from bp_workbook import load_entries
            previous_sheet, _ = load_entries(previous, args.sheet or "BP_List_최종")
        else:
            previous_sheet = plan["sheet"]
        if local and previous:
            import openpyxl
            prior_book = openpyxl.load_workbook(previous, read_only=True)
            try:
                has_previous_sheet = previous_sheet in prior_book.sheetnames
            finally:
                prior_book.close()
            provenance = read_provenance(provenance_source, previous_sheet) if has_previous_sheet else {}
        else:
            provenance = read_provenance(provenance_source, previous_sheet)
        print(f"캠페인 {len(entries)}개 / 새 정렬번호 {plan['assigned_count']}개", flush=True)
        input_errors = [e for e in entries if e.metadata.get("input_error")]
        for entry in input_errors:
            print(f"  {entry.row}행 확인 필요: {entry.metadata['input_error']}", flush=True)
        if args.check:
            print("입력 확인 완료. 이미지 수집과 엑셀 변경은 하지 않았습니다.", flush=True)
            return 2 if input_errors else 0
        output.mkdir(parents=True, exist_ok=True)
        manual.mkdir(parents=True, exist_ok=True)
        completed.parent.mkdir(parents=True, exist_ok=True)
        stage = working / "images"
        stage.mkdir()
        store = DownloadStore(result_root / "image_cache")

        def publish(result):
            publish_thumbnail(stage, output, result)
            if archive is not None:
                archive.add_image(stage, result)

        def restore_image(entry):
            cached = store.restore(entry, stage)
            existing = cached or trusted_image(entry, provenance, provenance_source, output, stage)
            if existing and not local:
                converted = normalize_png(stage, existing)
                if cached and (converted["file"] != existing["file"] or converted["sha256"] != existing["sha256"]):
                    store.save(entry, stage, {**converted, "status": "downloaded"})
                return converted
            return existing

        results = {}
        pending = []
        fallbacks = {}
        for entry in entries:
            if entry.metadata.get("input_error"):
                results[entry.row] = {"row": entry.row, "name": entry.name, "post_url": entry.url,
                                      "status": "failed", "file": "", "error": entry.metadata["input_error"]}
                continue
            if entry.metadata.get("preserve_image"):
                results[entry.row] = {"row": entry.row, "name": entry.name, "post_url": entry.url,
                                      "status": "preserved", "file": "", "error": ""}
                continue
            spec = naming_for(entry)
            provided = [p for p in manual.glob(spec.stem + ".*") if p.is_file()]
            if len(provided) > 1:
                raise ValueError(f"manual 폴더의 {spec.stem} 이미지는 하나만 남기세요.")
            if provided:
                try:
                    digest, width, height = verify_image(provided[0])
                except (OSError, ValueError) as error:
                    raise ValueError(f"{entry.row}행 직접 제공 이미지({provided[0].name})를 확인하세요: {error}") from error
                target = stage / (spec.stem + provided[0].suffix.lower())
                target.write_bytes(provided[0].read_bytes())
                results[entry.row] = {"row": entry.row, "name": entry.name, "post_url": entry.url,
                                      "status": "manual", "file": target.name, "sha256": digest,
                                      "width": width, "height": height, "source": "manual", "error": ""}
                if not local:
                    results[entry.row] = normalize_png(stage, results[entry.row])
                publish(results[entry.row])
                continue
            existing = restore_image(entry)
            if existing and not args.force:
                results[entry.row] = existing
                publish(existing)
            elif args.offline:
                results[entry.row] = {"row": entry.row, "name": entry.name, "post_url": entry.url,
                                      "status": "failed", "file": "", "error": "오프라인 모드: 검증된 기존 이미지가 없습니다."}
            else:
                if existing:
                    fallbacks[entry.row] = existing
                pending.append(entry)
        print(f"[2/4] 이미지 준비: 기존/직접 제공 {len(results) - sum(r['status']=='failed' for r in results.values())}개, 수집 {len(pending)}개", flush=True)
        options = SimpleNamespace(timeout=15, retries=1, no_thumbdownloader=False, force=True, png_only=not local)

        def download_and_keep(entry):
            result = download_entry(entry, stage, options)
            if result.get("file"):
                try:
                    if not local:
                        result = normalize_png(stage, result)
                    verify_image(stage / result["file"])
                except (OSError, ValueError) as error:
                    result.update(status="failed", file="", error=str(error))
                else:
                    # Persist in the worker before returning: Excel failures or
                    # interruption of the main loop must not discard downloads.
                    store.save(entry, stage, result)
                    publish(result)
            return result

        groups = {}
        for entry in pending:
            key = entry.url if local and entry.url else str(entry.row)
            groups.setdefault(key, []).append(entry)
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(download_and_keep, group[0]): group for group in groups.values()}
            for future in as_completed(futures):
                group = futures[future]
                entry = group[0]
                result = future.result()
                if result.get("file"):
                    try:
                        verify_image(stage / result["file"])
                    except (OSError, ValueError) as error:
                        result.update(status="failed", file="", error=str(error))
                if result["status"] == "failed" and entry.row in fallbacks:
                    result = {**fallbacks[entry.row], "status": "kept", "error": result["error"]}
                    # A successful download of an unsupported format may have replaced
                    # the stage file; restore the trusted original before embedding.
                    restore_image(entry)
                results[entry.row] = result
                publish(result)
                for duplicate in group[1:]:
                    copied = {**result, "row": duplicate.row, "name": duplicate.name}
                    if not result.get("file") and duplicate.row in fallbacks:
                        copied = {**fallbacks[duplicate.row], "status": "kept", "error": result["error"]}
                        restore_image(duplicate)
                    if result.get("file"):
                        target = stage / (naming_for(duplicate).stem + Path(result["file"]).suffix)
                        shutil.copyfile(stage / result["file"], target)
                        copied["file"] = target.name
                    results[duplicate.row] = copied
                    publish(copied)
                label = "완료" if result.get("file") else "확인 필요"
                print(f"  [{len(results)}/{len(entries)}] {entry.row}행 {label}: {entry.name.replace(chr(10), ' ')}", flush=True)
        ordered = [results[e.row] for e in entries]
        images = []
        for entry, result in zip(entries, ordered):
            spec = naming_for(entry)
            result["expected_file"] = spec.stem + (".jpg 또는 .png" if local else ".png")
            if result.get("file"):
                images.append({"row": entry.row, "path": stage / result["file"], "name": entry.name,
                               "url": entry.url, "stem": spec.stem})
        if hashlib.sha256(read_shared(source)).hexdigest() != source_hash:
            raise ValueError("실행 중 원본 엑셀이 바뀌었습니다. 엑셀을 저장하고 닫은 뒤 다시 실행하세요.")
        current_result_hash = hashlib.sha256(read_shared(completed)).hexdigest() if completed.exists() else None
        if current_result_hash != previous_hash:
            raise ValueError("실행 중 결과 엑셀이 바뀌었습니다. 결과 파일을 닫고 다시 실행하세요.")
        print(f"[3/4] 결과 엑셀에 이미지 {len(images)}개를 넣고 한글·수식·링크를 검증합니다. 입력 원본은 보존합니다.", flush=True)
        update = apply_pipeline_workbook(
            source, plan["sheet"], images, plan["sort_updates"],
            header_row=plan["header_row"], sort_column=plan["sort_column"],
            expected_source_hash=source_hash,
            output_path=completed,
            **({"thumbnail_column": plan["thumbnail_column"]} if local else {}),
        )
        # Images are already durable from phase 2; only clean obsolete visible
        # names after Excel succeeds. URL-verified downloads remain reusable.
        success_names = {image["path"].name for image in images}
        # Remove only generated names associated with a known previous/current campaign.
        owned_stems = set(provenance) | {naming_for(e).stem for e in entries}
        for path in output.iterdir():
            if (path.is_file() and not path.is_symlink() and GENERATED_IMAGE.fullmatch(path.name)
                    and path.stem in owned_stems and path.name not in success_names):
                path.unlink()
        issues = [row for row in ordered if row.get("error")]
        preserved_count = sum(row.get("status") == "preserved" for row in ordered)
        lines = [f"실행 시각: {datetime.now().astimezone():%Y-%m-%d %H:%M:%S}",
                 f"입력 엑셀(보존): {source}", f"결과 엑셀: {completed}", f"총 {len(entries)}개 / 이미지 {len(images)}개 / 확인 필요 {len(issues)}개",
                 f"엑셀 반영: {'변경 및 검증 완료' if update['changed'] else '이미 최신 상태 · 검증 완료'}",
                 f"처리 유형: {profile or 'bp'}", f"이미지 폴더: {output}", f"직접 제공 이미지 폴더: {manual}"]
        lines.append(f"수집 이미지 재사용 기록: {store.directory}")
        if archive is not None:
            lines.append(f"이번 실행 보관: {archive.directory}")
        if local:
            lines.append(f"입력의 기존 이미지/셀 유지: {preserved_count}개")
        if update.get("backup"):
            lines.append(f"이전 결과 백업: {update['backup']}")
        lines.append(f"결과 엑셀 크기: {completed.stat().st_size / 1_000_000:.1f} MB")
        if completed.stat().st_size > 100_000_000:
            lines.append("웹 열기 확인 필요: 결과가 100 MB를 초과했습니다. SharePoint 웹 Excel의 파일 크기 제한에 걸릴 수 있습니다.")
        for row in issues:
            reason, action = failure_guidance(row["error"])
            lines.extend([f"\n{row['row']}행 {row['name']}: {reason}", f"  {action}", f"  직접 제공할 파일명: {row['expected_file']}"])
        lines.extend(["", "다음 실행: run.bat을 다시 실행하세요.",
                      "파일 생성에 데스크톱 Excel은 필요하지 않습니다. 결과는 웹 Excel에서 열어 확인할 수 있습니다.",
                      "인터넷·공개 게시물이 필요합니다. 로그인/CAPTCHA는 자동 통과하지 않습니다."])
        write_reports(result_root, ordered, "\n".join(lines))
        (result_root / "reports" / "latest_error.txt").unlink(missing_ok=True)
        code = 2 if issues else 0
        if archive is not None:
            archive.finish(result_root, completed, code)
            print(f"날짜별 실행 결과: {archive.directory}", flush=True)
        print(f"[4/4] 완료: {len(images)}/{len(entries)}개 이미지 / 확인 필요 {len(issues)}개", flush=True)
        if preserved_count:
            print(f"입력의 기존 이미지/셀 유지: {preserved_count}개", flush=True)
        print(f"결과 엑셀: {completed}\n입력 원본 보존: {source}\n이미지: {output}\n실행 결과: {result_root / 'reports' / 'latest.txt'}", flush=True)
        return code


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog="일반 사용: run.bat 더블클릭 또는 .\\run.bat")
    parser.add_argument("--type", choices=("bp", "local"), help="처리 유형: bp 또는 local")
    parser.add_argument("--input", type=Path, help="다른 입력 엑셀 경로(기본: assets/유형/input 안의 엑셀 1개)")
    parser.add_argument("--sheet", help="대상 시트 이름(로컬은 양식으로 자동 탐색)")
    parser.add_argument("--check", action="store_true", help="입력값만 확인하고 수집·엑셀 변경 생략")
    parser.add_argument("--force", action="store_true", help="공개 이미지를 다시 수집(기존 번호 유지)")
    parser.add_argument("--offline", action="store_true", help="인터넷 없이 검증된 기존/직접 제공 이미지만 사용")
    parser.add_argument("--workers", type=int, default=3, choices=range(1, 9), help="동시 수집 개수(기본 3)")
    args = parser.parse_args(argv)
    if args.offline and args.force:
        parser.error("--offline과 --force는 함께 사용할 수 없습니다.")
    return args


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = parse_args(argv)
    if args.type is None:
        if sys.stdin.isatty():
            print("처리 유형: 1. BP / 2. 로컬 캠페인", flush=True)
            choice = input("번호 입력 [1]: ").strip()
            if choice not in {"", "1", "2"}:
                print("1 또는 2를 입력하세요.", file=sys.stderr)
                return 1
            args.type = "local" if choice == "2" else "bp"
        else:
            args.type = "bp"
    report_root = ROOT / "output" / args.type
    report_root.mkdir(parents=True, exist_ok=True)
    acquired = False
    diagnostic = ""
    try:
        with single_run(ROOT):
            acquired = True
            return run(args)
    except KeyboardInterrupt:
        message = "사용자가 실행을 중단했습니다. run.bat을 다시 실행하면 됩니다."
        code = 130
    except Exception as error:
        diagnostic = traceback.format_exc()
        if isinstance(error, PermissionError):
            message = "파일을 저장할 수 없습니다. 결과 엑셀·파일 미리보기·reports 결과표를 닫고 폴더 쓰기 권한을 확인한 뒤 다시 실행하세요.\n" + str(error)
        else:
            message = str(error)
        code = 1
    print("\n작업 중단: " + message, file=sys.stderr, flush=True)
    print("원인 해결 후 run.bat을 다시 실행하세요. 안내: README.md", file=sys.stderr, flush=True)
    try:
        from pipeline_support import write_reports
        if acquired and not args.check:
            write_reports(report_root, [], "실행이 완료되지 않았습니다.\n" + message + "\n문제를 수정하고 run.bat을 다시 실행하세요.")
            if diagnostic:
                (report_root / "reports" / "latest_error.txt").write_text(
                    f"실행 시각: {datetime.now().astimezone():%Y-%m-%d %H:%M:%S}\n{message}\n\n{diagnostic}",
                    encoding="utf-8-sig",
                )
    except Exception:
        pass
    return code


if __name__ == "__main__":
    raise SystemExit(main())
