import os

from dotenv import load_dotenv

from .pipeline_run_paths import PROJECT_ROOT


def gemini_api_key() -> str:
    load_dotenv(PROJECT_ROOT / ".env")
    return os.getenv("GEMINI_API_KEY", "").strip()


def create_genai_client():
    from google import genai
    from google.genai import types

    api_key = gemini_api_key()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY 환경변수를 설정하세요.")

    return genai.Client(api_key=api_key, enterprise=False), types
