from types import SimpleNamespace

import pytest

from data_collection import comment_extractor, sprinklr_x_replies


@pytest.mark.parametrize("interactive_login", [True, False], ids=["local", "cloud"])
def test_x_lookup_skips_author_and_writes_reply(monkeypatch, interactive_login):
    parent = "2129772940178932100"
    pages = []

    def fetch(_base_url, _endpoint, _api_key, _access_token, payload, **_kwargs):
        page = payload["page"]
        pages.append(page)
        assert any(
            item.get("values") == [f'replyToSnId:"{parent}"']
            for item in payload["filters"]
        )
        assert all(item["dimensionName"] != "SN_MESSAGE_TYPE" for item in payload["filters"])
        rows = [
            ["twitter.com/SAMSUNGjpn/status/2129773070567285125"],
            ["x.com/i/web/status/2129773070567285126"],
        ] if page == 0 else [["twitter.com/another_user/status/2129773070567285127"]]
        return SimpleNamespace(response_json={
            "data": {"headings": ["PERMALINK_2"], "rows": rows, "hasMore": page == 0},
        })

    monkeypatch.setattr(comment_extractor, "INTERACTIVE_LOGIN", interactive_login)
    monkeypatch.setattr(sprinklr_x_replies, "fetch_sprinklr_data_with_retry", fetch)
    post_url = f"https://x.com/SamsungJPN/status/{parent}"
    cell = comment_extractor.build_url_cell_value(
        "X", post_url, session=comment_extractor.CommentExtractorSession(),
    )

    assert pages == [0, 1]
    assert cell == f"{post_url}\nhttps://x.com/another_user/status/2129773070567285127"
