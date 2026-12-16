"""단계 폴더 단위로 결과와 중간 저장을 올리고 내려받는다."""

from __future__ import annotations

import os
import shutil
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from google.cloud import storage

from .pipeline_run_paths import PipelineRunPaths
from .pipeline_service import build_expected_run_artifacts

STAGE_DIRS = {
    "sprinklr_export_excel.py": "1_sprinklr",
    "raw_to_processed.py": "2_raw",
    "consumer_reaction_url.py": "3_reaction",
    "media_extractor.py": "4_media",
    "llm_analysis_pipeline.py": "5_llm",
    "thumbnail_inserter.py": "6_thumbnail",
}
# 단계의 결과 파일. 마지막 항목이 없으면 그 단계는 끝난 것이 아니다.
STAGE_ARTIFACTS = {
    "sprinklr_export_excel.py": ("raw_excel",),
    "raw_to_processed.py": ("formatted_excel",),
    "consumer_reaction_url.py": ("formatted_excel",),
    "media_extractor.py": ("media_result_excel",),
    "llm_analysis_pipeline.py": ("llm_log_excel", "llm_completed_excel"),
    "thumbnail_inserter.py": ("thumbnail_excel",),
}
CHECKPOINT_NAME = "checkpoint.tar"
# 발송할 최종 엑셀은 5_llm/이 아니라 여기에 차수 번호를 붙여 저장한다.
REPORT_DIR = "report"
MEDIA_PREFIX = "media/"


def upload_outputs(
    bucket: storage.Bucket, run_path: str, module: str, run_paths: PipelineRunPaths
) -> list[str]:
    artifacts = build_expected_run_artifacts(run_paths)
    keys = STAGE_ARTIFACTS[module]
    if not artifacts[keys[-1]].is_file():
        raise FileNotFoundError(artifacts[keys[-1]])
    stage_dir = STAGE_DIRS[module]
    uploads = []
    for key in keys:
        path = artifacts[key]
        if not path.is_file():
            continue
        if key == "llm_completed_excel":
            name = f"{REPORT_DIR}/{path.stem}_{run_paths.run_number:02d}{path.suffix}"
        elif key == "thumbnail_excel":
            # 받는 파일 이름이 이미지 없는 결과와 같도록 LLM 결과의 이름을 쓴다.
            report = artifacts["llm_completed_excel"]
            name = f"{stage_dir}/{report.stem}_{run_paths.run_number:02d}{report.suffix}"
        else:
            name = f"{stage_dir}/{path.name}"
        uploads.append((name, path))
    if module == "media_extractor.py":
        uploads += [
            (f"{stage_dir}/{MEDIA_PREFIX}{path.relative_to(run_paths.media_dir).as_posix()}", path)
            for path in sorted(run_paths.media_dir.rglob("*"))
            if path.is_file()
        ]
    for name, path in uploads:
        # 죽은 시도가 남긴 객체는 덮어쓴다.
        bucket.blob(f"{run_path}/{name}").upload_from_filename(path)
    return [name for name, _ in uploads]


def restore_outputs(
    bucket: storage.Bucket, run_path: str, stages: dict, run_paths: PipelineRunPaths
) -> None:
    run_paths.output_dir.mkdir(parents=True, exist_ok=True)
    run_paths.media_dir.mkdir(parents=True, exist_ok=True)
    media_root = run_paths.media_dir.resolve()
    # 단계 순서대로 받아야 댓글 단계의 정리 엑셀이 정리 단계 것을 덮는다.
    for module in STAGE_DIRS:
        stage = stages.get(module)
        if stage is None or stage["state"] != "done":
            continue
        for name in stage["files"]:
            directory, relative = name.split("/", 1)
            if directory == REPORT_DIR:
                file = Path(relative)
                relative = file.stem.removesuffix(f"_{run_paths.run_number:02d}") + file.suffix
            if relative.startswith(MEDIA_PREFIX):
                target = (media_root / relative.removeprefix(MEDIA_PREFIX)).resolve()
                if not target.is_relative_to(media_root):
                    raise ValueError(f"Invalid media file in run status: {name}")
            else:
                target = run_paths.output_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            bucket.blob(f"{run_path}/{name}").download_to_filename(target)


def upload_checkpoint(prefix: str, paths: tuple[Path, ...]) -> None:
    bucket = storage.Client().bucket(os.environ["CAMPAIGN_RESULT_BUCKET"])
    with TemporaryDirectory() as scratch:
        archive_path = Path(scratch) / CHECKPOINT_NAME
        with tarfile.open(archive_path, "w") as archive:
            for path in paths:
                archive.add(path, arcname=path.name)
        # 객체 하나를 통째로 바꾸므로 저장 도중 죽어도 이전 중간 저장이 남는다.
        bucket.blob(f"{prefix}/{CHECKPOINT_NAME}").upload_from_filename(archive_path)


def restore_checkpoint(
    bucket: storage.Bucket, run_path: str, module: str, run_paths: PipelineRunPaths
) -> bool:
    blob = bucket.blob(f"{run_path}/{STAGE_DIRS[module]}/{CHECKPOINT_NAME}")
    if not blob.exists():
        return False
    with TemporaryDirectory() as scratch:
        archive_path = Path(scratch) / CHECKPOINT_NAME
        blob.download_to_filename(archive_path)
        extracted = Path(scratch) / "files"
        try:
            with tarfile.open(archive_path) as archive:
                archive.extractall(extracted, filter="data")
        except (tarfile.TarError, OSError) as exc:
            print(
                f"[CHECKPOINT] 중간 저장을 읽지 못해 처음부터 시작합니다 ({module}): "
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )
            return False
        run_paths.output_dir.mkdir(parents=True, exist_ok=True)
        run_paths.media_dir.parent.mkdir(parents=True, exist_ok=True)
        partial_name = f".{run_paths.media_dir.name}.partial"
        for item in extracted.iterdir():
            parent = (
                run_paths.media_dir.parent
                if item.name.startswith(partial_name)
                else run_paths.output_dir
            )
            destination = parent / item.name
            if destination.is_dir():
                shutil.rmtree(destination)
            shutil.move(item, destination)
    return True
