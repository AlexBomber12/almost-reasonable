"""Long-running, synthetic scenarios. Never contact an external service."""

from datetime import timedelta
import json
from types import SimpleNamespace as NS
import pytest
from app import fieldwork as fw, initiative as init, habitat_live as live
from app.habitat_views import Portal
from tests.test_habitat import Agent, NOW
from tests.test_habitat_live import site as live_site, send, decide
from tests.test_autonomy import home as chat_home, run, Script


@pytest.fixture
def home(tmp_path):
    return chat_home.__wrapped__(tmp_path)


@pytest.fixture
def site(tmp_path):
    return live_site.__wrapped__(tmp_path)


def test_independent_plans(home):
    home.enqueue("b", "b", "message", "B")
    home.cycle(NOW, Agent(60, "reply", "A"))
    home.cycle(NOW, Agent(0, "reply", "B"))
    assert home.status()["next_wake"] == (NOW + timedelta(hours=1)).isoformat()
    home.enqueue("b", "c", "message", "C")
    due = NOW + timedelta(hours=1)
    home.cycle(due, Agent(1440, "reply", "next"))
    assert home.cycle(due, Agent())["status"] == "decided"


def test_months(tmp_path):
    h = live.Live.create(tmp_path / "lab")
    assert h.cycle(NOW, Agent(0, "plan", "ice 129600 Oceans"))["status"] == "decided"
    h.enqueue("public", "p", "comment", "hi", source="test")
    h.cycle(NOW, Agent(None, "plan", "x 100000 Books"))
    assert len(Portal(h).view("a")["plans"]) == 2
    h.enqueue("public", "x", "comment", "hi", source="test")
    h.cycle(NOW, Agent(None, "cancel_plan", "x"))
    for d in range(1, 90):
        assert (
            live.Live(h.root).cycle(NOW + timedelta(days=d), Agent())["status"]
            == "waiting"
        )
    model = Agent()
    assert h.cycle(NOW + timedelta(days=90), model)["status"] == "decided"
    assert "Oceans" in model.frames[0]["sources"][0]["text"]
    assert not Portal(h).view("a")["plans"]
    assert h.cycle(NOW + timedelta(days=365), Agent())["status"] == "paused"


def test_failure_keeps_evidence(home):
    def down():
        raise TimeoutError

    s = Script(hook=down, more=["other"])
    assert run(home, s)["status"] == "decided"
    t = Portal(home).view("a")["turns"][0]
    assert t["answer"] == "Answer" and len(t["materials"]) == 2
    assert t["memory_status"] == "unavailable" and not Portal(home).view("b")["common"]


def test_checkpoint(home):
    class Service(Script):
        def create(self, **req):
            if len(self.calls) == 2:
                raise ValueError()
            return super().create(**req)

    assert run(home, Service(more=["fail"]))["status"] == "failed"
    ui = Portal(live.Live(home.root))
    turn = ui.view("a")["turns"][0]
    assert turn["materials"][0]["query"] == "optical audio"
    args = dict(action="continue", id=turn["id"], request="resumption", confirmed=True)
    with pytest.raises(ValueError):
        ui.act("b", args)
    with pytest.raises(ValueError):
        ui.act("a", args | dict(request="chat"))
    assert ui.act("a", args)["status"] == "queued"
    s = Script(query="", idea="")
    assert run(home, s)["status"] == "decided" and len(s.calls) == 1
    assert "optical audio" in str(s.calls)
    ui.act("a", dict(action="erase", confirmed=True))
    with home._open() as db:
        assert not fw.history(db, "a", "optical audio")


def test_cancel(home):
    class Stop(Script):
        def create(self, **req):
            if req["tools"]:
                ui = Portal(home)
                ui.act(
                    "a",
                    dict(
                        action="cancel",
                        id=ui.view("a")["turns"][0]["id"],
                        confirmed=True,
                    ),
                )
            return super().create(**req)

    assert run(home, Stop())["status"] == "cancelled"
    assert not home.status()["stopped"]


def test_fair(home):
    home.enqueue("b", "b", "message", "b")
    s = Script(idea="")
    assert run(home, s)["status"] == "yielded"
    assert home.cycle(NOW, Agent())["scope"] == "b"
    assert run(live.Live(home.root), s)["status"] == "decided"
    assert len([c for c in s.calls if c["tools"]]) == 1


def test_long_research(home):
    s = Script(query="q0", more=[f"q{i}" for i in range(1, 11)], idea="Audio: 3D")
    assert run(home, s)["status"] == "decided"
    assert len(json.loads(s.calls[-2]["input"][1]["content"])["private_search"]) == 11
    assert Portal(home).view("b")["common"] == ["Audio: 3D"]
    with home._open() as db:
        assert fw.history(db, "a", "Q0")
        assert not fw.history(db, "b", "Q0")
        assert not fw.history(db, "public", "Q0")
    init.share(home, "Запись голоса")
    with home._open() as db:
        assert "Запись" in init.recall(db, "запись")


def test_threads_chain(site):
    h, p, g = site
    assert decide(h, "threads_search", "sound")["status"] == "decided"
    assert send(site) == "read"
    assert decide(h, "continue_read", "threads_search field")["status"] == "decided"
    assert send(site) == "read"
    assert h.status()["queued"] == 1
    assert decide(h, "comment_on", "81 A reply")["status"] == "decided"
    assert send(site) == "prepared"
    assert g.sent[-1]["reply_to_id"] == "81" and g.sent[-1]["text"] == "A reply"
    assert send(site) == "confirmed"


def test_budget(home):
    class Limit(Exception):
        code = "project_spend_limit_exceeded"

    class Blocked(Script):
        def create(self, **req):
            if req["tools"]:
                raise Limit
            return super().create(**req)

    assert run(home, Blocked())["error"] == "budget_blocked"
    assert home.status()["stopped"]


def test_private_fragments(home):
    home.enqueue(
        "a",
        "personal",
        "message",
        "A sample Qwertyx from Sampletown",
        source="chat_agent",
    )
    home.cycle(NOW, Agent())
    s = Script(query="Qwertyx Sampletown", idea="")
    run(home, s)
    assert not any(c["tools"] for c in s.calls)


def test_remember(home):
    class Memory(Script):
        def create(self, **req):
            result = super().create(**req)
            result.output_text = result.output_text.replace('"lookup"', '"remember"')
            return result

    s = Memory(query="question", idea="")
    assert run(home, s)["status"] == "decided"
    assert not any(c["tools"] for c in s.calls)
    assert (
        "PRIVATE question"
        in json.loads(s.calls[1]["input"][1]["content"])["private_search"][0]["excerpt"]
    )
    ui = Portal(home)
    for action in ("cancel", "continue"):
        with pytest.raises(ValueError):
            fw.control(
                home, "a", dict(action=action, id=ui.view("a")["turns"][0]["id"])
            )
    assert len(fw.window([{"text": "a" * 15000}] * 2)) == 1


def test_invalid_plan(site):
    assert decide(site[0], "plan", "key 0 topic")["status"] == "failed"


def test_public_feed(site, monkeypatch):
    from app import world

    h, p, g = site
    url = "https://example.org/feed"
    sample = b"<rss><channel><item><title>History</title><link>https://example.org/a</link></item></channel></rss>"
    monkeypatch.setattr(world, "download", lambda url: sample)
    assert decide(h, "watch_wake", "feed " + url)["status"] == "decided"
    init.observe(h, p, NOW, g)
    assert not h.status()["queued"]
    sample = b'<feed xmlns="urn:atom"><entry><title>Archives</title><link href="https://example.org/2"/></entry></feed>'
    init.observe(h, p, NOW + timedelta(days=1), g)
    assert h.status()["queued"] == 1
    assert decide(h, "feed", url)["status"] == "decided"
    assert send(site) == "read"
    assert "Archives" in str(Portal(h).view("a")["library"])
    h.enqueue("public", "p", "comment", "test", source="test")
    assert decide(h, "page", url)["status"] == "decided"
    sample = b"<body>History of sound</body>"
    assert send(site) == "read"


def test_world(monkeypatch):
    from app import world as w
    from contextlib import nullcontext

    for url in [
        "http://example.org",
        "https://user@example.org",
        "https://foo:9999/x",
        "https://localhost",
    ]:
        with pytest.raises(ValueError):
            w.address(url)
    monkeypatch.setattr(
        w.socket, "getaddrinfo", lambda *a: [(0, 0, 0, None, ("127.0.0.1", 443))]
    )
    with pytest.raises(ValueError):
        w.download("https://example.org")
    monkeypatch.setattr(
        w.socket, "getaddrinfo", lambda *a: [(0, 0, 0, None, ("93.184.216.34", 443))]
    )
    monkeypatch.setattr(w.socket, "create_connection", lambda *a: nullcontext())
    monkeypatch.setattr(
        w.ssl,
        "create_default_context",
        lambda: NS(wrap_socket=lambda sock, server_hostname: nullcontext()),
    )
    payload = b"<body><style>font</style><p>Audio</p></body>"
    monkeypatch.setattr(
        w,
        "HTTPSConnection",
        lambda *a, **kw: NS(
            request=lambda *a, **kw: None,
            close=lambda: None,
            getresponse=lambda: NS(status=200, read=lambda n: payload),
        ),
    )
    assert w.read("page", "https://example.org/path?x=3")[0]["text"] == "Audio"
    payload = b"<!DOCTYPE foo><rss/>"
    with pytest.raises(ValueError):
        w.read("feed", "https://example.org")
    payload = b"<rss><channel/></rss>"
    assert not w.read("feed", "https://example.org")


def test_boundaries(home):
    s = Script()
    run(home, s)
    ui = Portal(home)
    args = dict(action="find", text="optical audio", confirmed=True)
    assert ui.act("a", args)["matches"]
    assert ui.act("b", args) == dict(matches=[])
    with pytest.raises(ValueError):
        ui.act("a", args | dict(text=""))


def test_revise(site):
    h, p, g = site

    class Replies:
        def __init__(self):
            self.frames = []

        def create(self, **req):
            f = json.loads(req["input"][1]["content"])
            self.frames.append(f)
            v = Agent(
                30, "publish", "x" * 501 if len(self.frames) == 1 else "short"
            ).complete(f)
            return NS(status="completed", output=[], output_text=json.dumps(v))

    s = Replies()
    assert run(h, s)["decision"]["text"] == "short"
    assert len(s.frames) == 2 and "500" in s.frames[1]["feedback"]


def test_read_back(site):
    h, p, g = site
    decide(h, "threads_search", "optics")
    send(site)
    with h._open() as db:
        assert "Why?" in init.recall(db, "#1")


def test_archive(home):
    run(home, Script())
    with home._open() as db:
        key = home._states(db, "public")[0]["key"]
    # First the personal reminder, then a distinct autonomous decision.
    reminder = Agent(action="reply", text="Returning")
    assert home.cycle(NOW + timedelta(hours=1), reminder)["scope"] == "a"
    home.enqueue("public", "archive", "comment", "Archive", source="test")
    assert (
        home.cycle(NOW + timedelta(days=1), Agent(15, "archive", key))["status"]
        == "decided"
    )
    a = Agent()
    home.cycle(NOW + timedelta(days=2), a)
    assert "Sound from grooves" not in str(a.frames[0]["sources"])


def test_bad_next(home):
    class Service(Script):
        def create(self, **req):
            if req["input"] == "fail":
                raise RuntimeError()
            return super().create(**req)

    s = Service(more=["fail"], idea="")
    assert run(home, s)["status"] == "decided"
    assert Portal(home).view("a")["turns"][0]["failures"] == 1


def test_deep_reply(site):
    from app.habitat_feed import poll
    from tests.test_habitat_feed import row

    h, p, g = site
    decide(h, "draft")
    g.page = dict(data=[row()])
    poll(h, p, NOW, g)
    for action, query in [
        ("threads_search", "sound"),
        ("continue_read", "threads_search grooves"),
    ]:
        assert decide(h, action, query)["status"] == "decided"
        assert send(site) == "read"
    assert decide(h, "respond", "new answer")["status"] == "decided"
    assert send(site) == "prepared"
    assert g.sent[-1]["reply_to_id"] == "81"


def test_public_reference_ids(site):
    h, p, g = site
    rows = [dict(id=str(n), text="Ж" * 480) for n in range(10)]
    assert '"9"' in init.cards(rows)
    assert decide(h, "comment_on", "123 not a source")["status"] == "failed"


def test_long_dialog(home):
    assert home.enqueue("b", "long", "message", "ж" * 2048) == "queued"
    with pytest.raises(ValueError):
        home.enqueue("b", "too-long", "message", "я" * 2049)


def test_due_while_reading(home, monkeypatch):
    with home._open() as db, db:
        fw.change(db, NOW, "plan", "one 20 Topic")
    monkeypatch.setattr(home, "_elapsed", lambda: timedelta(minutes=21))
    assert run(home, Script())["status"] == "yielded"
    agent = Agent()
    assert home.cycle(NOW + timedelta(minutes=21), agent)["scope"] == "public"
    assert agent.frames[0]["sources"][0]["text"] == "Topic"


def test_scheduled_read_without_meta(site, monkeypatch):
    h, p, g = site
    p.unlink()
    monkeypatch.setattr(init.world, "download", lambda url: b"<p>Sample</p>")
    assert decide(h, "watch", "page https://example.org/")["status"] == "decided"
    init.observe(h, p, NOW, g)
    assert Portal(h).view("a")["watches"][0]["state"] == "ok"


def test_snapshot_interruption(site, monkeypatch):
    h, p, g = site
    monkeypatch.setattr(live, "poll", lambda *a: dict(partial=0, held=0))
    monkeypatch.setattr(init, "observe", lambda *a: 1 / 0)
    monkeypatch.setattr(
        live.time, "sleep", lambda n: (_ for _ in ()).throw(KeyboardInterrupt())
    )
    with pytest.raises(KeyboardInterrupt):
        live.watch(h, p)


def test_three_sources(home):
    class Sources(Script):
        def create(self, **req):
            result = super().create(**req)
            obj = json.loads(result.output_text)
            if isinstance(obj, dict) and obj.get("updates"):
                first = obj["updates"][0]
                obj["updates"].extend(
                    [first | dict(text="Planets"), first | dict(text="Ocean")]
                )
                result.output_text = json.dumps(obj)
            return result

    assert run(home, Sources(query=""))["status"] == "decided"
    assert set(Portal(home).view("b")["common"]) == {
        "Sound from grooves",
        "Planets",
        "Ocean",
    }


def test_previous_materials(home):
    class Source(Script):
        def create(self, **req):
            result = super().create(**req)
            if req["tools"]:
                result.output_text = "SOURCE_" + req["input"]
            return result

    run(home, Source(query="q0", more=[f"q{i}" for i in range(1, 10)], idea=""))
    home.enqueue("a", "later", "message", "again")
    a = Agent()
    home.cycle(NOW, a)
    assert "SOURCE_q0" in str(a.frames)
    b = Agent()
    home.enqueue("b", "later", "message", "again")
    home.cycle(NOW, b)
    assert "SOURCE_q0" not in str(b.frames)


def test_link(site):
    h, p, g = site
    decide(h, "threads_search", "optics")
    send(site)
    decide(h, "continue_read", "threads_search grooves")
    send(site)
    assert decide(h, "link", "#1 #2 Shared method")["status"] == "decided"
    with h._open() as db:
        assert "Shared method" in str(fw.history(db, "public", "#1"))
        fw.record(db, "a", "op", dict(query="PRIVATE", excerpt="secret"))
    h.enqueue("public", "c", "comment", "hi", source="test")
    assert decide(h, "link", "#1 #4 Foreign")["status"] == "failed"


def test_shortened(site):
    st = site

    class Replies:
        def create(self, **req):
            frame = json.loads(req["input"][1]["content"])
            return NS(
                status="completed",
                output=[],
                output_text=json.dumps(Agent(60, "publish", "x" * 501).complete(frame)),
            )

    result = run(st[0], Replies())
    assert result["decision"]["action"] == "draft"
    assert send(st) == "idle"


def test_private_camel(home):
    home.enqueue(
        "a",
        "camel",
        "message",
        "Private ZetaExample from TownExample",
        source="chat_agent",
    )
    home.cycle(NOW, Agent())
    s = Script(query="zetaexample TownExample", idea="")
    run(home, s)
    assert not any(c["tools"] for c in s.calls)


def test_history_limit(home):
    with home._open() as db, db:
        for i in range(80):
            fw.record(db, "a", "op", dict(query="item" + str(i), excerpt="answer"))
        assert "item79" in str(fw.history(db, "a", "item"))
        assert "item0" in str(fw.history(db, "a", "#1"))


def test_reader_guard(site):
    h, p, g = site
    h.cycle(NOW, Agent(15, "threads_search", "topic"))
    send(site)
    assert decide(h, "continue_read", "x_search disabled")["status"] == "failed"


def test_clock_display(tmp_path):
    h = live.Live.create(tmp_path / "lab")
    h.cycle(NOW, Agent())
    ui = Portal(h)
    assert ui.view("a")["clock"] == "fallback"
    h.cycle(NOW + timedelta(days=1), Agent(0))
    assert ui.view("a")["clock"] == "paused"
    h.enqueue("a", "chat", "message", "hi")
    h.cycle(NOW + timedelta(days=1), Agent(45))
    assert ui.view("a")["clock"] == "plan"
    h.cycle(NOW + timedelta(days=2), Agent(130))
    assert ui.view("a")["clock"] == "chosen"


def test_watch_reply(site):
    h, p, g = site
    decide(h, "watch_wake", "threads_search Test")
    init.observe(h, p, NOW, g)

    def fresh(route, *args):
        return (
            dict(data=[dict(id="357", text="History")])
            if route.endswith("keyword_search")
            else g(route, *args)
        )

    init.observe(h, p, NOW + timedelta(hours=1), fresh)
    assert decide(h, "comment_on", "357 Question")["status"] == "decided"
    assert send(site) == "prepared"
    assert g.sent[-1]["reply_to_id"] == "357"


def test_resume_twice(home):
    class Service(Script):
        def create(self, **req):
            if len(self.calls) == 2 or not self.query:
                raise TimeoutError
            return super().create(**req)

    for i, query in enumerate(["optical audio", "", "grooves"]):
        assert run(live.Live(home.root), Service(query=query))["status"] == "failed"
        ui = Portal(home)
        turn = ui.view("a")["turns"][-1]
        ui.act(
            "a",
            dict(
                action="continue", id=turn["id"], request=f"retry-{i}", confirmed=True
            ),
        )
    s = Script(query="", idea="")
    assert run(home, s)["status"] == "decided"
    frame = json.loads(s.calls[0]["input"][1]["content"])
    assert frame["original_message"] == "PRIVATE question"
    assert [r["query"] for r in frame["prior_research"]] == ["optical audio", "grooves"]


def test_comment_limit(site):
    h, p, g = site
    mid = "123456789012345678"
    with h._open() as db, db:
        db.execute("INSERT INTO threads_seen VALUES(?,?)", (mid, "seen"))

    class Reply:
        def __init__(self):
            self.calls = 0

        def create(self, **req):
            self.calls += 1
            f = json.loads(req["input"][1]["content"])
            v = Agent(30, "comment_on", mid + " " + "ю" * 500).complete(f)
            return NS(status="completed", output=[], output_text=json.dumps(v))

    s = Reply()
    assert run(h, s)["decision"]["action"] == "comment_on"
    assert s.calls == 1
    assert send(site) == "prepared"
    assert g.sent[-1]["text"] == "ю" * 500 and g.sent[-1]["reply_to_id"] == mid
