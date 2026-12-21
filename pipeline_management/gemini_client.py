import os

from dotenv import load_dotenv

from .pipeline_run_paths import PROJECT_ROOT
from .settings import load_config_section


def gemini_thinking_config(model: str) -> dict | None:
    if model != "gemini-helium":
        return None
    return {"thinking_level": load_config_section("gemini")["thinking_level"]}


def gemini_api_key() -> str:
    load_dotenv(PROJECT_ROOT / ".env")
    return os.getenv("GEMINI_API_KEY", "").strip()


def use_vertex() -> bool:
    load_dotenv(PROJECT_ROOT / ".env")
    return os.getenv("GOOGLE_GENAI_USE_ENTERPRISE", "").strip().lower() == "true"


def _vertex_location() -> str:
    return os.getenv("GOOGLE_CLOUD_LOCATION", "global")


def auth_label() -> str:
    """실행 로그에 남길 인증 방식."""
    if not use_vertex():
        return "Gemini API key"
    project = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    return f"Vertex AI (project={project}, location={_vertex_location()})"


def create_genai_client():
    from google import genai
    from google.genai import types

    if use_vertex():
        # 인증은 실행 계정(ADC)을 사용하며 API 키는 필요 없다.
        return genai.Client(
            enterprise=True,  # Vertex AI를 가리키는 SDK 옵션 이름
            project=os.environ["GOOGLE_CLOUD_PROJECT"],
            location=_vertex_location(),
        ), types

    api_key = gemini_api_key()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY 환경변수를 설정하세요.")

    return genai.Client(api_key=api_key, enterprise=False), types
