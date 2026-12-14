"""플래그 게이트가 4단계 Gemini 설정을 현재 위치에서 불러오는지 확인한다."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data_processing import llm_analysis_pipeline as lap  # noqa: E402
from flagging import partner_gate, scope_gate  # noqa: E402
from flagging.schema import GateContext  # noqa: E402


class FakeTypes:
    @staticmethod
    def GenerateContentConfig(**kwargs):
        return kwargs


@pytest.mark.parametrize("gate", [scope_gate, partner_gate])
def test_gemini_judge_uses_pipeline_client(gate, monkeypatch):
    calls = []

    def fake_client():
        calls.append(True)
        return object(), FakeTypes

    monkeypatch.setattr(lap, "create_genai_client", fake_client)

    assert callable(gate.build_gemini_judge())
    assert calls == [True]


@pytest.mark.parametrize("gate", [scope_gate, partner_gate])
def test_default_workers_come_from_pipeline(gate, tmp_path):
    source = tmp_path / "in.xlsx"
    source.write_bytes(b"x")
    context = GateContext(source, tmp_path / "out.xlsx", use_llm=True, workers=None)

    gate.judge_with_checkpoint(
        [], context, gate.PIPELINE_CONFIG_PATH, judge=lambda query: None
    )
