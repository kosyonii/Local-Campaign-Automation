import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests
from requests.adapters import HTTPAdapter

from data_collection.media_extractor import MEDIA_HTTP_RETRY
from pipeline_management.weekly_batch import create_slack_client


@pytest.mark.parametrize(
    "statuses, expected_status, expected_calls",
    [
        ([503, 200], 200, 2),  # 일시 오류는 재시도 후 성공
        ([404], 404, 1),  # 영구 오류는 재시도하지 않음
        ([403], 403, 1),
        ([500], 500, 4),  # 최대 횟수 후 마지막 응답 반환
    ],
)
def test_media_download_retry(statuses, expected_status, expected_calls):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(1)
            self.send_response(statuses[min(len(calls), len(statuses)) - 1])
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with requests.Session() as session:
            session.trust_env = False
            retry = MEDIA_HTTP_RETRY.new(backoff_factor=0)
            session.mount("http://", HTTPAdapter(max_retries=retry))
            response = session.get(f"http://127.0.0.1:{server.server_port}/", timeout=5)
    finally:
        server.shutdown()
        server.server_close()

    assert response.status_code == expected_status
    assert len(calls) == expected_calls


def test_slack_client_retries_rate_limit_and_keeps_default_handlers():
    names = [type(handler).__name__ for handler in create_slack_client("xoxb-test").retry_handlers]
    assert "RateLimitErrorRetryHandler" in names
    assert "ConnectionErrorRetryHandler" in names
