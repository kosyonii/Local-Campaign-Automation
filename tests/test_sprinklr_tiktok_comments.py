from types import SimpleNamespace

from openpyxl import Workbook
import pytest

from data_collection.comment_extractor import CommentExtractorSession
from data_collection.consumer_reaction_url import process_reaction_sheet
from pipeline_management import sprinklr_rate_limiter


def test_tiktok_reaction_sheet_queries_zero_count_and_skips_self_comments(monkeypatch):
    video_id = "7714082026982313229"
    post_url = f"https://www.tiktok.com/@hannahstocking/video/{video_id}"
    pages = []

    def comment(comment_id, parent_id, author):
        return [{
            "snMsgId": comment_id,
            "parentSnMsgId": parent_id,
            "senderProfile": {"screenName": author},
        }]

    def fetch(_base, _endpoint, _key, _token, payload, **_kwargs):
        filters = {item["dimensionName"]: item["values"] for item in payload["filters"]}
        assert filters == {
            "QUERY": [f'engagingWithConversationId:"{video_id}"'],
            "LISTENING_MEDIA_TYPE": ["TIKTOK"],
        }
        page = payload["page"]
        pages.append(page)
        if page == 0:
            rows = [
                comment("1", video_id, "@HannahStocking"),
                comment("2", "123", "another_user"),
                comment("3", video_id, None),
            ]
        else:
            rows = [comment("7714082498078851862", video_id, "elliebarker..x")]
        return SimpleNamespace(response_json={"data": {"rows": rows, "hasMore": page == 0}})

    monkeypatch.setattr(sprinklr_rate_limiter, "fetch_sprinklr_data_with_retry", fetch)
    monkeypatch.setattr(
        CommentExtractorSession, "start", lambda _: pytest.fail("TikTok started Playwright")
    )
    sheet = Workbook().active
    sheet.append(["Channel", "URL", "COMMENTS_COUNT"])
    sheet.append(["TT", post_url, 0])

    with CommentExtractorSession() as session:
        assert process_reaction_sheet(sheet, session) == (1, 1)

    assert pages == [0, 1]
    assert sheet["B2"].value == f"{post_url}\n{post_url}?cid=NzcxNDA4MjQ5ODA3ODg1MTg2Mg"
