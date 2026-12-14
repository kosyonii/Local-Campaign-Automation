from pathlib import Path
from threading import Lock

import pytest
from google.api_core.exceptions import NotFound, PreconditionFailed
from slack_sdk.errors import SlackApiError
from slack_sdk.web import SlackResponse

from pipeline_management import weekly_batch


class FakeBlob:
    def __init__(self, store, name, generations=None, lock=None):
        self.store, self.name = store, name
        self.generations = generations if generations is not None else {}
        self.lock = lock if lock is not None else Lock()
        self.generation = None

    def exists(self):
        return self.name in self.store

    def upload_from_filename(self, path, **kwargs):
        self.upload_from_string(Path(path).read_bytes(), **kwargs)

    def download_to_filename(self, path):
        if self.name not in self.store:
            raise NotFound(self.name)
        data = self.store[self.name]
        Path(path).write_bytes(data.encode() if isinstance(data, str) else data)

    def delete(self):
        with self.lock:
            if self.name not in self.store:
                raise NotFound(self.name)
            del self.store[self.name]
            self.generations.pop(self.name, None)

    def reload(self):
        with self.lock:
            if self.name not in self.store:
                raise NotFound(self.name)
            self.generation = self.generations.get(self.name, 1)

    def download_as_text(self, if_generation_match=None):
        with self.lock:
            if self.name not in self.store:
                raise NotFound(self.name)
            if if_generation_match is not None and if_generation_match != self.generations.get(self.name, 1):
                raise PreconditionFailed(self.name)
            return self.store[self.name]

    def upload_from_string(self, data, **kwargs):
        with self.lock:
            current = self.generations.get(self.name, 1) if self.name in self.store else 0
            expected = kwargs.get("if_generation_match")
            if expected is not None and expected != current:
                raise PreconditionFailed(self.name)
            self.store[self.name] = data
            self.generation = self.generations[self.name] = current + 1


class FakeBucket:
    def __init__(self):
        self.store = {}
        self.generations = {}
        self.lock = Lock()

    def blob(self, name):
        return FakeBlob(self.store, name, self.generations, self.lock)

    def list_blobs(self, prefix):
        return [self.blob(name) for name in list(self.store) if name.startswith(prefix)]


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


@pytest.mark.parametrize("operation", ["chat_postMessage", "files_upload_v2"])
def test_uncertain_slack_send_is_not_repeated(slack, monkeypatch, tmp_path, operation):
    bucket = FakeBucket()
    send = getattr(slack, operation)

    def disconnect_after_send(**kwargs):
        send(**kwargs)
        raise ConnectionError("response lost")

    monkeypatch.setattr(slack, operation, disconnect_after_send)
    args = (bucket, "run/01", {"report.xlsx": tmp_path / "report.xlsx"}, "summary", ["U1"], "token")
    with pytest.raises(ConnectionError):
        weekly_batch.send_report(*args)
    with pytest.raises(RuntimeError, match="Slack 발송 확인 필요"):
        weekly_batch.send_report(*args)
    assert slack.messages == ["D-U1"]
    assert len(slack.uploads) == (operation == "files_upload_v2")


def slack_error(status, error):
    response = SlackResponse(
        client=None, http_verb="POST", api_url="https://slack.com/api/x", req_args={},
        data={"ok": False, "error": error}, headers={}, status_code=status,
    )
    return SlackApiError(error, response)


@pytest.mark.parametrize("operation", ["chat_postMessage", "files_upload_v2"])
@pytest.mark.parametrize(
    "status, error, resendable",
    [
        (200, "missing_scope", True),
        (200, "channel_not_found", True),
        (429, "ratelimited", True),
        (200, "internal_error", False),
        (200, "fatal_error", False),
        (200, "request_timeout", False),
        (200, "service_unavailable", False),
        (503, "service_unavailable", False),
    ],
)
def test_resend_is_allowed_only_after_definite_rejection(
    slack, monkeypatch, tmp_path, operation, status, error, resendable
):
    bucket = FakeBucket()
    send = getattr(slack, operation)

    def reject(**kwargs):
        raise slack_error(status, error)

    monkeypatch.setattr(slack, operation, reject)
    args = (bucket, "run/01", {"report.xlsx": tmp_path / "report.xlsx"}, "summary", ["U1"], "token")
    with pytest.raises(SlackApiError):
        weekly_batch.send_report(*args)

    monkeypatch.setattr(slack, operation, send)
    if resendable:
        weekly_batch.send_report(*args)
        assert slack.messages == ["D-U1"]
        assert slack.uploads == [("D-U1", "report.xlsx")]
    else:
        with pytest.raises(RuntimeError, match="Slack 발송 확인 필요"):
            weekly_batch.send_report(*args)
