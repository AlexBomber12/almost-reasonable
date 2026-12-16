import json
import pytest
from app import habitat_live as live
from app.habitat_feed import poll
from app.habitat_views import Portal
from tests.test_habitat import NOW, Agent
from tests.test_habitat_feed import API, setup, row


@pytest.fixture
def site(tmp_path):
    home, path = setup.__wrapped__(tmp_path)
    return live.Live(home.root), path, Graph()


class Graph(API):
    def __init__(self):
        super().__init__()
        self.sent = []
        self.page = {"data": []}

    def __call__(self, path, token, params):
        if path.endswith("threads_publish"):
            self.sent.append(params)
            return {"id": "334" if len(self.sent) == 2 else "335"}
        if path.endswith("/threads"):
            self.sent.append(params)
            return {"id": "333"}
        if path == "v1.0/333":
            return {"status": "FINISHED"}
        if path.endswith(("keyword_search", "profile_posts", "/334/conversation")):
            return {"data": [row(root_post={"id": "334"})]}
        return super().__call__(path, token, params)


def decide(home, action="publish", text="New"):
    return home.cycle(NOW, Agent(action=action, text=text))


def send(site, **kw):
    h, p, g = site
    return live.dispatch(h, p, NOW, g, **kw)


def test_live_post(site):
    h, p, g = site
    op = decide(h)["operation"]
    assert send(site) == "prepared"
    assert send(site) == "confirmed"
    assert send(site) == "idle"
    assert g.sent == [
        dict(media_type="TEXT", text="New", auto_publish_text="false"),
        dict(creation_id="333"),
    ]
    assert poll(h, p, NOW, g)["accepted"] == 1
    assert Portal(h).view("a")["posts"][0]["id"] == "334"
    h.enqueue("a", "ask", "message", "why?", parent="334")
    agent = Agent(action="reply", text="Private")
    h.cycle(NOW, agent)
    assert agent.frames[0]["origin"]["operation"] == op
    assert agent.frames[0]["origin"]["effect"] == "confirmed"
    assert agent.frames[0]["decisions"][0]["effect"] == "confirmed"
    assert decide(h, "respond")["status"] == "decided"
    assert send(site) == "prepared"
    assert g.sent[-1]["reply_to_id"] == "81"
    assert send(site) == "confirmed"


@pytest.mark.parametrize(
    "action,text",
    [
        ("respond", "Hi"),
        ("publish", "x" * 501),
        ("threads_conversation", "../"),
        ("threads_profile", "!@"),
    ],
)
def test_bad_action(site, action, text):
    assert decide(site[0], action, text)["status"] == "failed"


def test_no_implicit_send(site):
    h, p, g = site
    decide(h, "draft")
    h.enqueue("a", "ask", "message", "private")
    assert decide(h)["status"] == "failed"
    assert send(site) == "idle"
    assert not g.sent


def test_stop(site):
    h, p, g = site
    decide(h)
    send(site)
    h.stop(True)
    assert send(site) == "idle"
    h.stop(False)
    assert send(site) == "idle"
    assert len(g.sent) == 1


def test_unknown(site):
    h, p, g = site
    decide(h)
    send(site)

    def lost(*a):
        g(*a)
        if a[0].endswith("threads_publish"):
            raise TimeoutError()
        return g(*a)

    with pytest.raises(TimeoutError):
        live.dispatch(h, p, NOW, lost)
    assert send(site) == "idle"
    assert len(g.sent) == 2
    assert Portal(h, owner=True).view("operator")["decisions"][0]["effect"] == "unknown"


@pytest.mark.parametrize(
    "action,text",
    [
        ("threads_search", "ice"),
        ("threads_profile", "ice"),
        ("threads_conversation", "334"),
        ("x_search", "ice"),
    ],
)
def test_read(site, action, text):
    h, p, g = site
    decide(h, action, text)
    assert send(site, x=lambda q: [row()]) == "read"
    assert not g.sent
    agent = Agent()
    h.cycle(NOW, agent)
    assert "Why?" in str(agent.frames[0])


def test_transport(monkeypatch):
    calls = []

    class Mock:
        status = 200

        def __init__(self, *args, **kw):
            calls.append(args)

        def request(self, *args):
            calls.append(args)

        def getresponse(self):
            return self

        def read(self, n):
            return b'{"id":"7"}'

        def close(self):
            pass

    monkeypatch.setattr(live, "HTTPSConnection", Mock)
    monkeypatch.setattr(live, "fetch", lambda *a: a[0])
    assert live.request("v1.0/me", "fixture", {}) == "v1.0/me"
    assert live.request("v1.0/me/threads", "fixture", dict(text="&"))["id"] == "7"
    assert calls[1][0] == "POST" and calls[1][2] == "text=%26"
    monkeypatch.setattr(live.Path, "read_text", lambda p: "example")
    monkeypatch.setattr(
        live,
        "http",
        lambda *a: dict(
            data=[dict(id="7", text="fact", created_at="now")],
            meta=dict(result_count=1),
        ),
    )
    assert live.x_search("moon")[0]["permalink"].endswith("/7")
    monkeypatch.setattr(live, "http", lambda *a: dict(meta=dict(result_count=0)))
    assert live.x_search("moon") == []


def test_schema(site):
    agent = live.Independent(None, stopped=lambda: False)
    assert "x_search" not in agent.web_schema["properties"]["action"]["enum"]
    agent.enable(True)
    assert "x_search" in agent.web_schema["properties"]["action"]["enum"]
    assert "publish" not in agent.schema["properties"]["action"]["enum"]
    h, p, g = site
    h.enqueue("public", "fake", "comment", "hi", source=json.dumps(dict(threads="123")))
    assert decide(h, "respond")["status"] == "failed"


def test_unavailable(site):
    h, p, g = site
    decide(h, "x_search")
    assert send(site, x=lambda q: 1 / 0) == "unavailable"
    assert send(site) == "idle"


def test_status(site):
    h, p, g = site
    decide(h)
    send(site)
    for state, expected in [("IN_PROGRESS", "processing"), ("EXPIRED", "unknown")]:
        assert (
            live.dispatch(
                h,
                p,
                NOW,
                lambda path, *args: dict(status=state)
                if path.endswith("333")
                else g(path, *args),
            )
            == expected
        )


def test_interrupted(site):
    h, p, g = site
    decide(h)
    send(site)

    def interrupt(path, *args):
        if path.endswith("333"):
            h.stop(True)
        return g(path, *args)

    with pytest.raises(ValueError):
        live.dispatch(h, p, NOW, interrupt)
    assert len(g.sent) == 1


def test_bridge(site, monkeypatch):
    h, p, g = site
    monkeypatch.setattr(live, "poll", lambda *a: dict(partial=0, held=0))
    monkeypatch.setattr(live, "fetch", lambda *a: dict(data=[dict(quota_usage=0)]))
    assert live.check(h, p, NOW)["partial"] == 0
    values = iter(["idle", "prepared", "processing", KeyboardInterrupt()])

    def act(*a):
        v = next(values)
        if isinstance(v, BaseException):
            raise v
        return v

    monkeypatch.setattr(live, "dispatch", act)
    monkeypatch.setattr(live.time, "sleep", lambda n: None)
    with pytest.raises(KeyboardInterrupt):
        live.watch(h, p)
    monkeypatch.setattr(live, "dispatch", lambda *a: 1 / 0)
    monkeypatch.setattr(
        live.time, "sleep", lambda n: (_ for _ in ()).throw(KeyboardInterrupt())
    )
    monkeypatch.setattr(live, "poll", lambda *a: 1 / 0)
    with pytest.raises(KeyboardInterrupt):
        live.watch(h, p)


def test_runner(site, monkeypatch):
    h, p, g = site
    model = live.Independent(None, stopped=lambda: False)
    monkeypatch.setattr(live.Independent, "from_config", lambda *a: model)
    outcomes = iter(["waiting", "failed", "decided", "stopped"])
    monkeypatch.setattr(live.Live, "cycle", lambda *a: dict(status=next(outcomes)))
    monkeypatch.setattr(live.time, "sleep", lambda n: None)
    with pytest.raises(StopIteration):
        live.run(h.root, "config", False)


def test_explicit_pause_prevents_unbounded_paid_loop(site):
    h, p, g = site
    decide(h, "threads_search")
    assert send(site) == "read"
    h.cycle(NOW, Agent(30, "threads_search", "New"))
    assert send(site) == "read"
    assert h.status()["queued"] == 0


def test_real_schema_paths(site):
    from types import SimpleNamespace

    h, p, g = site

    def create(**args):
        frame = json.loads(args["input"][1]["content"])
        public = frame["scope"] == "public"
        assert (
            "publish"
            in args["text"]["format"]["schema"]["properties"]["action"]["enum"]
        ) == public
        assert bool(args["tools"]) == public
        choice = Agent(action="publish" if public else "reply", text="Text").complete(
            frame
        )
        return SimpleNamespace(
            status="completed", output=[], output_text=json.dumps(choice)
        )

    agent = live.Independent(SimpleNamespace(create=create), stopped=lambda: False)
    assert h.cycle(NOW, agent)["effect"] == "queued"
    h.enqueue("a", "chat", "message", "Hi")
    assert h.cycle(NOW, agent)["effect"] == "shadow_only"
    assert send(site) == "prepared"
    assert send(site) == "confirmed"
    assert send(site) == "idle"


def test_stale_status(site):
    h, p, g = site
    decide(h)
    send(site)
    h.stop(True)
    h.stop(False)
    assert (
        Portal(h, owner=True).view("operator")["decisions"][0]["effect"] == "cancelled"
    )


def test_container_failure_does_not_starve_queue(site):
    h, p, g = site
    decide(h)
    send(site)

    def down(route, *args):
        if route.endswith("333"):
            raise TimeoutError()
        return g(route, *args)

    assert [live.dispatch(h, p, NOW, down) for _ in range(6)] == ["processing"] * 4 + [
        "unknown",
        "idle",
    ]
