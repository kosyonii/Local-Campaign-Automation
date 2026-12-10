import json
import re
import time
from urllib.parse import urlsplit

from pipeline_management.pipeline_run_paths import PAYLOAD_DIR
from pipeline_management.sprinklr_rate_limiter import fetch_sprinklr_data_with_retry

X_SNOWFLAKE_EPOCH_MS = 1288834974657
X_POST_PATH = re.compile(r"/([A-Za-z0-9_]{1,15})/status/([0-9]+)(?:/.*)?")
X_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
REPLY_PAYLOAD = PAYLOAD_DIR / "payload_3_1_partner_x.json"


def parse_x_post_url(value: object) -> tuple[str, str] | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        url = urlsplit(text if "://" in text else f"https://{text}")
    except ValueError:
        return None
    match = X_POST_PATH.fullmatch(url.path)
    if url.scheme not in {"http", "https"} or url.hostname not in X_HOSTS or not match:
        return None
    handle, post_id = match.groups()
    if handle.casefold() == "i":
        return None
    return handle.casefold(), post_id


def select_consumer_reply(
    rows: list, headings: list[str], parent: tuple[str, str]
) -> str | None:
    permalink_index = headings.index("PERMALINK_2")
    for row in rows:
        if not isinstance(row, list) or permalink_index >= len(row):
            continue
        permalink = row[permalink_index]
        reply = parse_x_post_url(permalink)
        if reply is None or reply[0] == parent[0] or reply[1] == parent[1]:
            continue
        return f"https://x.com/{reply[0]}/status/{reply[1]}"
    return None


def extract_sprinklr_x_reply_url(post_url: str) -> str | None:
    parent = parse_x_post_url(post_url)
    if parent is None:
        return None
    _, post_id = parent
    start_ms = (int(post_id) >> 22) + X_SNOWFLAKE_EPOCH_MS
    end_ms = time.time_ns() // 1_000_000
    if start_ms >= end_ms:
        return None

    from data_collection.sprinklr_export_excel import (
        ACCESS_TOKEN,
        API_KEY,
        ENDPOINT,
        RATE_LIMITER,
        SPRINKLR_BASE_URL,
    )

    payload = json.loads(REPLY_PAYLOAD.read_text(encoding="utf-8-sig"))
    payload["filters"] = [
        item for item in payload["filters"]
        if item["dimensionName"] in {"QUERY", "LISTENING_MEDIA_TYPE"}
    ]
    query_filter = next(item for item in payload["filters"] if item["dimensionName"] == "QUERY")
    query_filter["values"] = [f'replyToSnId:"{post_id}"']
    payload.update(startTime=start_ms, endTime=end_ms, page=0)

    while True:
        result = fetch_sprinklr_data_with_retry(
            SPRINKLR_BASE_URL, ENDPOINT, API_KEY, ACCESS_TOKEN, payload,
            rate_limiter=RATE_LIMITER, request_label="X reply lookup",
        ).response_json
        if result.get("errors"):
            raise RuntimeError("Sprinklr X reply lookup returned errors")
        data = result.get("data") or {}
        rows = data.get("rows") or []
        if not rows:
            return None
        reply = select_consumer_reply(rows, data.get("headings") or [], parent)
        if reply is not None or not data.get("hasMore"):
            return reply
        payload["page"] += 1
