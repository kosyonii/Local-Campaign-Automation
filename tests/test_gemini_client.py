import pytest
from google import genai

from pipeline_management import gemini_client


@pytest.fixture
def client_options(monkeypatch):
    captured = {}
    monkeypatch.setattr(gemini_client, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(genai, "Client", lambda **options: captured.update(options))
    for name in (
        "GEMINI_API_KEY",
        "GOOGLE_GENAI_USE_ENTERPRISE",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_LOCATION",
    ):
        monkeypatch.delenv(name, raising=False)
    return captured


def test_uses_api_key_by_default(client_options, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "key")

    gemini_client.create_genai_client()

    assert client_options == {"api_key": "key", "enterprise": False}


def test_uses_vertex_without_api_key_when_enabled(client_options, monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "project")

    gemini_client.create_genai_client()

    assert client_options == {"enterprise": True, "project": "project", "location": "global"}


def test_vertex_location_can_be_overridden(client_options, monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us")

    gemini_client.create_genai_client()

    assert client_options["location"] == "us"


def test_auth_label_reports_api_key_by_default(client_options):
    assert gemini_client.auth_label() == "Gemini API key"


def test_auth_label_reports_vertex_project_and_location(client_options, monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "project")

    assert gemini_client.auth_label() == "Vertex AI (project=project, location=global)"
