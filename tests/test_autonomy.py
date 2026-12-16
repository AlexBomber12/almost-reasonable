"""Ordinary chat, real model boundary, deterministic external responses."""

import json
from datetime import timedelta
from types import SimpleNamespace as NS
import pytest
from app.habitat_live import Independent, Live
from app.habitat_views import Portal
from tests.test_habitat import Agent, NOW
from tests.test_habitat_web import search


class Script:
    def __init__(
        self,
        *,
        query="optical audio",
        idea="Sound from grooves",
        allow=True,
        hook=lambda: None,
        more=(),
    ):
        self.calls = []
        self.query = query
        self.queries = iter([query, *more] if query else [])
        self.idea = idea
        self.allow = allow
        self.hook = hook

    def create(self, **req):
        self.calls.append(req)

        def done(data, output=()):
            return NS(status="completed", output=output, output_text=json.dumps(data))

        if isinstance(req["input"], str):
            return done("result", [search("https://example.org/study")])
        data = json.loads(req["input"][1]["content"])
        if "candidate" in data:
            self.hook()
            return done(dict(allow=self.allow))
        query = next(self.queries, None)
        if query:
            return done(Agent(action="lookup", text=query).complete(data))
        choice = Agent(delay=60, action="reply", text="Answer").complete(data)
        if self.idea:
            choice["updates"] = [
                dict(
                    kind="intention",
                    key="topic",
                    text=self.idea,
                    reason="PRIVATE reason",
                    sources=[data["trigger_id"]],
                    base_revision=0,
                )
            ]
        return done(choice)


@pytest.fixture
def home(tmp_path):
    h = Live.create(tmp_path / "lab")
    h.cycle(NOW, Agent(delay=4320))
    Portal(h).act(
        "a",
        dict(
            action="send",
            id="chat",
            post=None,
            text="PRIVATE question",
            confirmed=True,
            autonomy=True,
        ),
    )
    return h


def run(h, script, now=NOW):
    return h.cycle(now, Independent(script, stopped=lambda: False))


def test_chat_to_wake(home):
    s = Script()
    assert run(home, s)["status"] == "decided"
    external = [r for r in s.calls if r["tools"]]
    assert len(external) == 1 and external[0]["input"] == s.query
    assert "PRIVATE" not in str(external)
    portal = Portal(home)
    turn = portal.view("a")["turns"][0]
    assert turn["query"] == s.query and turn["web"] == ["https://example.org/study"]
    assert turn["intention"] == s.idea
    assert portal.view("b")["common"] == [s.idea]
    assert "PRIVATE" not in str(portal.view("b"))
    portal.act("a", dict(action="erase", confirmed=True))
    agent = Agent()
    assert Live(home.root).cycle(NOW + timedelta(hours=1), agent)["status"] == "decided"
    assert s.idea in str(agent.frames) and "PRIVATE" not in str(agent.frames)
    assert "example.org" not in str(agent.frames)


@pytest.mark.parametrize(
    "secret",
    ["name@example.org", "https://private.invalid/a", "123456789012", "a" * 180],
)
def test_local_block(home, secret):
    s = Script(query=secret, idea=secret)
    assert run(home, s)["status"] == "decided"
    assert not any(c["tools"] for c in s.calls)
    assert not Portal(home).view("b")["common"]


def test_repeat(home):
    assert run(home, Script(query=""))["status"] == "decided"
    Portal(home).act(
        "a",
        dict(
            action="send",
            id="again",
            post=None,
            text="another",
            confirmed=True,
            autonomy=True,
        ),
    )
    assert run(home, Script(query=""))["status"] == "decided"
    assert Portal(home).view("b")["common"] == ["Sound from grooves"]


def test_legacy(tmp_path):
    h = Live.create(tmp_path / "lab")
    h.cycle(NOW, Agent(delay=4320))
    h.enqueue("a", "chat", "message", "old")
    s = Script()
    assert run(h, s)["status"] == "failed"
    assert len(s.calls) == 1
    assert not Portal(h).view("b")["common"]


def test_veto(home):
    s = Script(allow=False)
    assert run(home, s)["status"] == "decided"
    assert [c["input"] for c in s.calls if c["tools"]] == [s.query]
    assert not Portal(home).view("b")["common"]


def test_stop(home):
    class Stop(Script):
        def create(self, **req):
            result = super().create(**req)
            home.stop(True)
            return result

    s = Stop()
    assert run(home, s)["status"] == "failed"
    assert not any(c["tools"] for c in s.calls)
    assert not Portal(home).view("b")["common"]


def test_no_pressure(home):
    s = Script(query="", idea="")
    assert run(home, s)["status"] == "decided"
    assert len(s.calls) == 1
    assert not Portal(home).view("b")["common"]


def test_erasure(home):
    s = Script(
        query="",
        hook=lambda: Portal(home).act("a", dict(action="erase", confirmed=True)),
    )
    assert run(home, s)["status"] == "erased"
    assert not Portal(home).view("b")["common"]


def test_free_research(home):
    queries = [
        'site:loc.gov "IRENE" 3D scanning: 78 rpm',
        "https://www.loc.gov/audio/",
        "10.12345/abcdef",
        *[f"цилиндры {n} кГц" for n in range(10)],
    ]
    s = Script(query="password: verysecret", more=queries, idea="", allow=False)
    assert run(home, s)["status"] == "decided"
    assert [c["input"] for c in s.calls if c["tools"]] == queries
    assert len(s.calls) == len(queries) * 2 + 2
    assert "verysecret" not in str(s.calls[1:])
    assert "PRIVATE" not in str([c for c in s.calls if c["tools"]])
    t = Portal(home).view("a")["turns"][0]
    assert t["queries"] == queries and t["web"] == ["https://example.org/study"]
    assert t["blocked"] == 1
    assert queries[0] not in str(Portal(home).view("b"))


@pytest.mark.parametrize(
    "secret",
    [
        "Bearer sample-value",
        "пароль мойкод",
        "sk-proj-abcdefghijklmnopqrst",
        "https://example.org/?token=xyz",
        "PRIVATE question",
        "site:example.org PRIVATE question",
        "https://user:pass@example.org",
        "phone +1 234 567 8901",
    ],
)
def test_query_secrets(home, secret):
    s = Script(query=secret, idea="")
    assert run(home, s)["status"] == "decided"
    assert not any(c["tools"] for c in s.calls)


def test_retry(home):
    class Retry(Script):
        def create(self, **req):
            if req["input"] == "first":
                raise TimeoutError()
            return super().create(**req)

    s = Retry(query="first", more=["retry"], idea="")
    assert run(home, s)["status"] == "decided"
    assert Portal(home).view("a")["turns"][0]["queries"] == ["retry"]
    retry_frame = json.loads(s.calls[1]["input"][1]["content"])
    assert retry_frame["private_search"][0]["error"] == "timeout"
    assert retry_frame["private_search"][0]["query"] == "first"


def test_erase_mid_search(home):
    class Erase(Script):
        def create(self, **req):
            if req["tools"]:
                Portal(home).act("a", dict(action="erase", confirmed=True))
            return super().create(**req)

    s = Erase(more=["again"])
    assert run(home, s)["status"] == "erased"
    assert len(s.calls) == 2


@pytest.mark.parametrize("action", ["research", "search"])
def test_manual(tmp_path, action):
    h = Live.create(tmp_path / "lab")
    h.cycle(NOW, Agent(delay=4320))
    Portal(h).act(
        "b", dict(action=action, id="manual", confirmed=True, text="first query")
    )
    s = Script(query="more" if action == "research" else "", idea="")
    assert run(h, s)["status"] == "decided"
    assert [c["input"] for c in s.calls if c["tools"]] == (
        ["first query", "more"] if action == "research" else ["first query"]
    )


@pytest.mark.parametrize(
    "error", [type("APITimeoutError", (Exception,), {}), ValueError]
)
def test_provider(home, error):
    class Service(Script):
        def create(self, **req):
            if req["input"] == "first":
                raise error()
            return super().create(**req)

    s = Service(query="first", more=["retry"], idea="")
    status = run(home, s)["status"]
    assert status == ("failed" if error is ValueError else "decided")


def test_live_progress(home):
    states = []

    class Observe(Script):
        def create(self, **req):
            ui = Portal(Live(home.root))
            turn = ui.view("a")["turns"][0]
            assert turn["status"] == "running"
            states.append(turn.get("progress"))
            assert not ui.view("b")["turns"]
            return super().create(**req)

    s = Observe(more=["further"], idea="")
    assert run(home, s)["status"] == "decided"
    assert states == [
        None,
        dict(stage="search", number=1),
        dict(stage="read", number=1),
        dict(stage="search", number=2),
        dict(stage="read", number=2),
    ]
    assert "progress" not in Portal(home).view("a")["turns"][0]


def test_manual_refinement(tmp_path):
    h = Live.create(tmp_path / "lab")
    h.cycle(NOW, Agent(delay=4320))
    h.enqueue("b", "prior", "message", "unrelated private history")
    h.cycle(NOW, Agent(delay=4320))
    Portal(h).act(
        "b", dict(action="research", id="manual", confirmed=True, text="optical audio")
    )
    s = Script(
        query="optical audio",
        more=[
            "site:loc.gov optical audio",
            "unrelated private history",
            "password: private",
        ],
        idea="",
    )
    assert run(h, s)["status"] == "decided"
    assert [c["input"] for c in s.calls if c["tools"]] == [
        "optical audio",
        "optical audio",
        "site:loc.gov optical audio",
    ]
    assert Portal(h).view("b")["turns"][-1]["blocked"] == 2
