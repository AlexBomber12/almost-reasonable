"""Synthetic Graph data, no account, HTTP or model credentials."""

from datetime import timedelta
import json
import runpy
import sys
import pytest
from app.habitat import Habitat, LabError
from app.habitat_feed import poll, main, fetch
from tests.test_habitat import NOW, Agent


@pytest.fixture
def setup(tmp_path):
    h = Habitat.create(tmp_path / "lab")
    with h._open() as db, db:
        db.execute("INSERT INTO archive VALUES('journal.test',1)")
    h.enqueue("public", "12", "post", "Original", source="inherited:threads:12:stamp")
    p = tmp_path / "credentials.json"
    p.write_text(
        json.dumps(
            dict(
                account="journal.test",
                uid="55",
                token="synthetic",
                since=NOW.isoformat(),
                expires=(NOW + timedelta(days=60)).isoformat(),
            )
        )
    )
    p.chmod(0o600)
    return h, p


def row(event="81", **kw):
    return (
        dict(
            id=event,
            timestamp=NOW.isoformat(),
            username="reader",
            text="Why?",
            root_post={"id": "12"},
            replied_to={"id": "23"},
            is_reply_owned_by_me=False,
            hide_status="NOT_HUSHED",
        )
        | kw
    )


class API:
    def __init__(self):
        self.calls = []
        self.profile = dict(id="55", username="journal.test")
        self.page = dict(data=[row()])
        self.mentions = dict(data=[])

    def __call__(self, path, token, params):
        self.calls.append((path, token, params.copy()))
        if path == "refresh_access_token":
            return dict(access_token="renewed", expires_in=5184000)
        if path == "v1.0/me":
            return self.profile
        if path.endswith("mentions"):
            return self.mentions
        assert path == "v1.0/12/conversation"
        if "after" in params:
            return dict(data=[])
        return self.page


def test_public_intake_is_durable_and_filtered(setup):
    h, p = setup
    api = API()
    api.page = dict(
        data=[
            row(),
            row("82", is_reply_owned_by_me=True),
            row("83", timestamp=(NOW - timedelta(seconds=1)).isoformat()),
            row("84", text=""),
            row("91", hide_status="HIDDEN"),
            row("92", username=None),
            row("85", root_post={"id": "99"}),
            row("86", timestamp="bad"),
            row("87", text="x" * 3000),
        ],
        paging=dict(cursors=dict(after="opaque"), next="https://invalid.example"),
    )
    api.mentions = dict(
        data=[
            row(),
            row("88", username="journal.test"),
            dict(id="89", username="reader", timestamp=NOW.isoformat(), text="Mention"),
        ]
    )
    result = poll(h, p, NOW, api)
    assert result["accepted"] == 2 and result["held"] == 3
    assert api.calls[2][2]["after"] == "opaque"
    second = poll(Habitat(h.root), p, NOW, api)
    assert second["accepted"] == 0 and second["seen"] == 2
    assert h.status()["queued"] == 2
    agent = Agent()
    h.cycle(NOW, agent)
    frame = agent.frames[0]
    assert frame["scope"] == "public" and "synthetic" not in str(frame)
    assert any(e["text"] == "Original" for e in frame["sources"])


def test_stop_account_and_renewal(setup):
    h, p = setup
    api = API()
    h.stop(True)
    with pytest.raises(LabError):
        poll(h, p, NOW, api)
    assert not api.calls
    h.stop(False)
    api.profile["id"] = "77"
    with pytest.raises(ValueError):
        poll(h, p, NOW, api)
    assert len(api.calls) == 1
    api.profile["id"] = "55"
    assert poll(h, p, NOW + timedelta(days=53), api)["renewed"]
    assert json.loads(p.read_text())["token"] == "renewed"
    assert api.calls[-1][1] == "renewed"
    with pytest.raises(ValueError):
        poll(h, p, NOW + timedelta(days=150), api)


def test_stop_in_flight(setup):
    h, p = setup

    def halt(*args):
        h.stop(True)
        h.stop(False)
        return API()(*args)

    with pytest.raises(LabError):
        poll(h, p, NOW, halt)
    assert not h.status()["queued"]


def test_bad_pages_and_duplicates(setup):
    h, p = setup
    api = API()
    api.page = dict(data=[], paging=dict(next="bogus"))
    assert poll(h, p, NOW, api)["partial"] == 1
    api.page = dict(data=None)
    assert poll(h, p, NOW, api)["partial"] == 1
    api.page = dict(data=[row("81"), row("81", text="changed")])
    assert poll(h, p, NOW, api)["held"] == 1


def test_http(monkeypatch):
    class Stub:
        status = 200
        body = b'{"ok":1}'

        def request(self, method, path, headers):
            assert method == "GET"
            if "refresh_access_token" in path:
                assert "access_token=synthetic" in path
            else:
                assert "synthetic" not in path
                assert headers["Authorization"] == "Bearer synthetic"

        def getresponse(self):
            return self

        def read(self, n):
            return self.body

        def close(self):
            pass

    s = Stub()
    monkeypatch.setattr("app.habitat_feed.HTTPSConnection", lambda *a, **kw: s)
    assert fetch("v1.0/me", "synthetic", {}) == {"ok": 1}
    assert fetch("refresh_access_token", "synthetic", {}) == {"ok": 1}
    s.status = 401
    with pytest.raises(ValueError):
        fetch("v1.0/me", "synthetic", {})
    s.status = 200
    s.body = b"x" * 2100000
    with pytest.raises(ValueError):
        fetch("v1.0/me", "synthetic", {})


def test_cli(setup, monkeypatch, capsys):
    h, p = setup
    args = [str(h.root), str(p)]
    monkeypatch.setattr(
        "app.habitat_feed.poll", lambda *a: dict(accepted=0, partial=0, held=0)
    )
    assert main(args) == 0

    def failed(*a):
        raise OSError("synthetic")

    monkeypatch.setattr("app.habitat_feed.poll", failed)
    assert main(args) == 1
    monkeypatch.setattr("app.habitat_feed.time.sleep", lambda n: sys.exit(7))
    with pytest.raises(SystemExit):
        main(args + ["--watch"])
    assert "synthetic" not in capsys.readouterr().out
    monkeypatch.delitem(sys.modules, "app.habitat_feed")
    monkeypatch.setattr(sys, "argv", ["feed", "--help"])
    with pytest.raises(SystemExit):
        runpy.run_module("app.habitat_feed", run_name="__main__")


def test_page_cap_and_secret_rotation_guard(setup):
    h, p = setup
    api = API()

    def endless(path, token, params):
        if path.endswith("conversation"):
            return dict(data=[], paging=dict(cursors=dict(after="cursor")))
        return api(path, token, params)

    assert poll(h, p, NOW, endless)["partial"] == 1
    old = p.read_bytes()

    def wrong(path, token, params):
        if token == "renewed":
            return dict(id="99", username="journal.test")
        return api(path, token, params)

    with pytest.raises(ValueError):
        poll(h, p, NOW + timedelta(days=54), wrong)
    assert p.read_bytes() == old


def test_stop_after_last_request_and_malformed_items(setup):
    h, p = setup
    api = API()

    def changed(path, token, params):
        if path.endswith("mentions"):
            h.stop(True)
            h.stop(False)
        return api(path, token, params)

    with pytest.raises(LabError):
        poll(h, p, NOW, changed)
    assert h.status()["queued"] == 0
    api.page = dict(
        data=[
            row("77", text="first"),
            row("77", text="different"),
            row("12", timestamp="2026-01-02T00:00:00+00:00"),
        ]
    )
    result = poll(h, p, NOW, api)
    assert result["held"] == 2
    assert result["accepted"] == 0


def test_corrupt_token_never_contacts_meta(setup):
    h, p = setup
    api = API()
    p.write_text(json.dumps(json.loads(p.read_text()) | {"token": "invalid\r\nvalue"}))
    with pytest.raises(ValueError):
        poll(h, p, NOW, api)
    assert not api.calls
