"""최종 엑셀의 Campaign Image 열에 게시물 대표 이미지를 넣은 사본을 만든다.

수집과 삽입은 thumbnail_collector/가 담당한다. 엑셀을 openpyxl로 다시 저장하면
셀 안 이미지가 사라지므로 이 단계는 파이프라인의 마지막에 둔다.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

import openpyxl

from pipeline_management.pipeline_run_paths import PROJECT_ROOT
from pipeline_management.pipeline_service import (
    ENV_MEDIA_DIR,
    ENV_OUTPUT_DIR,
    ENV_RUN_NUMBER,
    PipelineRunPaths,
    build_expected_run_artifacts,
)

# 수집기는 서로를 최상위 모듈 이름으로 import한다.
COLLECTOR_DIR = PROJECT_ROOT / "thumbnail_collector"
IMAGE_HEADER = "Campaign Image"
# Stored width includes column padding, calibrated for 14.5 in Teams.
IMAGE_COLUMN_WIDTH = 15.26953125
ROW_HEIGHT = 104.25


def size_image_cells(source: Path, target: Path) -> None:
    """이미지는 셀 크기에 맞춰 잘리므로 삽입 전에 행 높이와 열 너비를 정한다."""
    workbook = openpyxl.load_workbook(source)
    for sheet in workbook:
        for cell in sheet[1]:
            if cell.value != IMAGE_HEADER:
                continue
            sheet.column_dimensions[cell.column_letter].width = IMAGE_COLUMN_WIDTH
            for row in range(2, sheet.max_row + 1):
                sheet.row_dimensions[row].height = ROW_HEIGHT
    workbook.save(target)


def insert_thumbnails(source: Path, output: Path, work_dir: Path) -> None:
    if str(COLLECTOR_DIR) not in sys.path:
        sys.path.insert(0, str(COLLECTOR_DIR))
    import pipeline as collector

    work_dir.mkdir(parents=True, exist_ok=True)
    sized = work_dir / source.name
    size_image_cells(source, sized)
    # 종료 코드 2는 일부 행의 수집 실패이며, 해당 칸을 비운 결과가 만들어진다.
    collector.run(
        collector.parse_args(["--type", "local", "--input", str(sized.resolve())]),
        root=work_dir.resolve(),
    )
    result = work_dir / "output" / "local" / f"{sized.stem}_이미지완료.xlsx"
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f".{output.name}.partial")
    shutil.copyfile(result, partial)
    partial.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    input_date = input("작업 날짜(YYMMDD): ").strip()
    # 실행 폴더는 다른 단계와 같이 run_module이 환경변수로 넘긴다.
    run_paths = PipelineRunPaths(
        input_date=input_date,
        run_number=int(os.environ[ENV_RUN_NUMBER]),
        output_dir=Path(os.environ[ENV_OUTPUT_DIR]),
        media_dir=Path(os.environ[ENV_MEDIA_DIR]),
    )
    artifacts = build_expected_run_artifacts(run_paths)
    output = artifacts["thumbnail_excel"]
    if output.exists() and not args.overwrite:
        raise FileExistsError(f"결과가 이미 있습니다. --overwrite로 다시 실행하세요: {output}")
    insert_thumbnails(
        artifacts["llm_completed_excel"], output, run_paths.output_dir / "thumbnail_work"
    )


if __name__ == "__main__":
    main()
