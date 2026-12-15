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
X_POST_MESSAGE_TYPE = 2
X_REPLY_MESSAGE_TYPE = 4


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
    rows: list, headings: list[str], parent: tuple[str, str], *, related: bool = False
) -> str | None:
    permalink_index = headings.index("PERMALINK_2")
    message_index = headings.index("ES_MESSAGE_ID_0") if related else None
    for row in rows:
        if not isinstance(row, list) or permalink_index >= len(row):
            continue
        permalink = row[permalink_index]
        reply = parse_x_post_url(permalink)
        if reply is None or reply[0] == parent[0] or reply[1] == parent[1]:
            continue
        if message_index is not None:
            message = row[message_index] if message_index < len(row) else None
            if not isinstance(message, dict) or not references_x_post(message, parent[1]):
                continue
        return f"https://x.com/{reply[0]}/status/{reply[1]}"
    return None


def references_x_post(message: dict, post_id: str) -> bool:
    message_type = message.get("messageType")
    if message_type not in (X_POST_MESSAGE_TYPE, X_REPLY_MESSAGE_TYPE):
        return False
    if message_type == X_REPLY_MESSAGE_TYPE and str(message.get("parentSnMsgId")) == post_id:
        return True
    for media in message.get("mediaList") or []:
        if isinstance(media, dict):
            linked_post = parse_x_post_url(media.get("source"))
            if linked_post and linked_post[1] == post_id:
                return True
    return False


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
    payload.update(startTime=start_ms, endTime=end_ms)

    for query, related in ((f'replyToSnId:"{post_id}"', False), (f"engagingWithGuid: {post_id}", True)):
        query_filter["values"] = [query]
        payload["page"] = 0
        while True:
            result = fetch_sprinklr_data_with_retry(
                SPRINKLR_BASE_URL, ENDPOINT, API_KEY, ACCESS_TOKEN, payload,
                rate_limiter=RATE_LIMITER, request_label="X reaction lookup",
            ).response_json
            if result.get("errors"):
                raise RuntimeError("Sprinklr X reaction lookup returned errors")
            data = result.get("data") or {}
            rows = data.get("rows") or []
            if not rows:
                break
            reply = select_consumer_reply(rows, data.get("headings") or [], parent, related=related)
            if reply is not None:
                return reply
            if not data.get("hasMore"):
                break
            payload["page"] += 1
    return None
