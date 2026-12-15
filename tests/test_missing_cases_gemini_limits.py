"""누락 건 분석의 Gemini 기본 한도가 본 파이프라인과 같은지 확인한다."""

from __future__ import annotations

import importlib

from data_processing import llm_analysis_pipeline as main_pipeline
from missing_cases import llm_analysis_pipeline as missing_pipeline


def test_defaults_match_main_pipeline(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.delenv("GEMINI_MAX_OUTPUT_TOKENS", raising=False)
    monkeypatch.delenv("GEMINI_MAX_WORKERS", raising=False)
    missing = importlib.reload(missing_pipeline)
    main = importlib.reload(main_pipeline)

    assert (missing.MAX_OUTPUT_TOKENS, missing.GEMINI_MAX_WORKERS) == (32768, 3)
    assert (main.MAX_OUTPUT_TOKENS, main.GEMINI_MAX_WORKERS) == (32768, 3)
