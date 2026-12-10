import pytest
from google.api_core.exceptions import NotFound

from pipeline_management import weekly_batch


class FakeBlob:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def download_as_text(self):
        if self.name not in self.store:
            raise NotFound(self.name)
        return self.store[self.name]

    def upload_from_string(self, data, **kwargs):
        self.store[self.name] = data


class FakeBucket:
    def __init__(self):
        self.store = {}

    def blob(self, name):
        return FakeBlob(self.store, name)


class FakeSlack:
    def __init__(self):
        self.failing = set()
        self.messages = []
        self.uploads = []

    def conversations_open(self, users):
        if users in self.failing:
            raise RuntimeError(users)
        return {"channel": {"id": f"D-{users}"}}

    def chat_postMessage(self, channel, text):
        self.messages.append(channel)
        return {"ts": "1.0"}

    def files_upload_v2(self, channel, title, **kwargs):
        self.uploads.append((channel, title))


@pytest.fixture
def slack(monkeypatch):
    client = FakeSlack()
    monkeypatch.setattr(weekly_batch, "create_slack_client", lambda token: client)
    return client


def test_parse_recipients_splits_commas_and_drops_blanks():
    assert weekly_batch.parse_recipients(" U1, U2 ,,U1 ") == ["U1", "U2"]
    with pytest.raises(ValueError):
        weekly_batch.parse_recipients(" , ")


def test_each_recipient_gets_own_dm_and_failure_does_not_block_others(slack, tmp_path):
    bucket = FakeBucket()
    files = {"report.xlsx": tmp_path / "report.xlsx"}
    slack.failing = {"U1"}

    with pytest.raises(RuntimeError):
        weekly_batch.send_report(bucket, "run/01", files, "summary", ["U1", "U2"], "token")
    assert slack.messages == ["D-U2"]
    assert slack.uploads == [("D-U2", "report.xlsx")]

    # 재전송하면 못 받은 사람에게만 보낸다.
    slack.failing = set()
    weekly_batch.send_report(bucket, "run/01", files, "summary", ["U1", "U2"], "token")
    assert slack.messages == ["D-U2", "D-U1"]
    assert slack.uploads == [("D-U2", "report.xlsx"), ("D-U1", "report.xlsx")]
