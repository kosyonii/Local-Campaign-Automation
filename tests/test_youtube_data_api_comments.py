import io
import json
from urllib.parse import parse_qs, urlsplit

from openpyxl import Workbook

from data_collection import comment_extractor
from data_collection.consumer_reaction_url import process_reaction_sheet


def test_youtube_reaction_uses_data_api_and_selects_external_comment(monkeypatch):
    video_id = "AbC123xyz00"
    post_url = f"https://www.youtube.com/shorts/{video_id}"
    requests = []

    def comment(comment_id, author):
        snippet = {"authorChannelId": {"value": author}} if author else {}
        return {"snippet": {"topLevelComment": {"id": comment_id, "snippet": snippet}}}

    def open_api(request, *, timeout):
        path = urlsplit(request.full_url)
        assert path.hostname == "youtube.googleapis.com"
        assert request.get_header("X-goog-api-key") == "test-key"
        assert "key" not in parse_qs(path.query)
        resource = path.path.rsplit("/", 1)[-1]
        requests.append(resource)
        if resource == "videos":
            assert parse_qs(path.query)["id"] == [video_id]
            rows = [{"snippet": {"channelId": "owner"}}]
        else:
            assert resource == "commentThreads"
            assert parse_qs(path.query)["videoId"] == [video_id]
            assert parse_qs(path.query)["maxResults"] == ["50"]
            rows = [comment("unknown", None), comment("self", "owner"), comment("external", "viewer")]
        return io.BytesIO(json.dumps({"items": rows}).encode())

    monkeypatch.setenv("YOUTUBE_DATA_API_KEY", "test-key")
    monkeypatch.setattr(comment_extractor, "urlopen", open_api)

    sheet = Workbook().active
    sheet.append(["Channel", "URL"])
    sheet.append(["YT", post_url])
    with comment_extractor.CommentExtractorSession() as session:
        assert process_reaction_sheet(sheet, session) == (1, 1)

    assert requests == ["videos", "commentThreads"]
    assert sheet["B2"].value == f"{post_url}\nhttps://www.youtube.com/watch?v={video_id}&lc=external"


def _http_error(code, reason=None):
    from urllib.error import HTTPError

    body = {"error": {"errors": [{"reason": reason}] if reason else []}}
    return HTTPError("https://example", code, "err", {}, io.BytesIO(json.dumps(body).encode()))


def _scripted_urlopen(outcomes, calls):
    def open_api(request, *, timeout):
        calls.append(1)
        outcome = outcomes[min(len(calls) - 1, len(outcomes) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        return io.BytesIO(json.dumps(outcome).encode())

    return open_api


def test_youtube_api_retries_transient_errors_then_succeeds(monkeypatch):
    calls = []
    outcomes = [_http_error(503), TimeoutError("timed out"), _http_error(403, "rateLimitExceeded"), {"items": []}]
    monkeypatch.setattr(comment_extractor, "urlopen", _scripted_urlopen(outcomes, calls))
    monkeypatch.setattr(comment_extractor.time, "sleep", lambda _: None)

    assert comment_extractor._fetch_youtube_data("videos", "k", id="x") == {"items": []}
    assert len(calls) == 4


def test_youtube_api_does_not_retry_permanent_errors(monkeypatch):
    import pytest

    for code, reason in [(403, "quotaExceeded"), (403, "commentsDisabled"), (400, "keyInvalid")]:
        calls = []
        monkeypatch.setattr(comment_extractor, "urlopen", _scripted_urlopen([_http_error(code, reason)], calls))
        monkeypatch.setattr(comment_extractor.time, "sleep", lambda _: None)
        with pytest.raises(RuntimeError, match=reason):
            comment_extractor._fetch_youtube_data("videos", "k", id="x")
        assert len(calls) == 1


def test_youtube_api_gives_up_after_max_retries(monkeypatch):
    import pytest

    calls = []
    monkeypatch.setattr(comment_extractor, "urlopen", _scripted_urlopen([_http_error(500)], calls))
    monkeypatch.setattr(comment_extractor.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        comment_extractor._fetch_youtube_data("videos", "k", id="x")
    assert len(calls) == comment_extractor.YOUTUBE_API_MAX_RETRIES + 1


def test_youtube_comments_disabled_is_no_comment_not_error(monkeypatch):
    video = {"items": [{"snippet": {"channelId": "owner"}}]}
    calls = []
    monkeypatch.setenv("YOUTUBE_DATA_API_KEY", "k")
    monkeypatch.setattr(
        comment_extractor, "urlopen",
        _scripted_urlopen([video, _http_error(403, "commentsDisabled")], calls),
    )
    monkeypatch.setattr(comment_extractor.time, "sleep", lambda _: None)

    assert comment_extractor.extract_youtube_comment_url("https://youtu.be/AbC123xyz00") is None
    assert len(calls) == 2
