import json
import os
import re
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from google.cloud import storage

from .checkpoint_utils import checkpoint_json_path
from .pipeline_run_paths import MEDIA_ROOT, PipelineRunPaths
from .pipeline_service import build_expected_run_artifacts
from .settings import load_config_section

STAGE_EXCEL_ARTIFACTS = {
    "sprinklr_export_excel.py": ("raw_excel",),
    "raw_to_processed.py": ("formatted_excel",),
    "consumer_reaction_url.py": ("formatted_excel",),
    "media_extractor.py": ("media_result_excel",),
    "llm_analysis_pipeline.py": ("llm_log_excel", "llm_completed_excel"),
}

RESUME_STAGES = {
    "sprinklr": "sprinklr_export_excel.py",
    "raw": "raw_to_processed.py",
    "reaction": "consumer_reaction_url.py",
    "media": "media_extractor.py",
    "llm": "llm_analysis_pipeline.py",
}

RESUME_STAGE_INPUTS = {
    "raw_to_processed.py": "raw_excel",
    "consumer_reaction_url.py": "formatted_excel",
    "media_extractor.py": "raw_excel",
}


def artifact_settings() -> tuple[bool, bool]:
    artifacts = load_config_section("cloud").get("artifacts")
    if not isinstance(artifacts, dict):
        raise ValueError("cloud.artifacts must be a mapping")
    checkpoints = artifacts.get("checkpoints")
    stage_excels = artifacts.get("stage_excels")
    if not isinstance(checkpoints, bool) or not isinstance(stage_excels, bool):
        raise ValueError("cloud.artifacts.checkpoints and stage_excels must be booleans")
    return checkpoints, stage_excels


def upload_checkpoints(prefix: str, paths: tuple[Path, ...]) -> None:
    bucket = storage.Client().bucket(os.environ["CAMPAIGN_RESULT_BUCKET"])
    for path in paths:
        if path.is_file():
            bucket.blob(f"{prefix}/{path.name}").upload_from_filename(path)
    if len(paths) > 1:
        with TemporaryDirectory() as scratch:
            archive_path = Path(scratch) / "checkpoint.tar"
            with tarfile.open(archive_path, "w") as archive:
                for path in paths:
                    archive.add(path, arcname=path.name)
            bucket.blob(f"{prefix}/{paths[0].name}.tar").upload_from_filename(archive_path)


def stage_input_path(module_name: str, run_paths: PipelineRunPaths) -> Path | None:
    key = RESUME_STAGE_INPUTS.get(module_name)
    return build_expected_run_artifacts(run_paths)[key] if key else None


def upload_stage_input(bucket: storage.Bucket, state_path: str, path: Path) -> None:
    name = f"{state_path}/stage-inputs/{path.name}"
    bucket.blob(name).upload_from_filename(path, if_generation_match=0)
    bucket.blob(f"{name}.json").upload_from_string(
        json.dumps({"mtime_ns": path.stat().st_mtime_ns}),
        content_type="application/json",
        if_generation_match=0,
    )


def restore_stage_inputs(
    bucket: storage.Bucket,
    source_path: str,
    module: str,
    input_date: str,
    output_dir: Path,
    allow_missing_llm_checkpoint: bool = False,
) -> PipelineRunPaths:
    run_paths = PipelineRunPaths(input_date, 1, output_dir, MEDIA_ROOT / input_date)
    if module == RESUME_STAGES["llm"]:
        return restore_llm_inputs(
            bucket, source_path, input_date, output_dir, allow_missing_llm_checkpoint
        )

    source = stage_input_path(module, run_paths)
    if source is not None:
        name = f"{source_path}/stage-inputs/{source.name}"
        metadata = json.loads(bucket.blob(f"{name}.json").download_as_text())
        bucket.blob(name).download_to_filename(source)
        os.utime(source, ns=(source.stat().st_atime_ns, metadata["mtime_ns"]))

    artifacts = build_expected_run_artifacts(run_paths)
    raw = artifacts["raw_excel"]
    formatted = artifacts["formatted_excel"]
    if module == RESUME_STAGES["sprinklr"]:
        checkpoint = checkpoint_json_path(raw, "sprinklr")
        companions = {f".{raw.stem}.checkpoint.xlsx", ".sprinklr_response_samples.partial"}
    elif module == RESUME_STAGES["raw"]:
        checkpoint = formatted.with_name(f".{formatted.stem}.checkpoint.json")
        companions = {f".{formatted.stem}.checkpoint.xlsx"}
    elif module == RESUME_STAGES["reaction"]:
        checkpoint = formatted.with_name(f".{formatted.stem}.reaction_checkpoint.json")
        companions = {f".{formatted.stem}.reaction_checkpoint.xlsx"}
    else:
        checkpoint = checkpoint_json_path(artifacts["media_result_excel"], "media")
        companions = set()

    with TemporaryDirectory() as scratch:
        archive_path = Path(scratch) / "checkpoint.tar"
        blob = bucket.blob(f"{source_path}/checkpoints/{checkpoint.name}.tar")
        blob.download_to_filename(archive_path)
        with tarfile.open(archive_path) as archive:
            members = archive.getmembers()
            roots = {member.name.split("/", 1)[0] for member in members}
            media_partial = None
            if module == RESUME_STAGES["media"]:
                partial_pattern = rf"\.{input_date}(?:_([1-9][0-9]*)차)?\.partial"
                media_roots = [name for name in roots if re.fullmatch(partial_pattern, name)]
                if len(media_roots) != 1:
                    raise ValueError("Expected one partial media directory in checkpoint")
                media_partial = media_roots[0]
                companions.add(media_partial)
                media_dir = MEDIA_ROOT / media_partial[1:-len(".partial")]
                match = re.fullmatch(partial_pattern, media_partial)
                run_number = int(match.group(1) or 1)
                run_paths = PipelineRunPaths(input_date, run_number, output_dir.with_name(media_dir.name), media_dir)

            if roots != {checkpoint.name, *companions}:
                raise ValueError("Checkpoint archive has missing or unexpected files")
            for member in members:
                if not (member.isfile() or member.isdir()):
                    raise ValueError(f"Unsupported checkpoint entry: {member.name}")
            archive.extractall(output_dir, filter="data")
            if media_partial is not None:
                MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
                destination = MEDIA_ROOT / media_partial
                if destination.exists():
                    raise FileExistsError(destination)
                (output_dir / media_partial).rename(destination)
                run_paths.media_dir.mkdir(exist_ok=False)
                if output_dir != run_paths.output_dir:
                    output_dir.rename(run_paths.output_dir)
    return run_paths


def upload_stage_excels(
    bucket: storage.Bucket, state_path: str, module_name: str, run_paths: PipelineRunPaths,
    *, require_output: bool = False,
) -> list[str]:
    artifacts = build_expected_run_artifacts(run_paths)
    stage = Path(module_name).stem
    keys = STAGE_EXCEL_ARTIFACTS[module_name]
    if require_output and not artifacts[keys[-1]].is_file():
        raise FileNotFoundError(artifacts[keys[-1]])
    uploaded = []
    for key in keys:
        path = artifacts[key]
        if path.is_file():
            name = f"{state_path}/stages/{stage}/{path.name}"
            blob = bucket.blob(name)
            blob.upload_from_filename(path, if_generation_match=0)
            uploaded.append(name)
    return uploaded


def upload_llm_inputs(
    bucket: storage.Bucket, state_path: str, module_name: str, run_paths: PipelineRunPaths
) -> None:
    prefix = f"{state_path}/llm-inputs"
    artifacts = build_expected_run_artifacts(run_paths)
    if module_name == "consumer_reaction_url.py":
        target = artifacts["formatted_excel"]
        bucket.blob(f"{prefix}/{target.name}").upload_from_filename(target, if_generation_match=0)
    elif module_name == "media_extractor.py":
        source = artifacts["media_result_excel"]
        bucket.blob(f"{prefix}/{source.name}").upload_from_filename(source, if_generation_match=0)
        media_files = [
            path.relative_to(run_paths.media_dir).as_posix()
            for path in sorted(run_paths.media_dir.rglob("*"))
            if path.is_file()
        ]
        for name in media_files:
            bucket.blob(f"{prefix}/media/{name}").upload_from_filename(
                run_paths.media_dir / name, if_generation_match=0
            )
        bucket.blob(f"{prefix}/media.json").upload_from_string(
            json.dumps({
                "media_dir": run_paths.media_dir.name,
                "files": media_files,
                "input_mtime_ns": source.stat().st_mtime_ns,
            }),
            content_type="application/json",
            if_generation_match=0,
        )


def restore_llm_inputs(
    bucket: storage.Bucket,
    source_path: str,
    input_date: str,
    output_dir: Path,
    allow_missing_checkpoint: bool = False,
) -> PipelineRunPaths:
    prefix = f"{source_path}/llm-inputs"
    manifest = json.loads(bucket.blob(f"{prefix}/media.json").download_as_text())
    media_dir = MEDIA_ROOT / manifest["media_dir"]
    if media_dir.resolve().parent != MEDIA_ROOT.resolve():
        raise ValueError("Invalid media directory in Cloud LLM resume manifest")
    # The input workbook refers to media by its original container path.
    run_paths = PipelineRunPaths(input_date, 1, output_dir, media_dir)
    artifacts = build_expected_run_artifacts(run_paths)
    source = artifacts["media_result_excel"]
    checkpoint = checkpoint_json_path(source, "llm")
    checkpoint_blob = bucket.blob(f"{source_path}/checkpoints/{checkpoint.name}")
    if not (allow_missing_checkpoint and not checkpoint_blob.exists()):
        checkpoint_blob.download_to_filename(checkpoint)
    for path in (source, artifacts["formatted_excel"]):
        bucket.blob(f"{prefix}/{path.name}").download_to_filename(path)
    os.utime(source, ns=(source.stat().st_atime_ns, manifest["input_mtime_ns"]))

    media_dir.mkdir(parents=True, exist_ok=False)
    for name in manifest["files"]:
        path = (media_dir / name).resolve()
        if not path.is_relative_to(media_dir.resolve()):
            raise ValueError("Invalid media file in Cloud LLM resume manifest")
        path.parent.mkdir(parents=True, exist_ok=True)
        bucket.blob(f"{prefix}/media/{name}").download_to_filename(path)
    return run_paths
