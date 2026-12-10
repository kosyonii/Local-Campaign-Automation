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
