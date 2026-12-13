import json
import runpy
import sys
from types import SimpleNamespace
import pytest
from app.habitat import Habitat
from app.habitat_views import Portal
from app.private_web.auth import AuthStore
from app.private_web.habitat import HabitatApplication, main
from app.private_web.wsgi import PrivateWebConfig
from test_private_web_http import Browser


@pytest.fixture
def web(tmp_path):
    home = Habitat.create(tmp_path / "lab")
    auth = AuthStore(tmp_path / "auth.sqlite")
    auth.provision_account("alice", "synthetic-passphrase", "a")
    auth.provision_account("bob", "synthetic-passphrase", "b")
    auth.provision_account("admin", "synthetic-passphrase", "operator")
    cfg = PrivateWebConfig(frozenset({"chat.test"}), frozenset({"https://chat.test"}))
    return home, auth, cfg


def login(web, who="alice", owner=False):
    home, auth, cfg = web
    app = HabitatApplication(auth, Portal(home, owner=owner), cfg)
    browser = Browser(app)
    assert browser.login(who, "synthetic-passphrase")[0].startswith("303")
    return browser


def request(client, who="alice", data=None, media="application/json"):
    headers = {
        "HTTP_X_CHAT_ACCOUNT": who,
        "HTTP_X_CSRF_TOKEN": client.cookies["ar_csrf"],
    }
    if data is None:
        return client.request("GET", "/api/history", extra_environ=headers)
    return client.request(
        "POST",
        "/api/messages",
        extra_environ=headers,
        body=json.dumps(data).encode(),
        content_type=media,
    )


def test_separated_http_views_and_actions(web, monkeypatch):
    a = login(web)
    b = login(web, "bob")
    control = login(web, "admin", True)
    assert b"habitat" in a.request("GET", "/chat")[2]
    assert b"habitat" in control.request("GET", "/chat")[2]
    for path in ("/assets/chat.js", "/assets/chat.css"):
        assert b"habitat" in a.request("GET", path)[2]
    assert request(a, "bob")[0].startswith("409")
    assert a.request("GET", "/api/history")[0].startswith("409")
    assert request(a, data={}, media="text/plain")[0].startswith("415")
    assert request(a, data={"action": "stop"})[0].startswith("400")
    data = dict(action="send", id="id", post=None, text="CANARY", confirmed=True)
    assert request(a, data=data)[0].startswith("200")
    assert b"CANARY" in request(a)[2]
    assert b"CANARY" not in request(b, "bob")[2]
    assert b"CANARY" not in request(control, "admin")[2]
    assert json.loads(request(control, "admin", {"action": "stop"})[2])["stopped"]
    assert request(login(web, "admin"), "admin")[0].startswith("403")
    assert request(login(web, "alice", True), "alice")[0].startswith("403")
    a = login(web)
    validity = iter([True, False])
    monkeypatch.setattr(a.app, "_session_current", lambda *_: next(validity))
    assert request(a, data={"action": "erase", "confirmed": True})[0].startswith("401")
    a = login(web)
    assert b"CANARY" in request(a)[2]
    a.cookies.pop("ar_csrf")
    assert a.request("GET", "/chat")[0].startswith("401")
    validity = iter([True, False])
    monkeypatch.setattr(a.app, "_session_current", lambda *_: next(validity))
    assert a.request(
        "GET", "/api/history", extra_environ={"HTTP_X_CHAT_ACCOUNT": "alice"}
    )[0].startswith("401")
    monkeypatch.setattr(a.app, "_session_current", lambda *_: False)
    assert request(b, "bob")[0].startswith("200")
    assert a.request(
        "GET", "/api/history", extra_environ={"HTTP_X_CHAT_ACCOUNT": "alice"}
    )[0].startswith("401")


def test_loopback_only_and_clean_exit(web, monkeypatch):
    home, auth, _ = web
    seen = []

    def factory(host, port, application, **opts):
        seen.append((host, port))
        return SimpleNamespace(
            serve_forever=lambda: None, server_close=lambda: seen.append("closed")
        )

    args = [str(home.root), str(auth.database_path), "--host", "chat.test"]
    assert main(args, server_factory=factory) == 0
    assert seen == [("127.0.0.1", 8790), "closed"]
    monkeypatch.setattr(sys, "argv", ["habitat", "--help"])
    monkeypatch.delitem(sys.modules, "app.private_web.habitat")
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("app.private_web.habitat", run_name="__main__")
    assert exc.value.code == 0


def test_combined_access_is_explicit_and_session_bound(web):
    home, auth, cfg = web
    portal = Portal(home, owner_participant="a")
    app = HabitatApplication(auth, portal, cfg)
    a, b = Browser(app), Browser(app)
    assert a.login("alice", "synthetic-passphrase")[0].startswith("303")
    assert b.login("bob", "synthetic-passphrase")[0].startswith("303")
    assert "management" in json.loads(request(a)[2])
    assert "management" not in json.loads(request(b, "bob")[2])
    assert request(b, "alice", {"action": "stop"})[0].startswith("409")
    assert request(b, "bob", {"action": "stop"})[0].startswith("400")
    assert not home.status()["stopped"]
    assert json.loads(request(a, data={"action": "stop"})[2])["stopped"]
    assert request(b, "bob", {"action": "resume"})[0].startswith("400")
    assert not json.loads(request(a, data={"action": "resume"})[2])["stopped"]
    msg = dict(action="send", id="m", post=None, text="PRIVATE-A", confirmed=True)
    assert request(a, data=msg)[0].startswith("200")
    assert b"PRIVATE-A" in request(a)[2]
    assert b"PRIVATE-A" not in request(b, "bob")[2]
    assert "management" not in json.loads(request(login(web))[2])
