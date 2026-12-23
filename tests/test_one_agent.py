"""Cross-channel research using real journal, model schema and a fake bridge."""

from datetime import timedelta
import json
from types import SimpleNamespace
import pytest
from app import habitat_live as live, fieldwork as fw
from app.habitat_views import Portal
from tests.test_habitat_live import site, decide, send
from tests.test_habitat import Agent, NOW
from tests.test_autonomy import run

__all__ = ["site"]


class Steps:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.frames = []

    def create(self, **request):
        frame = json.loads(request["input"][1]["content"])
        self.frames.append(frame)
        self.actions = (
            request["text"]["format"]["schema"]["properties"]
            .get("action", {})
            .get("enum", [])
        )
        if "candidate" in frame:
            result = dict(allow=True)
        else:
            action, text = next(self.steps)
            assert (
                action
                in request["text"]["format"]["schema"]["properties"]["action"]["enum"]
            )
            result = Agent(action=action, text=text).complete(frame)
        return SimpleNamespace(
            status="completed", output=[], output_text=json.dumps(result)
        )


def ask(h):
    decide(h, "no_action", "")
    Portal(h).act(
        "a",
        dict(
            action="send",
            confirmed=True,
            autonomy=True,
            id="ask",
            text="PRIVATE question",
            post=None,
        ),
    )


@pytest.mark.parametrize("enabled", [False, True])
def test_shared_capabilities(site, enabled):
    h, p, g = site
    ask(h)
    s = Steps(("reply", "Ready"))
    model = live.Independent(s, stopped=lambda: False, x_enabled=enabled)
    assert h.cycle(NOW, model)["status"] == "decided"
    public = set(model.web_schema["properties"]["action"]["enum"])
    assert set(s.actions) == public | {"lookup", "remember", "explore", "reply"}
    assert ("x_search" in s.actions) == enabled


def test_chat_pages_restart_and_scope(site):
    h, p, g = site
    ask(h)
    s = Steps(("threads_top", "photography"))
    assert run(h, s)["status"] == "yielded"
    assert h.cycle(NOW, Agent())["status"] == "waiting"
    with h._open() as db, db:
        db.execute("DROP TABLE reading_pages")
    h = live.Live(h.root)
    seen = []

    def api(route, token, params):
        if route.endswith("keyword_search"):
            seen.append(params)
            return dict(
                data=[
                    dict(id="991", text="First", permalink="https://example.org/post")
                ],
                paging=dict(cursors=dict(after="opaque-value")),
            )
        return g(route, token, params)

    assert live.dispatch(h, p, NOW, api) == "read"
    t = Portal(h).view("a")["turns"][0]
    key = t["materials"][0]["next_page"]
    assert t["web"] == ["https://example.org/post"]
    assert "opaque-value" not in str(t) and "photography" not in str(
        Portal(h).view("b")
    )
    s = Steps(
        ("continue_read", "bad malformed"),
        ("threads_top", "photography"),
        ("threads_next", key),
    )
    assert run(h, s)["status"] == "yielded"
    assert live.dispatch(h, p, NOW, api) == "read"
    assert run(h, s)["status"] == "yielded"
    assert "First" in str(s.frames) and "opaque-value" not in str(s.frames)
    assert live.dispatch(h, p, NOW, api) == "end"
    assert seen[0]["search_type"] == "TOP" and seen[2]["after"] == "opaque-value"
    assert "PRIVATE" not in str(seen)
    assert run(h, Steps(("reply", "Done")))["status"] == "decided"
    h.enqueue("public", "p", "comment", "Hi", source="test")
    assert decide(h, "threads_next", key)["status"] == "decided"
    assert send((h, p, g)) == "unavailable"
    assert not g.sent


@pytest.mark.parametrize("reply", [False, True])
def test_public_pagination(site, reply):
    from app.habitat_feed import poll
    from tests.test_habitat_feed import row

    h, p, g = site
    if reply:
        decide(h, "draft")
        g.page = dict(data=[row()])
        assert poll(h, p, NOW, g)["accepted"] == 1
    decide(h, "threads_search", "music")

    def api(route, token, params):
        if route.endswith("keyword_search"):
            assert params["search_type"] == "RECENT"
            if "after" in params:
                return dict(data=[dict(id="101", text="Page two")])
            return dict(
                data=[dict(id="100", text="Page one")],
                paging=dict(cursors=dict(after="cursor")),
            )
        return g(route, token, params)

    assert live.dispatch(h, p, NOW, api) == "read"
    key = Portal(h).view("a")["library"][0]["next_page"]
    a = Agent(action="threads_next", text=key)
    h.cycle(NOW, a)
    assert key in str(a.frames) and "cursor" not in str(a.frames)
    assert live.dispatch(h, p, NOW, api) == "read"
    action, text = ("respond", "Answer") if reply else ("comment_on", "101 Hi")
    assert decide(h, action, text)["status"] == "decided"
    assert send(site) == "prepared"
    assert g.sent[-1]["reply_to_id"] == ("81" if reply else "101")


@pytest.mark.parametrize("op", ["erase", "cancel", "stop"])
def test_late_result(site, op):
    h, p, g = site
    ask(h)
    s = Steps(("threads_profile", "photographer"))
    assert run(h, s)["status"] == "yielded"

    def interrupt(route, token, params):
        if route.endswith("profile_posts"):
            if op == "stop":
                h.stop(True)
            elif op == "erase":
                Portal(h).act("a", dict(action="erase", confirmed=True))
            else:
                fw.control(h, "a", dict(action="cancel", id=s.frames[0]["trigger_id"]))
        return g(route, token, params)

    assert live.dispatch(h, p, NOW, interrupt) == "cancelled"
    assert not Portal(h).view("a")["library"]
    assert not g.sent


def test_shared_research(site):
    h, p, g = site
    ask(h)
    s = Steps(
        ("continue_read", "threads_search birds"),
        ("continue_read", "threads_post   81"),
        ("threads_conversation", "81"),
        ("explore", "Bird migration"),
    )

    def api(route, token, params):
        if route.endswith("/81"):
            return dict(id="81", text="Details")
        if route.endswith("/81/conversation"):
            return dict(data=[dict(id="82", text="Discussion")])
        return g(route, token, params)

    for _ in range(3):
        assert run(h, s)["status"] == "yielded"
        assert live.dispatch(h, p, NOW, api) == "read"
    assert run(h, s)["status"] == "decided"
    assert Portal(h).view("a")["turns"][0]["followup"]["status"] == "queued"
    assert decide(h, "threads_search", "Migration")["status"] == "decided"
    assert send(site) == "read"
    assert Portal(h).view("a")["turns"][0]["followup"]["status"] == "queued"
    a = Agent(action="publish", text="Public finding")
    assert h.cycle(NOW, a)["status"] == "decided"
    assert "Bird migration" in str(a.frames) and "PRIVATE" not in str(a.frames)
    assert send(site) == "prepared" and send(site) == "confirmed"
    assert Portal(h).view("a")["turns"][0]["followup"]["effect"] == "confirmed"
    Portal(h).act(
        "a",
        dict(
            action="send",
            confirmed=True,
            autonomy=True,
            id="again",
            text="Any news?",
            post=None,
        ),
    )
    s = Steps(("reply", "Done"))
    assert run(h, s)["status"] == "decided"
    with h._open() as db:
        history = fw.history(db, "a", "@decisions")
        assert history[0]["effect"] == "confirmed" and "PRIVATE" not in str(history)
    assert s.frames[0]["independent_decisions"][0]["topic"] == "Bird migration"
    assert s.frames[0]["independent_decisions"][0]["effect"] == "confirmed"


def test_bridge_unavailable(site):
    h, p, g = site
    ask(h)
    s = Steps(
        ("threads_post", "123"), ("threads_profile", "waves"), ("reply", "Unavailable")
    )
    assert run(h, s)["status"] == "yielded"

    def offline(*args):
        raise TimeoutError

    assert live.dispatch(h, p, NOW, offline) == "unavailable"
    assert run(h, s)["status"] == "decided"
    assert s.frames[-1]["private_search"][0]["error"] == "private"
    assert s.frames[-1]["private_search"][1]["error"] == "unavailable"


def test_bridge_timeout(site):
    h, p, g = site
    ask(h)
    s = Steps(("threads_top", "waves"), ("reply", "Unavailable"))
    assert run(h, s)["status"] == "yielded"
    assert live.dispatch(h, p, NOW + timedelta(minutes=6), g) == "idle"
    assert run(h, s, NOW + timedelta(minutes=6))["status"] == "decided"
    assert "timeout" in str(s.frames[-1]["private_search"])
    assert send(site) == "idle"


def test_policy_outage(site, monkeypatch):
    h, p, g = site
    ask(h)

    def outage(*args):
        raise live.ModelFailure("offline")

    monkeypatch.setattr(h, "_general", outage)
    assert run(h, Steps(("explore", "Photographic methods")))["status"] == "decided"
    assert Portal(h).view("a")["turns"][0]["memory_status"] == "unavailable"
    assert send(site) == "idle"


def test_no_raw_chat_write(site):
    h, p, g = site
    ask(h)
    s = Steps(("publish", "PRIVATE question"))
    assert run(h, s)["status"] == "decided"
    assert not h.status()["queued"] and send(site) == "idle"
    assert "PRIVATE" not in str(Portal(h).view("b"))
