import json
from datetime import timedelta
from types import SimpleNamespace as NS
import pytest
from app import initiative as init, habitat_live as live
from app.habitat_views import Portal
from tests.test_habitat import NOW, Agent
from tests.test_habitat_live import Graph, decide, send
from tests.test_habitat_feed import setup
from tests.test_habitat_web import search


@pytest.fixture
def site(tmp_path):
    h, p = setup.__wrapped__(tmp_path)
    return live.Live(h.root), p, Graph()


def model(calls, delay=None):
    def create(**req):
        calls.append(req)
        if isinstance(req["input"], str):
            return NS(
                output=[search("https://example.org/a")],
                output_text="Material",
                status="completed",
            )
        frame = json.loads(req["input"][1]["content"])
        choice = Agent(delay, "reply", "my view").complete(frame)
        return NS(output=[], output_text=json.dumps(choice), status="completed")

    return live.Independent(NS(create=create), stopped=lambda: False)


def test_search_isolation_and_new_plan(site):
    h, p, g = site
    ui = Portal(h)
    decide(h, "draft")
    h.enqueue("a", "old", "message", "SECRET")
    h.cycle(NOW, Agent())
    req = dict(action="search", id="new", text="sound", confirmed=True)
    ui.act("a", req)
    calls = []
    assert h.cycle(NOW, model(calls, 45))["status"] == "decided"
    assert h.status()["next_wake"] == (NOW + timedelta(minutes=45)).isoformat()
    assert calls[0]["input"] == "sound" and "SECRET" not in str(calls[0])
    assert not calls[1]["tools"] and "Material" in str(calls[1])
    assert "example.org" in str(ui.view("a"))
    assert "example.org" not in str(ui.view("b"))
    assert send(site) == "idle"
    with pytest.raises(ValueError):
        ui.act("a", req | {"confirmed": False})
    a = Agent()
    private = Agent()
    assert h.cycle(NOW + timedelta(minutes=46), private)["scope"] == "a"
    assert "Material" in str(private.frames)
    h.enqueue("public", "probe", "comment", "Unrelated", source="test")
    assert h.cycle(NOW + timedelta(hours=1), a)["scope"] == "public"
    assert "SECRET" not in str(a.frames) and "Material" not in str(a.frames)
    ui.act("a", dict(action="erase", confirmed=True))
    assert "example.org" not in str(ui.view("a"))


def test_common(site):
    h, p, g = site
    ui = Portal(h)
    decide(h, "draft")
    h.enqueue("a", "secret", "message", "SECRET")
    h.cycle(NOW, Agent())
    req = dict(action="share", text="idea", confirmed=True)
    assert ui.act("a", req) == ui.act("a", req)
    assert h.status()["queued"] == 0
    assert "SECRET" not in str(ui.view("b"))
    assert ui.view("b")["shared"] == ["idea"]
    with pytest.raises(ValueError):
        ui.act("a", req | dict(text=""))
    ui.act("a", dict(action="erase", confirmed=True))
    a = Agent()
    h.cycle(NOW + timedelta(days=1), a)
    assert "idea" in str(a.frames) and "SECRET" not in str(a.frames)


def test_quiet(site):
    h, p, g = site
    for i in range(25):
        a = Agent()
        h.cycle(NOW + timedelta(days=i), a)
    f = a.frames[0]
    assert len([r for r in f["sources"] if r["kind"] == "wake"]) == 1
    assert "Original" in str(f)
    assert not f["decisions"]
    assert f["quiet_wakes"] == 24


def test_watch(site):
    h, p, g = site
    decide(h, "watch", "threads_profile science")
    assert send(site) == "idle"
    init.observe(h, p, NOW, g)
    assert not h.status()["queued"]
    init.observe(h, p, NOW + timedelta(hours=1), g)
    assert not h.status()["queued"]
    assert "science" in str(Portal(h, owner=True).view("operator"))
    h.stop(True)
    init.observe(h, p, NOW + timedelta(hours=2), g)
    assert not h.status()["queued"]


def test_sample(site, monkeypatch):
    h, p, g = site
    monkeypatch.setattr(init, "http_sample", lambda lang: [{"title": "Article"}])
    decide(h, "discover", "de")
    assert send(site) == "read"
    a = Agent()
    h.cycle(NOW, a)
    assert "Article" in str(a.frames)


@pytest.mark.parametrize("mode", ["watch", "watch_wake"])
def test_changes(site, mode):
    h, p, g = site
    decide(h, mode, "threads_search Ocean")

    def fresh(path, *a):
        if path.endswith("keyword_search"):
            return {"data": [dict(id="854", text="Arrival")]}
        return g(path, *a)

    init.observe(h, p, NOW, g)
    init.observe(h, p, NOW + timedelta(hours=1), fresh)
    init.observe(h, p, NOW + timedelta(hours=2), fresh)
    assert h.status()["queued"] == int(mode == "watch_wake")
    with h._open() as db, db:
        assert db.execute(
            "SELECT COUNT(*) FROM events WHERE text like '%Arrival%'"
        ).fetchone()[0] == int(mode == "watch")
        init.plan(db, "unwatch", "threads_search Ocean", "op")
        init.plan(db, "watch", "threads_conversation 888", "op2")
    init.observe(h, p, NOW, g)
    assert "unavailable" in str(Portal(h, owner=True).view("operator"))


def test_recall(site):
    h, p, g = site
    decide(h, "recall", "Original")
    assert send(site) == "read"

    class Remember(Agent):
        def complete(self, f):
            return super().complete(f) | dict(
                updates=[
                    dict(
                        key="k",
                        kind="question",
                        text="question",
                        reason="test",
                        base_revision=0,
                        sources=[f["trigger_id"]],
                    )
                ]
            )

    h.cycle(NOW, Remember())
    assert Portal(h).view("b")["common"] == ["question"]
    assert (
        h.cycle(NOW + timedelta(days=1), Agent(action="archive", text="k"))["status"]
        == "decided"
    )
    assert Portal(h).view("b")["common"] == []
    assert (
        h.cycle(NOW + timedelta(days=2), Agent(action="restore", text="k"))["status"]
        == "decided"
    )


def test_cards():
    assert "No results" in init.cards([])
    rows = [dict(id=str(n), text="x" * 900) for n in range(10)]
    rows[0]["text"] = "x" * 4000
    data = [json.loads(line) for line in init.cards(rows).splitlines()]
    assert data[0]["truncated"] and data[-1]["omitted"] > 0
    assert init.social("threads_post", "123", lambda route, params: dict(id=route)) == [
        dict(id="123")
    ]


def test_random(monkeypatch):
    class Mock:
        status = 200

        def __init__(self, host, timeout):
            assert host == "de.wikipedia.org"

        def request(self, m, url, headers):
            assert "generator=random" in url

        def getresponse(self):
            return self

        def read(self, n):
            return b'{"query":{"pages":[]}}'

        def close(self):
            pass

    monkeypatch.setattr(init, "HTTPSConnection", Mock)
    assert init.http_sample("de") == []
    with pytest.raises(ValueError):
        init.http_sample("../")
    with pytest.raises(ValueError):
        init.private_search(NS(stopped=lambda: True), "query")


def test_followup(site):
    from app.habitat_feed import poll
    from tests.test_habitat_feed import row

    h, p, g = site
    decide(h, "draft")
    g.page = dict(data=[row()])
    poll(h, p, NOW, g)
    assert decide(h, "threads_search", "subject")["status"] == "decided"
    assert send(site) == "read"
    assert decide(h, "respond", "resolved")["status"] == "decided"
    assert send(site) == "prepared"
    assert g.sent[-1]["reply_to_id"] == "81"
    assert send(site) == "confirmed"


def test_no_meta_for_history(site):
    h, p, g = site
    decide(h, "recall", "test")
    p.unlink()
    assert send(site) == "read"
    assert not g.calls


def test_changed_generation_before_search(site):
    h, p, g = site
    h.enqueue("a", "t", "message", "hi", source="chat_search")
    h._epoch = 0
    h.stop(True)
    h.stop(False)
    with pytest.raises(ValueError):
        h._complete(
            model([]),
            dict(
                scope="a",
                sources=[dict(source="chat_search", text="hi")],
                trigger_id="test",
            ),
        )


def test_chat_authority(site):
    h, p, g = site
    h.enqueue("b", "question", "message", "Hi")
    a = Agent()
    h.cycle(NOW, a)
    assert "private" in a.frames[0]["authority"]


def test_attempt_without_urls(site):
    from tests.test_habitat_web import response

    h, p, g = site
    bot = live.Independent(
        NS(create=lambda **kw: response(kw, [search()])), stopped=lambda: False
    )
    assert h.cycle(NOW, bot)["status"] == "decided"
    decision = Portal(h, owner=True).view("operator")["decisions"][0]
    assert decision["web"] == [] and decision["searched"]
