"""Faults, free continuation and privacy with no external requests."""

from datetime import timedelta
import json
import pytest
from app import habitat_live as live, initiative, fieldwork as fw
from app.habitat_views import Portal
from tests.test_habitat_live import site, decide, send
from tests.test_autonomy import home, Script, run
from tests.test_habitat import NOW, Agent

__all__ = ["site", "home"]


def test_commit_and_backlog(site, monkeypatch):
    h, p, g = site
    decide(h)
    h.enqueue("public", "later", "comment", "hi", source="test")
    decide(h, "recall", "anything")

    def down(*a):
        raise TimeoutError

    with pytest.raises(TimeoutError):
        live.dispatch(h, p, NOW, down)
    owner = Portal(h, owner=True).view("operator")["control"]
    assert owner["outgoing"] == 2 and owner["delayed"] == 1
    assert send(site) == "read"
    assert send(site) == "idle"
    restarted = live.Live(h.root)
    assert live.dispatch(restarted, p, NOW + timedelta(minutes=2), g) == "prepared"
    assert live.dispatch(restarted, p, NOW + timedelta(minutes=2), g) == "confirmed"
    assert len(g.sent) == 2


def test_free_chain_and_repeat(site):
    h, p, g = site
    for term in ["music", "recording", "sound"]:
        assert decide(h, "threads_search", term)["status"] == "decided"
        assert send(site) == "read" and h.status()["queued"] == 1
    decide(h, "comment_on", "81 Same reply")
    assert send(site) == "prepared" and send(site) == "confirmed"
    assert "threads_conversation 81" in str(Portal(h).view("a")["watches"])
    h.enqueue("public", "again", "comment", "next", source="test")
    decide(h, "comment_on", "81 Same reply")
    assert send(site) == "duplicate"
    assert len(g.sent) == 2
    h.enqueue("public", "final", "comment", "last", source="test")
    decide(h, "comment_on", "81 Different reply")
    assert send(site) == "prepared"
    assert send(site) == "confirmed"


def test_history_and_clock(home):
    home.cycle(NOW, Agent(1, "reply", "silver meadow", reason="because of curiosity"))
    from app.habitat_observe import observe

    expected = home.status()["next_wake"]
    assert observe(home)["next_wake_utc"] == expected
    home.enqueue("a", "again", "message", "Anything?", source="chat_agent")
    s = Script(query="silver meadow", idea="")
    assert run(home, s)["status"] == "decided"
    assert not any(c["tools"] for c in s.calls)
    frame = json.loads(s.calls[0]["input"][1]["content"])
    assert (
        frame["next_wake_utc"] == expected == (NOW + timedelta(minutes=1)).isoformat()
    )
    with home._open() as db, db:
        for i in range(25):
            fw.record(db, "a", "test", dict(query="question " + str(i)))
        assert "PRIVATE question" in str(fw.history(db, "a", "question"))
        assert "question 0" in str(fw.history(db, "a", "+20 question"))
        assert fw.history(db, "a", "curiosity")
        assert not fw.history(db, "b", "curiosity")
        assert fw.history(db, "public", "@plans")
        assert not fw.history(db, "public", "@watches")


def test_turn_and_provider(home):
    class Service(Script):
        def create(self, **req):
            if req["input"] == "bad":
                home.enqueue(
                    "a", "later", "message", "New clarification", source="chat_agent"
                )
                raise RuntimeError("unavailable")
            return super().create(**req)

    s = Service(query="bad", idea="")
    assert run(home, s)["status"] == "yielded"
    agent = Agent(action="reply", text="OK")
    home.cycle(NOW, agent)
    assert agent.frames[0]["sources"][0]["text"] == "New clarification"
    assert run(home, s)["status"] == "decided"
    assert "unavailable" in str(s.calls[-1])


def test_page_updates(site, monkeypatch):
    h, p, g = site
    decide(h, "watch_wake", "page https://example.org/")
    pages = iter(
        [
            ("a" * 4600 + tail).encode()
            for tail in ["alpha", "beta", "alpha", "beta", "beta"]
        ]
    )
    monkeypatch.setattr(initiative.world, "download", lambda url: next(pages))
    for i in range(5):
        initiative.observe(h, p, NOW + timedelta(hours=i), g)
    assert h.status()["queued"] == 3
    with h._open() as db:
        assert "beta" in str(fw.history(db, "public", "beta"))
        assert "beta" in str(fw.history(db, "public", "#1 +4500"))
        assert fw.history(db, "public", "@watches")


def test_remember_is_not_a_source(home):
    class Recall(Script):
        def create(self, **req):
            r = super().create(**req)
            r.output_text = r.output_text.replace('"lookup"', '"remember"')
            return r

    s = Recall(query="question", more=["question"] * 5, idea="")
    assert run(home, s)["status"] == "decided"
    with home._open() as db:
        entries = fw.materials(db, "a", s_op(db))
        assert len(entries) == 6
        assert len({e["excerpt"] for e in entries}) == 1
        assert not fw.library(db, "a")


def s_op(db):
    return db.execute("SELECT op FROM notebook LIMIT 1").fetchone()[0]


def test_atomic_crash(site, monkeypatch):
    from app import continuity_experiment

    h, p, g = site

    class Interrupted:
        @staticmethod
        def now(*a):
            raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(continuity_experiment, "datetime", Interrupted)
        with pytest.raises(KeyboardInterrupt):
            decide(h)
    h = live.Live(h.root)
    assert h.recover() == 1
    assert live.dispatch(h, p, NOW, g) == "idle"
    assert not g.sent
    with h._open() as db:
        assert db.execute("SELECT status FROM operations").fetchone()[0] == "unknown"


def test_history_pages(home):
    home.cycle(NOW, Agent(action="reply", text="Early answer"))
    with home._open() as db:
        assert "Early answer" in str(fw.history(db, "a", "@chat"))
        assert not fw.history(db, "b", "@chat")
        assert not fw.history(db, "public", "@chat")
        assert not fw.history(db, "a", "@posts")


def test_portal_status_uses_current_snapshot(site, monkeypatch):
    from contextlib import contextmanager

    h, _, _ = site
    original = h._open
    active = False

    @contextmanager
    def single():
        nonlocal active
        assert not active, "nested reader can deadlock against a pending SQLite commit"
        with original() as db:
            active = True
            try:
                yield db
            finally:
                active = False

    monkeypatch.setattr(h, "_open", single)
    view = Portal(h, owner_participant="a").view("a")
    assert view["next_wake"] == view["management"]["control"]["next_wake"]
