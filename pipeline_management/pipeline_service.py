from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
from queue import SimpleQueue
import subprocess
import sys
import threading
import time
from typing import Callable, Collection, Literal

from .failure_info import (
    ModuleExecutionError,
    failure_reason,
    log_error,
    mask_secrets,
)
from .pipeline_run_paths import (
    BUZZ_VOLUME_MODULE,
    BUZZ_VOLUME_PAYLOAD,
    MEDIA_ROOT,
    MISSING_MEDIA_ROOT,
    MISSING_OUTPUT_ROOT,
    MISSING_PACKAGE,
    MISSING_PAYLOAD,
    MISSING_PIPELINE_MODULES,
    MISSING_REQUIRED_PATHS,
    MISSING_ROOT,
    MODULE_IMPORT_PATHS,
    OUTPUT_ROOT,
    PROJECT_ROOT,
    pipeline_script_path,
    PipelineRunPaths,
    find_numbered_run_directories,
    prepare_pipeline_run_paths,
    validate_input_date,
)

from .timing_csv import append_timing_rows


# Buzz Volume은 날짜별/차수별 실행 폴더와 분리된 공용 작업 폴더다.
BUZZ_VOLUME_ROOT = OUTPUT_ROOT / "Buzz_Volume"
BUZZ_VOLUME_COMPLETED_DIR = (
    BUZZ_VOLUME_ROOT / "completed"
)

SPRINKLR_MODULE = "sprinklr_export_excel.py"
BUZZ_VOLUME_DAILY_START_DATE = date(2026, 7, 1)

CONSUMER_REACTION_MODULE = "consumer_reaction_url.py"
MEDIA_EXTRACTOR_MODULE = "media_extractor.py"
# 셀 안 이미지는 엑셀을 다시 저장하면 사라지므로 마지막 단계여야 한다.
THUMBNAIL_MODULE = "thumbnail_inserter.py"

# 2b(소비자 반응 URL)와 3단계(미디어 추출)는 서로 다른 파일을 읽고 쓰는
# 독립 브랜치라서 전체 파이프라인에서는 동시에 실행한다.
CONCURRENT_STEP_MODULES = (
    CONSUMER_REACTION_MODULE,
    MEDIA_EXTRACTOR_MODULE,
)

FOLLOW_UP_MODULES = (
    "raw_to_processed.py",
    CONSUMER_REACTION_MODULE,
    MEDIA_EXTRACTOR_MODULE,
    "llm_analysis_pipeline.py",
    THUMBNAIL_MODULE,
)

PIPELINE_MODULES = (
    SPRINKLR_MODULE,
    *FOLLOW_UP_MODULES,
)

MODULE_OVERWRITE_ARGUMENTS = {
    "sprinklr_export_excel.py": "--overwrite",
    "raw_to_processed.py": "--overwrite",
    CONSUMER_REACTION_MODULE: "--overwrite",
    "media_extractor.py": "--overwrite",
    "llm_analysis_pipeline.py": "--overwrite-results",
    THUMBNAIL_MODULE: "--overwrite",
}

# 실패 시 ERROR 로그로 다시 남기는 줄 수와, 오류 줄을 찾으려고 보관하는 줄 수
FAILURE_LOG_LINES = 20
FAILURE_SCAN_LINES = 2000

# 하위 모듈에 공통 실행 경로를 전달하기 위한 환경변수명
ENV_INPUT_DATE = "LOCAL_CAMPAIGN_INPUT_DATE"
ENV_RUN_NUMBER = "LOCAL_CAMPAIGN_RUN_NUMBER"
ENV_OUTPUT_DIR = "LOCAL_CAMPAIGN_OUTPUT_DIR"
ENV_MEDIA_DIR = "LOCAL_CAMPAIGN_MEDIA_DIR"


PipelineStepStatus = Literal[
    "started",
    "completed",
]


@dataclass(frozen=True)
class PipelineProgress:
    """UI/CLI에 전달할 파이프라인 진행 상태."""

    current_step: int
    total_steps: int
    module_name: str
    status: PipelineStepStatus

    @property
    def fraction(self) -> float:
        if self.total_steps <= 0:
            return 0.0

        completed_steps = (
            self.current_step
            if self.status == "completed"
            else self.current_step - 1
        )

        return max(
            0.0,
            min(
                completed_steps / self.total_steps,
                1.0,
            ),
        )


@dataclass(frozen=True)
class PipelineRunResult:
    """한 번의 Local Campaign 실행 결과 메타데이터."""

    input_date: str
    normalized_start_datetime: str
    normalized_end_datetime: str
    run_paths: PipelineRunPaths
    buzz_volume_root: Path
    buzz_volume_completed_dir: Path


@dataclass(frozen=True)
class ModuleDependencyCheck:
    """개별 모듈 실행 전 선행조건 확인 결과."""

    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class SingleModuleRunResult:
    """개별 모듈 1회 실행 결과 메타데이터."""

    module_name: str
    input_date: str
    run_paths: PipelineRunPaths
    overwrite_existing: bool
    normalized_start_datetime: str | None = None
    normalized_end_datetime: str | None = None


@dataclass(frozen=True)
class BuzzVolumeRunResult:
    """Buzz Volume 1회 실행 결과 메타데이터."""

    data_cut_type: str
    reference_date: str
    input_excel_path: Path
    output_excel_path: Path
    buzz_volume_root: Path
    buzz_volume_completed_dir: Path
    overwrite_existing_result: bool


@dataclass(frozen=True)
class MissingCasesRunResult:
    """누락건 서브 파이프라인 1회 실행 결과 메타데이터."""

    input_date: str
    normalized_start_datetime: str
    normalized_end_datetime: str
    query_text: str
    payload_path: Path
    missing_root: Path
    output_dir: Path
    media_dir: Path


LogCallback = Callable[[str], None]
ProgressCallback = Callable[[PipelineProgress], None]


def _emit_log(
    message: str = "",
    *,
    log_callback: LogCallback | None = None,
) -> None:
    """
    CLI에서는 stdout으로 출력하고,
    UI에서는 callback으로 같은 로그를 전달한다.
    """

    if log_callback is None:
        print(
            message,
            flush=True,
        )
        return

    log_callback(
        message
    )


def _emit_progress(
    *,
    current_step: int,
    total_steps: int,
    module_name: str,
    status: PipelineStepStatus,
    progress_callback: ProgressCallback | None,
) -> None:
    if progress_callback is None:
        return

    progress_callback(
        PipelineProgress(
            current_step=current_step,
            total_steps=total_steps,
            module_name=module_name,
            status=status,
        )
    )


def ensure_buzz_volume_directories() -> tuple[Path, Path]:
    """
    Buzz Volume 공용 입력/완료 폴더가 존재하도록 보장한다.

    구조:
        output/
        └─ Buzz_Volume/
           ├─ 사용자가 최종 통합·정제 Excel을 넣는 위치
           └─ completed/
              └─ Buzz Volume 적재 완료 결과 저장 위치

    이 폴더들은 날짜별 실행 차수와 독립적이므로,
    이미 존재하면 그대로 유지한다.
    """

    BUZZ_VOLUME_ROOT.mkdir(
        parents=True,
        exist_ok=True,
    )

    BUZZ_VOLUME_COMPLETED_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    return (
        BUZZ_VOLUME_ROOT,
        BUZZ_VOLUME_COMPLETED_DIR,
    )






def parse_datetime(
    datetime_text: str,
    input_name: str,
) -> datetime:
    """
    YYYY-MM-DD HH:MM:SS 형식의 문자열을 datetime으로 변환한다.
    """

    datetime_text = datetime_text.strip()

    try:
        return datetime.strptime(
            datetime_text,
            "%Y-%m-%d %H:%M:%S",
        )

    except ValueError as exc:
        raise ValueError(
            f"{input_name}은 YYYY-MM-DD HH:MM:SS "
            "형식이어야 합니다.\n"
            f"입력값: {datetime_text}\n"
            "예시: 2026-07-27 19:00:00"
        ) from exc


def normalize_pipeline_datetimes(
    start_datetime: datetime | str,
    end_datetime: datetime | str,
) -> tuple[datetime, datetime, str, str]:
    """
    CLI와 Web UI가 공통으로 사용할 날짜/시간 정규화.

    UI는 분 단위까지만 선택하므로 실제 파이프라인 조회 범위는
    다음 규칙으로 통일한다.

    - 시작 시각: 선택한 시/분 유지 + 초=00
    - 종료 시각: 선택한 시/분 유지 + 초=59

    예:
        2026-09-03 15:34:00 -> 2026-09-03 15:34:00
        2026-09-03 18:34:00 -> 2026-09-03 18:34:59
    """

    if isinstance(
        start_datetime,
        str,
    ):
        start_datetime_obj = parse_datetime(
            datetime_text=start_datetime,
            input_name="시작 날짜와 시간",
        )
    elif isinstance(
        start_datetime,
        datetime,
    ):
        start_datetime_obj = start_datetime
    else:
        raise TypeError(
            "start_datetime은 datetime 또는 문자열이어야 합니다."
        )

    if isinstance(
        end_datetime,
        str,
    ):
        end_datetime_obj = parse_datetime(
            datetime_text=end_datetime,
            input_name="종료 날짜와 시간",
        )
    elif isinstance(
        end_datetime,
        datetime,
    ):
        end_datetime_obj = end_datetime
    else:
        raise TypeError(
            "end_datetime은 datetime 또는 문자열이어야 합니다."
        )

    # UI의 시/분 선택값은 그대로 유지하고 초만 정규화한다.
    start_datetime_obj = start_datetime_obj.replace(
        second=0,
        microsecond=0,
    )

    end_datetime_obj = end_datetime_obj.replace(
        second=59,
        microsecond=0,
    )

    if end_datetime_obj <= start_datetime_obj:
        raise ValueError(
            "종료 날짜와 시간은 시작 날짜와 시간보다 "
            "늦어야 합니다.\n"
            f"시작: {start_datetime_obj}\n"
            f"종료: {end_datetime_obj}"
        )

    normalized_start_datetime = (
        start_datetime_obj.strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    )

    normalized_end_datetime = (
        end_datetime_obj.strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    )

    return (
        start_datetime_obj,
        end_datetime_obj,
        normalized_start_datetime,
        normalized_end_datetime,
    )


def build_module_environment(
    run_paths: PipelineRunPaths,
) -> dict[str, str]:
    """
    하위 모듈에 전달할 환경변수를 생성한다.

    기존 모듈의 input() 입력 순서는 그대로 유지하고,
    실행 차수별 output/media 경로는 환경변수로 별도 전달한다.
    """

    module_environment = os.environ.copy()

    module_environment.update(
        {
            ENV_INPUT_DATE: run_paths.input_date,
            ENV_RUN_NUMBER: str(
                run_paths.run_number
            ),
            ENV_OUTPUT_DIR: str(
                run_paths.output_dir
            ),
            ENV_MEDIA_DIR: str(
                run_paths.media_dir
            ),
            "PYTHONUNBUFFERED": "1",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )

    return module_environment


def run_module(
    module_name: str,
    module_inputs: list[str],
    run_paths: PipelineRunPaths,
    *,
    module_arguments: list[str] | None = None,
    log_callback: LogCallback | None = None,
    artifact_callback: Callable[[str, PipelineRunPaths], None] | None = None,
    environment_overrides: dict[str, str] | None = None,
    failure_callback: Callable[[ModuleExecutionError], None] | None = None,
) -> None:
    """
    기존 하위 모듈의 input() 계약을 그대로 유지하면서 실행한다.

    stdout/stderr는 한 줄씩 전달하므로,
    CLI에서는 기존처럼 터미널에서 볼 수 있고 향후 Streamlit에서는
    log_callback을 이용해 실시간 로그 영역에 표시할 수 있다.
    """

    module_path = pipeline_script_path(PROJECT_ROOT, module_name)

    if not module_path.exists():
        raise FileNotFoundError(
            "모듈 파일을 찾을 수 없습니다: "
            f"{module_path}"
        )

    if not module_path.is_file():
        raise FileNotFoundError(
            "모듈 경로가 파일이 아닙니다: "
            f"{module_path}"
        )

    stdin_text = (
        "\n".join(module_inputs)
        + "\n"
    )

    module_environment = (
        build_module_environment(
            run_paths=run_paths
        )
    )
    if environment_overrides is not None:
        module_environment.update(environment_overrides)

    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )
    _emit_log(
        f"실행 시작: {module_name}",
        log_callback=log_callback,
    )

    for index, input_value in enumerate(
        module_inputs,
        start=1,
    ):
        _emit_log(
            f"전달 입력값 {index}: {input_value}",
            log_callback=log_callback,
        )

    _emit_log(
        f"실행 차수: {run_paths.run_label}",
        log_callback=log_callback,
    )
    _emit_log(
        f"Output 폴더: {run_paths.output_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        f"Media 폴더: {run_paths.media_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )

    module = MODULE_IMPORT_PATHS.get(module_name)
    command = [
        sys.executable,
        *(["-m", module] if module else [str(module_path)]),
        *(module_arguments or []),
    ]

    if module_arguments:
        _emit_log(
            "실행 옵션: " + " ".join(module_arguments),
            log_callback=log_callback,
        )

    # before/after 소요시간 비교를 위한 모듈 단위 타이밍 측정.
    module_started_at_monotonic = time.monotonic()
    module_started_at_utc = datetime.now(timezone.utc)

    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        cwd=PROJECT_ROOT,
        env=module_environment,
    )

    if process.stdin is None:
        raise RuntimeError(
            f"{module_name} stdin pipe를 생성하지 못했습니다."
        )

    process.stdin.write(
        stdin_text
    )
    process.stdin.close()

    output_lines: deque[str] = deque(maxlen=FAILURE_SCAN_LINES)

    if process.stdout is not None:
        for line in process.stdout:
            output_lines.append(line.rstrip("\r\n"))
            _emit_log(
                output_lines[-1],
                log_callback=log_callback,
            )

    return_code = process.wait()

    module_finished_at_utc = datetime.now(timezone.utc)
    module_elapsed_seconds = (
        time.monotonic()
        - module_started_at_monotonic
    )

    _record_module_timing(
        module_name=module_name,
        run_paths=run_paths,
        started_at_utc=module_started_at_utc,
        finished_at_utc=module_finished_at_utc,
        elapsed_seconds=module_elapsed_seconds,
        return_code=return_code,
    )

    _emit_log(
        f"⏱️ 소요시간: {module_name} = "
        f"{module_elapsed_seconds:.1f}초 "
        f"({module_elapsed_seconds / 60:.1f}분)",
        log_callback=log_callback,
    )

    if return_code != 0:
        output = list(output_lines)
        log_error(
            f"{module_name} 실행 실패 (return code: {return_code})\n"
            + mask_secrets("\n".join(output[-FAILURE_LOG_LINES:]))
        )
        error = ModuleExecutionError(
            f"{module_name} 실행 실패 "
            f"(return code: {return_code})\n"
            f"실행 차수: {run_paths.run_label}\n"
            f"Output 폴더: {run_paths.output_dir}\n"
            f"Media 폴더: {run_paths.media_dir}",
            module_name=module_name,
            return_code=return_code,
            reason=failure_reason(output, return_code),
        )
        if failure_callback is not None:
            failure_callback(error)
        raise error

    if artifact_callback is not None:
        artifact_callback(module_name, run_paths)

    _emit_log(
        f"✅ 실행 완료: {module_name}",
        log_callback=log_callback,
    )


def _record_module_timing(
    *,
    module_name: str,
    run_paths: PipelineRunPaths,
    started_at_utc: datetime,
    finished_at_utc: datetime,
    elapsed_seconds: float,
    return_code: int,
) -> None:
    try:
        append_timing_rows(
            run_paths.output_dir,
            [{
                "event": "module",
                "module_name": module_name,
                "run_label": run_paths.run_label,
                "started_at_utc": started_at_utc.isoformat(),
                "finished_at_utc": finished_at_utc.isoformat(),
                "elapsed_seconds": f"{elapsed_seconds:.3f}",
                "return_code": return_code,
            }],
        )
    except Exception as exc:
        print(f"[WARNING] Failed to write timings.csv: {type(exc).__name__}: {exc}")


def run_local_campaign_pipeline(
    start_datetime: datetime | str,
    end_datetime: datetime | str,
    *,
    log_callback: LogCallback | None = None,
    progress_callback: ProgressCallback | None = None,
    artifact_callback: Callable[[str, PipelineRunPaths], None] | None = None,
    check_google_adc: bool = True,
    run_paths: PipelineRunPaths | None = None,
    skip_modules: Collection[str] = (),
    module_environment: Callable[[str], dict[str, str]] | None = None,
    failure_callback: Callable[[ModuleExecutionError], None] | None = None,
) -> PipelineRunResult:
    """
    Local Campaign 1~4단계를 실행하는 공통 Backend 서비스.

    CLI(run_pipeline.py)와 향후 Web UI(streamlit_app.py)가
    이 함수를 동일하게 호출한다.

    run_paths를 넘기면 새 차수를 만들지 않고 그 폴더를 쓰고,
    skip_modules에 든 단계는 이미 끝난 것으로 보고 건너뛴다.
    """

    (
        buzz_volume_root,
        buzz_volume_completed_dir,
    ) = ensure_buzz_volume_directories()

    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "Buzz Volume 공용 폴더 확인",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 입력 파일 위치: {buzz_volume_root}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 완료 결과 위치: {buzz_volume_completed_dir}",
        log_callback=log_callback,
    )

    (
        _start_datetime_obj,
        end_datetime_obj,
        normalized_start_datetime,
        normalized_end_datetime,
    ) = normalize_pipeline_datetimes(
        start_datetime=start_datetime,
        end_datetime=end_datetime,
    )

    input_date = (
        end_datetime_obj.strftime(
            "%y%m%d"
        )
    )

    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "입력값 확인",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 조회 시작 시각: {normalized_start_datetime}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 조회 종료 시각: {normalized_end_datetime}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 후속 모듈 작업 날짜: {input_date}",
        log_callback=log_callback,
    )

    if run_paths is None:
        run_paths = prepare_pipeline_run_paths(
            input_date=input_date,
            output_root=OUTPUT_ROOT,
            media_root=MEDIA_ROOT,
        )

    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "실행 폴더 확인",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 실행 차수: {run_paths.run_label}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- Output 폴더: {run_paths.output_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- Media 폴더: {run_paths.media_dir}",
        log_callback=log_callback,
    )

    module_jobs = (
        (
            SPRINKLR_MODULE,
            [
                normalized_start_datetime,
                normalized_end_datetime,
            ],
        ),
        *(
            (
                module_name,
                [input_date],
            )
            for module_name in FOLLOW_UP_MODULES
        ),
    )

    total_steps = len(
        module_jobs
    )

    step_number_by_module = {
        module_name: step_number
        for step_number, (module_name, _inputs) in enumerate(
            module_jobs,
            start=1,
        )
    }

    for current_step, (
        module_name,
        module_inputs,
    ) in enumerate(
        module_jobs,
        start=1,
    ):
        if module_name == MEDIA_EXTRACTOR_MODULE:
            # 2b 단계에서 동시에 실행하고 완료했다.
            continue

        if module_name == CONSUMER_REACTION_MODULE:
            remaining_concurrent = [
                concurrent_module
                for concurrent_module in CONCURRENT_STEP_MODULES
                if concurrent_module not in skip_modules
            ]

            for concurrent_module in remaining_concurrent:
                _emit_progress(
                    current_step=step_number_by_module[
                        concurrent_module
                    ],
                    total_steps=total_steps,
                    module_name=concurrent_module,
                    status="started",
                    progress_callback=progress_callback,
                )

            run_2b_and_3_concurrently(
                input_date=input_date,
                run_number=run_paths.run_number,
                run_paths=run_paths,
                log_callback=log_callback,
                artifact_callback=artifact_callback,
                skip_modules=skip_modules,
                module_environment=module_environment,
                failure_callback=failure_callback,
            )

            for concurrent_module in remaining_concurrent:
                _emit_progress(
                    current_step=step_number_by_module[
                        concurrent_module
                    ],
                    total_steps=total_steps,
                    module_name=concurrent_module,
                    status="completed",
                    progress_callback=progress_callback,
                )

            continue

        if module_name in skip_modules:
            continue

        _emit_progress(
            current_step=current_step,
            total_steps=total_steps,
            module_name=module_name,
            status="started",
            progress_callback=progress_callback,
        )

        try:
            run_module(
                module_name=module_name,
                module_inputs=module_inputs,
                run_paths=run_paths,
                log_callback=log_callback,
                artifact_callback=artifact_callback,
                environment_overrides=(
                    module_environment(module_name) if module_environment else None
                ),
                failure_callback=failure_callback,
            )
        except ModuleExecutionError:
            if module_name != THUMBNAIL_MODULE:
                raise
            _emit_log(
                "⚠️ 썸네일 삽입에 실패했습니다. 최종 결과는 이미지 없는 엑셀입니다.",
                log_callback=log_callback,
            )

        _emit_progress(
            current_step=current_step,
            total_steps=total_steps,
            module_name=module_name,
            status="completed",
            progress_callback=progress_callback,
        )

    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )
    _emit_log(
        "✅ 전체 Local Campaign 자동화 파이프라인 실행 완료",
        log_callback=log_callback,
    )
    _emit_log(
        f"실행 차수: {run_paths.run_label}",
        log_callback=log_callback,
    )
    _emit_log(
        f"Output 폴더: {run_paths.output_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        f"Media 폴더: {run_paths.media_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        f"Buzz Volume 입력 폴더: {buzz_volume_root}",
        log_callback=log_callback,
    )
    _emit_log(
        f"Buzz Volume 완료 폴더: {buzz_volume_completed_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "1차·2차 결과를 통합하고 최종 정제한 Excel을 "
        "Buzz Volume 입력 폴더에 넣은 뒤 "
        "buzz_volume_adaptor.py를 별도로 실행하세요.",
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )

    return PipelineRunResult(
        input_date=input_date,
        normalized_start_datetime=(
            normalized_start_datetime
        ),
        normalized_end_datetime=(
            normalized_end_datetime
        ),
        run_paths=run_paths,
        buzz_volume_root=buzz_volume_root,
        buzz_volume_completed_dir=(
            buzz_volume_completed_dir
        ),
    )


# =============================================================================
# Individual Module Service
# =============================================================================

def list_existing_run_paths(
    input_date: str,
) -> tuple[PipelineRunPaths, ...]:
    """
    특정 날짜의 기존 실행 차수를 안전하게 조회한다.

    이 함수는 새 폴더를 만들거나 이름을 변경하지 않는다.

    1차는 두 형태 중 하나일 수 있다.
    - 첫 실행만 존재: output/{YYMMDD}, media/{YYMMDD}
    - 2차 이상 존재: output/{YYMMDD}_1차, media/{YYMMDD}_1차
    """

    normalized_date = validate_input_date(
        input_date
    )

    output_root = OUTPUT_ROOT.resolve()
    media_root = MEDIA_ROOT.resolve()

    base_output_dir = (
        output_root / normalized_date
    )
    base_media_dir = (
        media_root / normalized_date
    )

    base_output_exists = base_output_dir.is_dir()
    base_media_exists = base_media_dir.is_dir()

    if base_output_exists != base_media_exists:
        raise RuntimeError(
            "기본 날짜 output/media 폴더 상태가 서로 다릅니다.\n"
            f"output: {base_output_dir} -> {base_output_exists}\n"
            f"media: {base_media_dir} -> {base_media_exists}"
        )

    output_numbered = find_numbered_run_directories(
        output_root,
        normalized_date,
    )
    media_numbered = find_numbered_run_directories(
        media_root,
        normalized_date,
    )

    if set(output_numbered) != set(media_numbered):
        raise RuntimeError(
            "output과 media의 실행 차수가 서로 다릅니다.\n"
            f"output 차수={sorted(output_numbered)}\n"
            f"media 차수={sorted(media_numbered)}"
        )

    run_numbers = set(output_numbered)
    if run_numbers:
        expected_run_numbers = set(
            range(1, max(run_numbers) + 1)
        )
        if run_numbers != expected_run_numbers:
            raise RuntimeError(
                "기존 실행 차수 폴더가 1차부터 연속적이지 않습니다.\n"
                f"현재 차수={sorted(run_numbers)}\n"
                f"누락 차수={sorted(expected_run_numbers - run_numbers)}"
            )

    if base_output_exists and output_numbered:
        raise RuntimeError(
            "기본 날짜 폴더와 차수 폴더가 동시에 존재합니다. "
            "실행 이력이 모호하므로 개별 실행을 중단합니다.\n"
            f"기본 output: {base_output_dir}\n"
            f"번호 차수: {sorted(output_numbered)}"
        )

    runs: list[PipelineRunPaths] = []

    if base_output_exists:
        runs.append(
            PipelineRunPaths(
                input_date=normalized_date,
                run_number=1,
                output_dir=base_output_dir,
                media_dir=base_media_dir,
            )
        )
        return tuple(runs)

    for run_number in sorted(output_numbered):
        runs.append(
            PipelineRunPaths(
                input_date=normalized_date,
                run_number=run_number,
                output_dir=output_numbered[run_number],
                media_dir=media_numbered[run_number],
            )
        )

    return tuple(runs)


def resolve_existing_run_paths(
    input_date: str,
    run_number: int,
) -> PipelineRunPaths:
    """선택한 날짜/차수의 기존 output/media 폴더를 확정한다."""

    for run_paths in list_existing_run_paths(
        input_date
    ):
        if run_paths.run_number == run_number:
            return run_paths

    normalized_date = validate_input_date(
        input_date
    )

    raise FileNotFoundError(
        "선택한 실행 차수의 기존 output/media 폴더를 찾지 못했습니다.\n"
        f"작업 날짜: {normalized_date}\n"
        f"실행 차수: {run_number}차\n"
        "먼저 Full Pipeline을 실행하거나 실제 존재하는 차수를 선택하세요."
    )


def build_expected_run_artifacts(
    run_paths: PipelineRunPaths,
) -> dict[str, Path]:
    """현재 파일명 contract 기준으로 모듈별 주요 산출물 경로를 계산한다."""

    input_date_obj = datetime.strptime(
        run_paths.input_date,
        "%y%m%d",
    )
    input_month = input_date_obj.month

    raw_excel = run_paths.output_dir / (
        f"{run_paths.input_date}_SLCC_SOV_Local Campaign Tracking_"
        f"{input_month}월_v01.xlsx"
    )

    formatted_excel = raw_excel.with_name(
        raw_excel.stem + "_formatted.xlsx"
    )

    media_result_excel = run_paths.output_dir / (
        f"{run_paths.input_date}_campaign_media_result.xlsx"
    )

    llm_log_excel = run_paths.output_dir / (
        f"{run_paths.input_date}_campaign_media_result_llm_result.xlsx"
    )

    llm_completed_excel = formatted_excel.with_name(
        formatted_excel.stem
        + "_llm_completed"
        + formatted_excel.suffix
    )

    thumbnail_excel = llm_completed_excel.with_name(
        llm_completed_excel.stem
        + "_thumbnail"
        + llm_completed_excel.suffix
    )

    return {
        "raw_excel": raw_excel,
        "formatted_excel": formatted_excel,
        "media_result_excel": media_result_excel,
        "llm_log_excel": llm_log_excel,
        "llm_completed_excel": llm_completed_excel,
        "thumbnail_excel": thumbnail_excel,
    }


def validate_module_dependencies(
    module_name: str,
    input_date: str,
    run_number: int,
) -> tuple[ModuleDependencyCheck, ...]:
    """
    개별 모듈 실행 전 최소 선행조건을 점검한다.

    파일 존재 여부를 확인할 뿐 파일을 변경하지 않는다.
    """

    if module_name not in PIPELINE_MODULES:
        raise ValueError(
            "지원하지 않는 모듈입니다: "
            f"{module_name}"
        )

    try:
        run_paths = resolve_existing_run_paths(
            input_date=input_date,
            run_number=run_number,
        )
    except Exception as exc:
        return (
            ModuleDependencyCheck(
                name="기존 실행 폴더",
                passed=False,
                detail=f"{type(exc).__name__}: {exc}",
            ),
        )

    artifacts = build_expected_run_artifacts(
        run_paths
    )

    checks: list[ModuleDependencyCheck] = [
        ModuleDependencyCheck(
            name="Output directory",
            passed=run_paths.output_dir.is_dir(),
            detail=str(run_paths.output_dir),
        ),
        ModuleDependencyCheck(
            name="Media directory",
            passed=run_paths.media_dir.is_dir(),
            detail=str(run_paths.media_dir),
        ),
    ]

    if module_name == SPRINKLR_MODULE:
        # 1단계 재실행은 기존 차수 폴더만 있으면 실행할 수 있다.
        return tuple(checks)

    if module_name == "raw_to_processed.py":
        checks.append(
            ModuleDependencyCheck(
                name="Sprinklr Raw Excel",
                passed=artifacts["raw_excel"].is_file(),
                detail=str(artifacts["raw_excel"]),
            )
        )

    elif module_name == CONSUMER_REACTION_MODULE:
        # 2b는 2a(raw_to_processed.py)가 만든 formatted Excel을
        # 읽어서 URL 컬럼을 그 자리에서 갱신한다.
        checks.append(
            ModuleDependencyCheck(
                name="Formatted Excel (2a 결과)",
                passed=artifacts["formatted_excel"].is_file(),
                detail=str(artifacts["formatted_excel"]),
            )
        )

    elif module_name == "media_extractor.py":
        # media_extractor.py는 Processed Excel이 아니라
        # 같은 실행 차수의 Sprinklr Raw Excel(Raw Data 시트)을 읽는다.
        checks.append(
            ModuleDependencyCheck(
                name="Sprinklr Raw Excel",
                passed=artifacts["raw_excel"].is_file(),
                detail=str(artifacts["raw_excel"]),
            )
        )

    elif module_name == "llm_analysis_pipeline.py":
        checks.extend(
            (
                ModuleDependencyCheck(
                    name="Formatted Excel",
                    passed=artifacts["formatted_excel"].is_file(),
                    detail=str(artifacts["formatted_excel"]),
                ),
                ModuleDependencyCheck(
                    name="Media Result Excel",
                    passed=artifacts["media_result_excel"].is_file(),
                    detail=str(artifacts["media_result_excel"]),
                ),
            )
        )

    elif module_name == THUMBNAIL_MODULE:
        checks.append(
            ModuleDependencyCheck(
                name="LLM Completed Excel",
                passed=artifacts["llm_completed_excel"].is_file(),
                detail=str(artifacts["llm_completed_excel"]),
            )
        )

    return tuple(checks)


def run_single_module(
    module_name: str,
    input_date: str,
    run_number: int,
    *,
    start_datetime: datetime | str | None = None,
    end_datetime: datetime | str | None = None,
    overwrite_existing: bool = False,
    log_callback: LogCallback | None = None,
    progress_callback: ProgressCallback | None = None,
    check_google_adc: bool = True,
) -> SingleModuleRunResult:
    """
    기존 실행 차수에서 선택한 모듈 하나만 재실행한다.

    주의:
    - 새 차수 폴더를 만들지 않는다.
    - 선택한 기존 output/media 폴더만 사용한다.
    - Sprinklr Export만 start/end datetime이 필요하다.
    - overwrite_existing=True일 때 모듈별 기존 overwrite 옵션을 전달한다.
    """

    if module_name not in PIPELINE_MODULES:
        raise ValueError(
            "지원하지 않는 모듈입니다: "
            f"{module_name}"
        )

    normalized_date = validate_input_date(
        input_date
    )

    run_paths = resolve_existing_run_paths(
        input_date=normalized_date,
        run_number=run_number,
    )

    dependency_checks = validate_module_dependencies(
        module_name=module_name,
        input_date=normalized_date,
        run_number=run_number,
    )

    failed_checks = [
        check
        for check in dependency_checks
        if not check.passed
    ]

    if failed_checks:
        details = "\n".join(
            f"- {check.name}: {check.detail}"
            for check in failed_checks
        )
        raise RuntimeError(
            "개별 모듈 실행 선행조건을 충족하지 못했습니다.\n"
            + details
        )

    normalized_start_datetime: str | None = None
    normalized_end_datetime: str | None = None

    if module_name == SPRINKLR_MODULE:
        if start_datetime is None or end_datetime is None:
            raise ValueError(
                "Sprinklr Export 개별 실행에는 시작/종료 날짜와 시간이 모두 필요합니다."
            )

        (
            _start_obj,
            end_obj,
            normalized_start_datetime,
            normalized_end_datetime,
        ) = normalize_pipeline_datetimes(
            start_datetime=start_datetime,
            end_datetime=end_datetime,
        )

        end_input_date = end_obj.strftime(
            "%y%m%d"
        )

        if end_input_date != normalized_date:
            raise ValueError(
                "Sprinklr 종료 시각의 날짜와 선택한 작업 날짜가 일치하지 않습니다.\n"
                f"선택한 작업 날짜: {normalized_date}\n"
                f"종료 시각 기준 날짜: {end_input_date}"
            )

        module_inputs = [
            normalized_start_datetime,
            normalized_end_datetime,
        ]
    else:
        module_inputs = [
            normalized_date
        ]

    module_arguments: list[str] = []

    if overwrite_existing:
        overwrite_argument = (
            MODULE_OVERWRITE_ARGUMENTS.get(
                module_name
            )
        )
        if overwrite_argument:
            module_arguments.append(
                overwrite_argument
            )

    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )
    _emit_log(
        "Individual Module 실행",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 모듈: {module_name}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 작업 날짜: {normalized_date}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 실행 차수: {run_paths.run_label}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- overwrite: {overwrite_existing}",
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )

    _emit_progress(
        current_step=1,
        total_steps=1,
        module_name=module_name,
        status="started",
        progress_callback=progress_callback,
    )

    run_module(
        module_name=module_name,
        module_inputs=module_inputs,
        run_paths=run_paths,
        module_arguments=module_arguments,
        log_callback=log_callback,
    )

    _emit_progress(
        current_step=1,
        total_steps=1,
        module_name=module_name,
        status="completed",
        progress_callback=progress_callback,
    )

    _emit_log(
        f"✅ Individual Module 실행 완료: {module_name}",
        log_callback=log_callback,
    )

    return SingleModuleRunResult(
        module_name=module_name,
        input_date=normalized_date,
        run_paths=run_paths,
        overwrite_existing=overwrite_existing,
        normalized_start_datetime=(
            normalized_start_datetime
        ),
        normalized_end_datetime=(
            normalized_end_datetime
        ),
    )


def run_2b_and_3_concurrently(
    input_date: str,
    run_number: int,
    *,
    consumer_reaction_module: str = CONSUMER_REACTION_MODULE,
    media_extractor_module: str = MEDIA_EXTRACTOR_MODULE,
    overwrite_existing: bool = False,
    log_callback: LogCallback | None = None,
    run_paths=None,
    artifact_callback: Callable[[str, PipelineRunPaths], None] | None = None,
    skip_modules: Collection[str] = (),
    module_environment: Callable[[str], dict[str, str]] | None = None,
    failure_callback: Callable[[ModuleExecutionError], None] | None = None,
) -> None:
    """
    (5) 2b(소비자 반응 URL 추출)와 3단계(media_extractor)를 동시에 실행한다.

    media_extractor는 2a/2b의 formatted.xlsx가 아니라 1단계 raw 엑셀을
    직접 읽으므로(build_excel_paths 참고) 2b와 3단계는 서로 다른 파일을
    읽고 쓰는 완전히 독립된 브랜치다. 따라서 순차 실행 대신 스레드
    2개로 동시에 실행해 wall time을 (2b elapsed + 3단계 elapsed)가
    아니라 max(2b elapsed, 3단계 elapsed)로 줄일 수 있다.

    두 작업 스레드의 로그는 호출 스레드에서 전달한다. Streamlit UI는
    호출 스레드의 세션 컨텍스트로 화면을 갱신한다.

    run_local_campaign_pipeline()이 2b/3단계 구간에서 이 함수를 호출한다.
    run_paths를 넘기면 그 실행 폴더를 그대로 쓰고, 없으면 기존 차수 폴더를
    input_date/run_number로 찾는다.
    """

    normalized_date = validate_input_date(
        input_date
    )

    if run_paths is None:
        run_paths = resolve_existing_run_paths(
            input_date=normalized_date,
            run_number=run_number,
        )

    module_inputs = [normalized_date]

    def _build_arguments(
        module_name: str,
    ) -> list[str]:
        if not overwrite_existing:
            return []

        overwrite_argument = MODULE_OVERWRITE_ARGUMENTS.get(
            module_name,
            "--overwrite",
        )

        return [overwrite_argument]

    errors: list[BaseException] = []
    errors_lock = threading.Lock()
    log_queue: SimpleQueue[str | None] = SimpleQueue()

    def _run(module_name: str) -> None:
        try:
            run_module(
                module_name=module_name,
                module_inputs=module_inputs,
                run_paths=run_paths,
                module_arguments=_build_arguments(
                    module_name
                ),
                log_callback=log_queue.put,
                artifact_callback=artifact_callback,
                environment_overrides=(
                    module_environment(module_name) if module_environment else None
                ),
                failure_callback=failure_callback,
            )
        except BaseException as exc:
            with errors_lock:
                errors.append(exc)
        finally:
            log_queue.put(None)

    threads = [
        threading.Thread(
            target=_run,
            args=(module_name,),
        )
        for module_name in (consumer_reaction_module, media_extractor_module)
        if module_name not in skip_modules
    ]

    for thread in threads:
        thread.start()

    remaining_workers = len(threads)
    try:
        while remaining_workers:
            message = log_queue.get()
            if message is None:
                remaining_workers -= 1
            else:
                _emit_log(message, log_callback=log_callback)
    finally:
        for thread in threads:
            thread.join()

    if errors:
        # 둘 다 실패했더라도 첫 번째 오류만 올려서 기존
        # run_module() 실패 시 동작(즉시 예외 발생)과 형태를 맞춘다.
        raise errors[0]


# =============================================================================
# Buzz Volume Service
# =============================================================================

def normalize_buzz_volume_data_cut_type(
    value: str,
) -> str:
    """Buzz Volume data cut을 daily/weekly 중 하나로 정규화한다."""

    normalized = str(value).strip().lower()

    if normalized not in {
        "daily",
        "weekly",
    }:
        raise ValueError(
            "Buzz Volume data_cut_type은 'daily' 또는 'weekly'여야 합니다. "
            f"입력값: {value!r}"
        )

    return normalized


def normalize_buzz_volume_reference_date(
    value: date | datetime | str,
) -> date:
    """Buzz Volume 기준 날짜를 date로 정규화한다."""

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    if isinstance(value, str):
        try:
            return datetime.strptime(
                value.strip(),
                "%Y-%m-%d",
            ).date()
        except ValueError as exc:
            raise ValueError(
                "Buzz Volume 기준 날짜는 YYYY-MM-DD 형식이어야 합니다. "
                f"입력값: {value!r}"
            ) from exc

    raise TypeError(
        "Buzz Volume 기준 날짜는 date, datetime 또는 문자열이어야 합니다."
    )


def validate_buzz_volume_date_cut(
    data_cut_type: str,
    reference_date: date | datetime | str,
) -> tuple[str, date]:
    """현재 buzz_volume_adaptor.py의 Daily/Weekly 날짜 규칙을 사전 검증한다."""

    normalized_type = normalize_buzz_volume_data_cut_type(
        data_cut_type
    )
    normalized_date = normalize_buzz_volume_reference_date(
        reference_date
    )

    if normalized_type == "daily":
        if normalized_date < BUZZ_VOLUME_DAILY_START_DATE:
            raise ValueError(
                "Daily 기준 날짜는 고정 시작일보다 이전일 수 없습니다.\n"
                f"고정 시작일: {BUZZ_VOLUME_DAILY_START_DATE}\n"
                f"입력 날짜: {normalized_date}"
            )
    else:
        # Python weekday(): 월요일=0
        if normalized_date.weekday() != 0:
            raise ValueError(
                "Weekly 기준 날짜는 반드시 월요일이어야 합니다.\n"
                f"입력 날짜: {normalized_date}"
            )

    return normalized_type, normalized_date


def build_buzz_volume_paths(
    reference_date: date | datetime | str,
) -> tuple[Path, Path]:
    """
    Buzz Volume 공용 작업 폴더의 canonical input/output Excel 경로를 계산한다.

    input:
        output/Buzz_Volume/{YYMMDD}_SLCC_SOV_Local Campaign Tracking_{월}월_v01.xlsx

    output:
        output/Buzz_Volume/completed/{...}_mentions_updated.xlsx
    """

    normalized_date = normalize_buzz_volume_reference_date(
        reference_date
    )
    date_text = normalized_date.strftime("%y%m%d")
    month = normalized_date.month

    ensure_buzz_volume_directories()

    input_excel_path = BUZZ_VOLUME_ROOT / (
        f"{date_text}_SLCC_SOV_Local Campaign Tracking_"
        f"{month}월_v01.xlsx"
    )

    output_excel_path = BUZZ_VOLUME_COMPLETED_DIR / (
        f"{input_excel_path.stem}_mentions_updated.xlsx"
    )

    return input_excel_path, output_excel_path


def validate_buzz_volume_input(
    data_cut_type: str,
    reference_date: date | datetime | str,
    *,
    require_input_file: bool = True,
) -> tuple[ModuleDependencyCheck, ...]:
    """Buzz Volume UI/서비스가 공통으로 사용할 실행 전 검증."""

    checks: list[ModuleDependencyCheck] = []

    try:
        normalized_type, normalized_date = validate_buzz_volume_date_cut(
            data_cut_type=data_cut_type,
            reference_date=reference_date,
        )
    except Exception as exc:
        checks.append(
            ModuleDependencyCheck(
                name="Data Cut / Reference Date",
                passed=False,
                detail=f"{type(exc).__name__}: {exc}",
            )
        )
        return tuple(checks)

    checks.append(
        ModuleDependencyCheck(
            name="Data Cut / Reference Date",
            passed=True,
            detail=f"{normalized_type} / {normalized_date.isoformat()}",
        )
    )

    module_path = pipeline_script_path(PROJECT_ROOT, BUZZ_VOLUME_MODULE)
    checks.append(
        ModuleDependencyCheck(
            name="buzz_volume_adaptor.py",
            passed=module_path.is_file(),
            detail=str(module_path),
        )
    )

    checks.append(
        ModuleDependencyCheck(
            name="Buzz Volume Base Payload",
            passed=BUZZ_VOLUME_PAYLOAD.is_file(),
            detail=str(BUZZ_VOLUME_PAYLOAD),
        )
    )

    input_excel_path, _ = build_buzz_volume_paths(
        normalized_date
    )

    input_exists = input_excel_path.is_file()
    checks.append(
        ModuleDependencyCheck(
            name="Buzz Volume Input Excel",
            passed=(input_exists or not require_input_file),
            detail=(
                str(input_excel_path)
                if input_exists
                else (
                    f"{input_excel_path}"
                    + (
                        " (업로드 예정)"
                        if not require_input_file
                        else " (파일 없음)"
                    )
                )
            ),
        )
    )

    return tuple(checks)


def save_buzz_volume_input_file(
    file_bytes: bytes,
    reference_date: date | datetime | str,
    *,
    overwrite_existing: bool = False,
) -> Path:
    """
    Streamlit 등 UI에서 업로드한 최종 통합·정제 Excel을
    Buzz Volume canonical 파일명으로 안전하게 저장한다.
    """

    if not isinstance(file_bytes, (bytes, bytearray)):
        raise TypeError(
            "Buzz Volume 업로드 파일은 bytes여야 합니다."
        )

    if not file_bytes:
        raise ValueError(
            "업로드된 Buzz Volume Excel 파일이 비어 있습니다."
        )

    input_excel_path, _ = build_buzz_volume_paths(
        reference_date
    )

    if input_excel_path.exists() and not overwrite_existing:
        raise FileExistsError(
            "동일 기준 날짜의 Buzz Volume 입력 파일이 이미 존재합니다.\n"
            f"파일: {input_excel_path}\n"
            "기존 입력 파일을 교체하려면 overwrite_existing=True를 사용하세요."
        )

    input_excel_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temporary_path = input_excel_path.with_name(
        f".{input_excel_path.stem}_uploading{input_excel_path.suffix}"
    )

    try:
        temporary_path.write_bytes(bytes(file_bytes))

        # xlsx는 ZIP container다. 명백히 잘못된 파일을 저장하지 않는다.
        import zipfile

        if not zipfile.is_zipfile(temporary_path):
            raise ValueError(
                "업로드 파일이 올바른 .xlsx 형식이 아닙니다."
            )

        temporary_path.replace(input_excel_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()

    return input_excel_path


def run_buzz_volume(
    data_cut_type: str,
    reference_date: date | datetime | str,
    *,
    overwrite_existing_result: bool = False,
    log_callback: LogCallback | None = None,
    progress_callback: ProgressCallback | None = None,
) -> BuzzVolumeRunResult:
    """
    기존 buzz_volume_adaptor.py를 수정하지 않고 별도 subprocess로 실행한다.

    기존 입력 계약:
        input #1 = daily / weekly
        input #2 = YYYY-MM-DD

    Buzz Volume은 날짜별 실행 차수와 독립적인 output/Buzz_Volume을 사용한다.
    """

    normalized_type, normalized_date = validate_buzz_volume_date_cut(
        data_cut_type=data_cut_type,
        reference_date=reference_date,
    )
    reference_date_text = normalized_date.isoformat()

    dependency_checks = validate_buzz_volume_input(
        data_cut_type=normalized_type,
        reference_date=normalized_date,
        require_input_file=True,
    )

    failed_checks = [
        check
        for check in dependency_checks
        if not check.passed
    ]

    if failed_checks:
        details = "\n".join(
            f"- {check.name}: {check.detail}"
            for check in failed_checks
        )
        raise RuntimeError(
            "Buzz Volume 실행 선행조건을 충족하지 못했습니다.\n"
            + details
        )

    input_excel_path, output_excel_path = build_buzz_volume_paths(
        normalized_date
    )

    if output_excel_path.exists() and not overwrite_existing_result:
        raise FileExistsError(
            "동일 기준 날짜의 Buzz Volume 완료 결과가 이미 존재합니다.\n"
            f"파일: {output_excel_path}\n"
            "의도적인 재실행이면 overwrite_existing_result=True를 사용하세요."
        )


    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )
    _emit_log(
        "Buzz Volume 실행",
        log_callback=log_callback,
    )
    _emit_log(
        f"- Data Cut: {normalized_type}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- 기준 날짜: {reference_date_text}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- Input Excel: {input_excel_path}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- Completed Excel: {output_excel_path}",
        log_callback=log_callback,
    )
    _emit_log(
        f"- overwrite completed result: {overwrite_existing_result}",
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )

    _emit_progress(
        current_step=1,
        total_steps=1,
        module_name=BUZZ_VOLUME_MODULE,
        status="started",
        progress_callback=progress_callback,
    )

    process_environment = os.environ.copy()
    process_environment["PYTHONUNBUFFERED"] = "1"
    process_environment["PYTHONUTF8"] = "1"
    process_environment["PYTHONIOENCODING"] = "utf-8"

    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            MODULE_IMPORT_PATHS[BUZZ_VOLUME_MODULE],
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        cwd=PROJECT_ROOT,
        env=process_environment,
    )

    if process.stdin is None:
        raise RuntimeError(
            "buzz_volume_adaptor.py stdin pipe를 생성하지 못했습니다."
        )

    process.stdin.write(
        f"{normalized_type}\n{reference_date_text}\n"
    )
    process.stdin.close()

    if process.stdout is not None:
        for line in process.stdout:
            _emit_log(
                line.rstrip("\r\n"),
                log_callback=log_callback,
            )

    return_code = process.wait()

    if return_code != 0:
        raise RuntimeError(
            "buzz_volume_adaptor.py 실행 실패 "
            f"(return code: {return_code})\n"
            f"Data Cut: {normalized_type}\n"
            f"기준 날짜: {reference_date_text}\n"
            f"Input Excel: {input_excel_path}\n"
            f"Expected Output: {output_excel_path}"
        )

    if not output_excel_path.is_file():
        raise RuntimeError(
            "Buzz Volume 모듈은 정상 종료되었지만 예상 완료 Excel을 찾지 못했습니다.\n"
            f"확인 경로: {output_excel_path}"
        )

    _emit_progress(
        current_step=1,
        total_steps=1,
        module_name=BUZZ_VOLUME_MODULE,
        status="completed",
        progress_callback=progress_callback,
    )

    _emit_log(
        "✅ Buzz Volume 실행 완료",
        log_callback=log_callback,
    )

    return BuzzVolumeRunResult(
        data_cut_type=normalized_type,
        reference_date=reference_date_text,
        input_excel_path=input_excel_path,
        output_excel_path=output_excel_path,
        buzz_volume_root=BUZZ_VOLUME_ROOT,
        buzz_volume_completed_dir=BUZZ_VOLUME_COMPLETED_DIR,
        overwrite_existing_result=overwrite_existing_result,
    )

# =============================================================================
# Missing Cases Service
# =============================================================================

def _load_missing_payload() -> dict:
    """누락건 payload JSON을 읽고 최상위 object 여부를 검증한다."""

    if not MISSING_PAYLOAD.is_file():
        raise FileNotFoundError(
            "누락건 payload 파일을 찾을 수 없습니다.\n"
            f"경로: {MISSING_PAYLOAD}"
        )

    try:
        with MISSING_PAYLOAD.open(
            "r",
            encoding="utf-8",
        ) as file:
            payload = json.load(file)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "누락건 payload가 올바른 JSON 형식이 아닙니다.\n"
            f"경로: {MISSING_PAYLOAD}\n"
            f"오류: {exc}"
        ) from exc

    if not isinstance(payload, dict):
        raise ValueError(
            "누락건 payload의 최상위 값은 JSON object여야 합니다.\n"
            f"실제 타입: {type(payload).__name__}"
        )

    return payload


def _find_missing_query_filter(
    payload: dict,
) -> dict:
    """
    payload.filters에서 dimensionName == QUERY인 필터를 정확히 하나 찾는다.

    기존 Buzz Volume payload 처리와 동일하게 QUERY 필터는
    filterType=IN, values=[query] 계약을 사용한다.
    """

    filters = payload.get("filters")

    if not isinstance(filters, list):
        raise ValueError(
            "누락건 payload의 filters가 list가 아닙니다."
        )

    query_filters = [
        filter_item
        for filter_item in filters
        if isinstance(filter_item, dict)
        and filter_item.get("dimensionName") == "QUERY"
    ]

    if len(query_filters) != 1:
        raise ValueError(
            "누락건 payload의 QUERY 필터가 정확히 1개여야 합니다. "
            f"현재 발견된 개수: {len(query_filters)}"
        )

    query_filter = query_filters[0]

    if query_filter.get("filterType") != "IN":
        raise ValueError(
            "누락건 payload QUERY 필터의 filterType이 'IN'이 아닙니다."
        )

    return query_filter


def normalize_missing_query(
    query_text: str,
) -> str:
    """UI에서 받은 누락 Query를 원문 의미를 바꾸지 않고 앞뒤 공백만 제거한다."""

    if not isinstance(query_text, str):
        raise TypeError(
            "누락 Query는 문자열이어야 합니다."
        )

    normalized = query_text.strip()

    if not normalized:
        raise ValueError(
            "누락 Query가 비어 있습니다. "
            "처리할 Query를 입력하세요."
        )

    return normalized


def read_missing_payload_query() -> str:
    """현재 payload_6_1_missing_cases.json에 저장된 QUERY 값을 읽는다."""

    payload = _load_missing_payload()
    query_filter = _find_missing_query_filter(
        payload
    )
    values = query_filter.get("values")

    if not isinstance(values, list):
        raise ValueError(
            "누락건 payload QUERY 필터의 values가 list가 아닙니다."
        )

    if len(values) != 1:
        raise ValueError(
            "누락건 payload QUERY 필터의 values는 정확히 1개여야 합니다. "
            f"현재 개수: {len(values)}"
        )

    value = values[0]

    if value is None:
        return ""

    if not isinstance(value, str):
        raise ValueError(
            "누락건 payload QUERY 값이 문자열이 아닙니다. "
            f"실제 타입: {type(value).__name__}"
        )

    return value


def update_missing_payload_query(
    query_text: str,
    *,
    log_callback: LogCallback | None = None,
) -> str:
    """
    기존 수기 운영에서 하던 작업과 동일하게 QUERY 필터의 values만 교체한다.

    JSON은 임시 파일에 먼저 쓴 뒤 os.replace로 교체하여
    저장 도중 중단되어 원본 JSON이 반쯤 쓰이는 상황을 방지한다.
    """

    normalized_query = normalize_missing_query(
        query_text
    )

    payload = _load_missing_payload()
    query_filter = _find_missing_query_filter(
        payload
    )
    query_filter["values"] = [
        normalized_query
    ]

    temporary_path = MISSING_PAYLOAD.with_name(
        MISSING_PAYLOAD.name + ".tmp"
    )

    try:
        with temporary_path.open(
            "w",
            encoding="utf-8",
        ) as file:
            json.dump(
                payload,
                file,
                ensure_ascii=False,
                indent=2,
            )
            file.write("\n")

        os.replace(
            temporary_path,
            MISSING_PAYLOAD,
        )

    finally:
        if temporary_path.exists():
            try:
                temporary_path.unlink()
            except OSError:
                pass

    # 저장 직후 다시 읽어서 실제 반영 여부를 검증한다.
    saved_query = read_missing_payload_query()

    if saved_query != normalized_query:
        raise RuntimeError(
            "누락건 payload QUERY 저장 후 검증에 실패했습니다."
        )

    _emit_log(
        "✅ 누락건 payload QUERY 업데이트 완료",
        log_callback=log_callback,
    )
    _emit_log(
        f"Payload: {MISSING_PAYLOAD}",
        log_callback=log_callback,
    )
    _emit_log(
        f"QUERY: {normalized_query}",
        log_callback=log_callback,
    )

    return normalized_query


def validate_missing_cases_environment() -> tuple[
    ModuleDependencyCheck,
    ...,
]:
    """`missing_cases/` 파이프라인을 UI에서 실행하기 위한 필수 파일을 검증한다."""

    checks: list[ModuleDependencyCheck] = []

    for required_path in MISSING_REQUIRED_PATHS:
        try:
            display_path = str(
                required_path.relative_to(
                    PROJECT_ROOT
                )
            )
        except ValueError:
            display_path = str(required_path)

        checks.append(
            ModuleDependencyCheck(
                name=display_path,
                passed=required_path.is_file(),
                detail=str(required_path),
            )
        )

    # 파일이 존재할 때 payload schema도 미리 확인한다.
    if MISSING_PAYLOAD.is_file():
        try:
            current_query = read_missing_payload_query()
        except Exception as exc:
            checks.append(
                ModuleDependencyCheck(
                    name="Missing payload QUERY schema",
                    passed=False,
                    detail=(
                        f"{type(exc).__name__}: {exc}"
                    ),
                )
            )
        else:
            query_preview = current_query
            if len(query_preview) > 160:
                query_preview = (
                    query_preview[:157] + "..."
                )

            checks.append(
                ModuleDependencyCheck(
                    name="Missing payload QUERY schema",
                    passed=True,
                    detail=(
                        "QUERY filterType=IN / values=[query] 확인"
                        + (
                            f" · 현재 QUERY: {query_preview}"
                            if query_preview
                            else " · 현재 QUERY는 빈 문자열"
                        )
                    ),
                )
            )

    return tuple(checks)


def run_missing_cases_pipeline(
    start_datetime: datetime | str,
    end_datetime: datetime | str,
    query_text: str,
    *,
    overwrite_existing: bool = False,
    log_callback: LogCallback | None = None,
    progress_callback: ProgressCallback | None = None,
    check_google_adc: bool = True,
) -> MissingCasesRunResult:
    """
    기존 수동 누락건 운영을 그대로 Web UI에서 실행한다.

    기존 수동 절차:
        1. payload_6_1_missing_cases.json의 QUERY values 수정
        2. 프로젝트 루트로 이동
        3. python -m missing_cases.run_pipeline
        4. 시작/종료 datetime 입력

    이 함수는 위 네 단계를 자동화하되 `missing_cases/` 내부의 기존
    run_pipeline.py와 1~4 처리 모듈 자체는 수정하지 않는다.
    """

    checks = validate_missing_cases_environment()
    failed_checks = [
        check
        for check in checks
        if not check.passed
    ]

    if failed_checks:
        details = "\n".join(
            f"- {check.name}: {check.detail}"
            for check in failed_checks
        )
        raise RuntimeError(
            "누락건 실행 환경 검증에 실패했습니다.\n"
            + details
        )

    (
        _start_datetime_obj,
        end_datetime_obj,
        normalized_start_datetime,
        normalized_end_datetime,
    ) = normalize_pipeline_datetimes(
        start_datetime=start_datetime,
        end_datetime=end_datetime,
    )

    input_date = end_datetime_obj.strftime(
        "%y%m%d"
    )

    normalized_query = update_missing_payload_query(
        query_text,
        log_callback=log_callback,
    )

    output_dir = (
        MISSING_OUTPUT_ROOT
        / f"{input_date}_누락"
    )
    media_dir = (
        MISSING_MEDIA_ROOT
        / f"{input_date}_누락"
    )

    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )
    _emit_log(
        "누락건 Pipeline 실행",
        log_callback=log_callback,
    )
    _emit_log(
        "기존 운영과 동일하게 `missing_cases/` 패키지의 run_pipeline.py를 실행합니다.",
        log_callback=log_callback,
    )
    _emit_log(
        f"조회 시작: {normalized_start_datetime}",
        log_callback=log_callback,
    )
    _emit_log(
        f"조회 종료: {normalized_end_datetime}",
        log_callback=log_callback,
    )
    _emit_log(
        f"작업 날짜: {input_date}",
        log_callback=log_callback,
    )
    _emit_log(
        f"덮어쓰기: {overwrite_existing}",
        log_callback=log_callback,
    )
    _emit_log(
        f"누락 Output: {output_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        f"누락 Media: {media_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        "=" * 70,
        log_callback=log_callback,
    )

    stdin_text = (
        normalized_start_datetime
        + "\n"
        + normalized_end_datetime
        + "\n"
    )

    environment = os.environ.copy()
    environment["PYTHONUNBUFFERED"] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"

    command = [
        sys.executable,
        "-m",
        f"{MISSING_PACKAGE}.run_pipeline",
    ]
    if overwrite_existing:
        command.append("--overwrite")

    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        cwd=PROJECT_ROOT,
        env=environment,
    )

    if process.stdin is None:
        raise RuntimeError(
            "누락건 run_pipeline.py stdin pipe를 생성하지 못했습니다."
        )

    process.stdin.write(
        stdin_text
    )
    process.stdin.close()

    module_index = {
        module_name: index
        for index, module_name in enumerate(
            MISSING_PIPELINE_MODULES,
            start=1,
        )
    }
    started_modules: set[str] = set()
    completed_modules: set[str] = set()

    if process.stdout is not None:
        for raw_line in process.stdout:
            line = raw_line.rstrip(
                "\r\n"
            )

            _emit_log(
                line,
                log_callback=log_callback,
            )

            for module_name, current_step in module_index.items():
                if (
                    module_name in line
                    and "실행 시작" in line
                    and module_name not in started_modules
                ):
                    started_modules.add(
                        module_name
                    )
                    _emit_progress(
                        current_step=current_step,
                        total_steps=len(MISSING_PIPELINE_MODULES),
                        module_name=module_name,
                        status="started",
                        progress_callback=progress_callback,
                    )

                if (
                    module_name in line
                    and "실행 완료" in line
                    and module_name not in completed_modules
                ):
                    completed_modules.add(
                        module_name
                    )
                    _emit_progress(
                        current_step=current_step,
                        total_steps=len(MISSING_PIPELINE_MODULES),
                        module_name=module_name,
                        status="completed",
                        progress_callback=progress_callback,
                    )

    return_code = process.wait()

    if return_code != 0:
        raise RuntimeError(
            "누락건 run_pipeline.py 실행 실패 "
            f"(return code: {return_code})\n"
            f"작업 날짜: {input_date}\n"
            f"Payload: {MISSING_PAYLOAD}"
        )

    # 기존 run_pipeline 로그 형식이 달라 progress를 파싱하지 못했더라도,
    # 프로세스 전체가 성공했다면 네 단계는 모두 완료된 것으로 표시한다.
    for module_name, current_step in module_index.items():
        if module_name not in started_modules:
            _emit_progress(
                current_step=current_step,
                total_steps=len(MISSING_PIPELINE_MODULES),
                module_name=module_name,
                status="started",
                progress_callback=progress_callback,
            )

        if module_name not in completed_modules:
            _emit_progress(
                current_step=current_step,
                total_steps=len(MISSING_PIPELINE_MODULES),
                module_name=module_name,
                status="completed",
                progress_callback=progress_callback,
            )

    if not output_dir.is_dir():
        raise RuntimeError(
            "누락건 Pipeline은 성공 코드로 종료했지만 예상 Output 폴더를 "
            "찾지 못했습니다.\n"
            f"예상 경로: {output_dir}"
        )

    if not media_dir.is_dir():
        raise RuntimeError(
            "누락건 Pipeline은 성공 코드로 종료했지만 예상 Media 폴더를 "
            "찾지 못했습니다.\n"
            f"예상 경로: {media_dir}"
        )

    _emit_log(
        log_callback=log_callback,
    )
    _emit_log(
        "✅ 누락건 Pipeline 실행 완료",
        log_callback=log_callback,
    )
    _emit_log(
        f"Output: {output_dir}",
        log_callback=log_callback,
    )
    _emit_log(
        f"Media: {media_dir}",
        log_callback=log_callback,
    )

    return MissingCasesRunResult(
        input_date=input_date,
        normalized_start_datetime=(
            normalized_start_datetime
        ),
        normalized_end_datetime=(
            normalized_end_datetime
        ),
        query_text=normalized_query,
        payload_path=MISSING_PAYLOAD,
        missing_root=MISSING_ROOT,
        output_dir=output_dir,
        media_dir=media_dir,
    )

