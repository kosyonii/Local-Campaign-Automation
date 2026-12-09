import csv
import os
from collections.abc import Iterable, Mapping
from pathlib import Path

import yaml

from .pipeline_run_paths import PROJECT_ROOT

PIPELINE_CONFIG_PATH = PROJECT_ROOT / "config" / "pipeline.yaml"
TIMING_CSV_NAME = "timings.csv"
TIMING_COLUMNS = (
    "event", "module_name", "run_label", "started_at_utc",
    "finished_at_utc", "elapsed_seconds", "return_code",
    "channel", "url", "extracted", "error",
)


def append_timing_rows(
    output_dir: Path,
    rows: Iterable[Mapping[str, object]],
) -> Path | None:
    with PIPELINE_CONFIG_PATH.open(encoding="utf-8") as config_file:
        options = yaml.safe_load(config_file)
    write_csv = options.get("write_timing_csv", True)
    if not isinstance(write_csv, bool):
        raise ValueError("write_timing_csv must be true or false")
    if not write_csv:
        return None

    csv_path = output_dir / TIMING_CSV_NAME
    # The pipeline and the comment subprocess can finish at the same time.
    # Lock the CSV itself so both writers share one header and append safely.
    with csv_path.open(
        "a+", newline="", encoding="utf-8-sig",
    ) as csv_file:
        csv_file.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(csv_file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(csv_file.fileno(), fcntl.LOCK_EX)

        csv_file.seek(0, os.SEEK_END)
        writer = csv.DictWriter(csv_file, fieldnames=TIMING_COLUMNS)
        if csv_file.tell() == 0:
            writer.writeheader()
        writer.writerows(rows)
        # Closing the handle flushes the CSV and releases the OS lock.
    return csv_path
