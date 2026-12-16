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
    ):
        self.calls = []
        self.query = query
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
        if self.query and "private_search" not in data:
            return done(Agent(action="lookup", text=self.query).complete(data))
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
    assert not any(c["tools"] for c in s.calls)
    assert not Portal(home).view("b")["common"]


def test_stop(home):
    s = Script(hook=lambda: home.stop(True))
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
