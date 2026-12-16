"""차수별 status.json: 단계 완료, 시도, 실패 이력의 유일한 기록."""

from __future__ import annotations

import json
import threading
from datetime import datetime

from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import storage

from .pipeline_service import PIPELINE_MODULES

STATUS_NAME = "status.json"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
INTERRUPTED_REASON = "원인 기록 없이 중단"


class RunTakenOver(RuntimeError):
    """다른 실행이 이 차수의 status.json을 갱신한 경우."""


class RunState:
    def __init__(
        self, bucket: storage.Bucket, prefix: str, number: int, data: dict, generation: int
    ) -> None:
        self.number = number
        self.path = f"{prefix}/runs/{number:02d}"
        self.data = data
        self.lock = threading.RLock()
        self._bucket = bucket
        self._generation = generation

    def save(self) -> None:
        with self.lock:
            blob = self._bucket.blob(f"{self.path}/{STATUS_NAME}")
            try:
                blob.upload_from_string(
                    json.dumps(self.data, ensure_ascii=False),
                    content_type="application/json",
                    if_generation_match=self._generation,
                )
            except PreconditionFailed as exc:
                raise RunTakenOver(f"다른 실행이 넘겨받은 차수입니다: {self.path}") from exc
            self._generation = blob.generation


def _new_stage() -> dict:
    return {
        "state": "pending",
        "attempts": 0,
        "started_at": None,
        "finished_at": None,
        "result": None,
        "files": [],
    }


def _new_data(execution: str) -> dict:
    return {
        "version": 1,
        "execution": execution,
        # 이 차수를 맡았던 실행 전체. 넘겨받힌 실행의 재시도를 알아보는 데 쓴다.
        "executions": [execution],
        "attempt": 0,
        "attempt_started_at": None,
        "state": "running",
        "summary": "",
        "files": [],
        "stages": {
            module: _new_stage() for module in PIPELINE_MODULES
        },
        "failures": [],
    }


def run_numbers(bucket: storage.Bucket, prefix: str) -> list[int]:
    runs_prefix = f"{prefix}/runs/"
    return sorted(
        {
            int(blob.name.removeprefix(runs_prefix).split("/", 1)[0])
            for blob in bucket.list_blobs(prefix=runs_prefix)
        }
    )


def create_run(bucket: storage.Bucket, prefix: str, execution: str) -> RunState:
    number = max(run_numbers(bucket, prefix), default=0) + 1
    while True:
        data = _new_data(execution)
        blob = bucket.blob(f"{prefix}/runs/{number:02d}/{STATUS_NAME}")
        try:
            # 번호 예약과 첫 기록을 한 번에 한다.
            blob.upload_from_string(
                json.dumps(data, ensure_ascii=False),
                content_type="application/json",
                if_generation_match=0,
            )
        except PreconditionFailed:
            number += 1
        else:
            return RunState(bucket, prefix, number, data, blob.generation)


def load_run(bucket: storage.Bucket, prefix: str, number: int) -> RunState | None:
    blob = bucket.blob(f"{prefix}/runs/{number:02d}/{STATUS_NAME}")
    try:
        blob.reload()
    except NotFound:
        return None
    generation = blob.generation
    data = json.loads(blob.download_as_text(if_generation_match=generation))
    # 단계가 추가되기 전에 저장한 차수도 이어서 실행할 수 있게 한다.
    for module in PIPELINE_MODULES:
        data["stages"].setdefault(module, _new_stage())
    return RunState(bucket, prefix, number, data, generation)


def find_run(bucket: storage.Bucket, prefix: str, execution: str) -> RunState | None:
    for number in reversed(run_numbers(bucket, prefix)):
        state = load_run(bucket, prefix, number)
        if state is not None and execution in state.data["executions"]:
            return state
    return None


def _failure(attempt: int, module: str | None, started_at: str | None, error_type: str | None, reason: str) -> dict:
    return {
        "attempt": attempt,
        "module": module,
        "started_at": started_at,
        "error_type": error_type,
        "reason": reason,
    }


def start_attempt(state: RunState, execution: str, now: datetime) -> None:
    with state.lock:
        data = state.data
        # 이전 시도가 기록 없이 죽었으면 실행 중으로 남은 단계가 있다.
        for module, stage in data["stages"].items():
            if stage["state"] == "running":
                stage["state"] = "failed"
                data["failures"].append(
                    _failure(data["attempt"], module, stage["started_at"], None, INTERRUPTED_REASON)
                )
        data["attempt"] += 1
        data["attempt_started_at"] = now.strftime(TIME_FORMAT)
        data["execution"] = execution
        if execution not in data["executions"]:
            data["executions"].append(execution)
        state.save()


def taken_over(state: RunState, execution: str) -> bool:
    """이 실행이 맡았던 차수를 다른 실행이 넘겨받았는지."""
    return execution in state.data["executions"] and state.data["execution"] != execution


def stage_started(state: RunState, module: str, now: datetime) -> None:
    with state.lock:
        stage = state.data["stages"][module]
        stage.update(
            state="running",
            attempts=stage["attempts"] + 1,
            started_at=now.strftime(TIME_FORMAT),
            finished_at=None,
            result=None,
            files=[],
        )
        state.save()


def stage_done(state: RunState, module: str, now: datetime, result: str | None, files: list[str]) -> None:
    with state.lock:
        state.data["stages"][module].update(
            state="done", finished_at=now.strftime(TIME_FORMAT), result=result, files=files
        )
        state.save()


def stage_result(state: RunState, module: str, result: str) -> None:
    with state.lock:
        state.data["stages"][module]["result"] = result
        state.save()


def stage_failed(
    state: RunState, module: str | None, now: datetime, error_type: str, reason: str
) -> None:
    with state.lock:
        data = state.data
        started_at = data["attempt_started_at"]
        if module is not None:
            stage = data["stages"][module]
            stage.update(state="failed", finished_at=now.strftime(TIME_FORMAT))
            started_at = stage["started_at"]
        data["failures"].append(_failure(data["attempt"], module, started_at, error_type, reason))
        state.save()
