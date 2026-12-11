import json

import pytest

from pipeline_management import weekly_batch
from tests.test_weekly_slack_recipients import FakeBlob, FakeBucket, FakeSlack

PREFIX = "weekly/2026-12-09"


class Blob(FakeBlob):
    def upload_from_filename(self, path, **kwargs):
        self.store[self.name] = "file"

    def download_to_filename(self, path):
        path.write_text(self.store[self.name])


class Bucket(FakeBucket):
    def blob(self, name):
        return Blob(self.store, name)

    def list_blobs(self, prefix):
        return [Blob(self.store, name) for name in list(self.store) if name.startswith(prefix)]


@pytest.fixture
def env(monkeypatch):
    bucket, slack = Bucket(), FakeSlack()
    slack.texts = []

    def post(channel, text):
        slack.messages.append(channel)
        slack.texts.append(text)
        return {"ts": "1.0"}

    slack.chat_postMessage = post
    monkeypatch.setattr(weekly_batch, "create_slack_client", lambda token: slack)
    monkeypatch.setattr(weekly_batch.storage, "Client", lambda: type("C", (), {"bucket": lambda self, name: bucket})())
    monkeypatch.setattr(weekly_batch, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("CAMPAIGN_RESULT_BUCKET", "b")
    monkeypatch.setenv("SLACK_RECIPIENT_ID", "U1")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "t")

    def run(*flags):
        argv = ["weekly_batch", "--start", "2026-12-09 00:00:00", "--end", "2026-12-09 23:59:59", *flags]
        monkeypatch.setattr("sys.argv", argv)
        return weekly_batch.main()

    return bucket, slack, run


def test_collect_only_saves_results_without_slack(env, monkeypatch):
    bucket, slack, run = env
    monkeypatch.setattr(weekly_batch, "gemini_api_key", lambda: "")  # 실패해도 보내지 않는다.

    assert run("--collect-only") == 1
    assert f"{PREFIX}/runs/01/manifest.json" in bucket.store
    assert slack.messages == []


def test_deliver_sends_latest_published_run_once(env):
    bucket, slack, run = env
    for number in (1, 2):
        name = f"status_{number:02d}.xlsx"
        bucket.store[f"{PREFIX}/{name}"] = "file"
        bucket.store[f"{PREFIX}/runs/{number:02d}/manifest.json"] = json.dumps(
            {"files": [name], "summary": f"run {number}"}
        )
    bucket.store[f"{PREFIX}/runs/03/reservation.json"] = "{}"  # 끝나지 않은 실행

    assert run("--deliver") == 0
    assert run("--deliver") == 0
    assert slack.texts == ["run 2"]
    assert slack.uploads == [("D-U1", "status_02.xlsx")]


def test_deliver_without_results_notifies_and_fails(env):
    _, slack, run = env

    assert run("--deliver") == 1
    assert "수집 결과 없음" in slack.texts[0]
