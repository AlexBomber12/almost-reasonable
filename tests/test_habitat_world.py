from datetime import timedelta
import json
import pytest
from app.habitat import Habitat, LabError
from app.habitat_world import follow, Wikipedia
from tests.test_habitat import Agent, NOW


class Ask(Agent):
    public_lookup = True

    def __init__(self, query="ru:свечение"):
        super().__init__(15, "research", query, question_key="light")

    def complete(self, frame):
        answer = super().complete(frame)
        if not frame["memory"]:
            answer["updates"] = [
                dict(
                    key="light",
                    text="What glows?",
                    kind="question",
                    sources=answer["based_on"],
                    reason="curiosity",
                    base_revision=0,
                )
            ]
        return answer


@pytest.fixture
def home(tmp_path):
    return Habitat.create(tmp_path / "lab")


def test_only_public_chosen_read_once_even_after_restart(home):
    calls = []

    def lookup(query):
        calls.append(query)
        return ("fixture", "evidence")

    assert follow(home, lookup) == "idle"
    home.enqueue("a", "private", "message", "CANARY")
    home.cycle(NOW, Agent())
    first = home.cycle(NOW, Ask())
    assert follow(home, lookup) == "queued"
    assert follow(Habitat(home.root), lookup) == "idle"
    with pytest.raises(LabError, match="research_duplicate"):
        home.enqueue(
            "public",
            "extra",
            "research",
            "dup",
            source="fixture",
            parent=first["operation"],
        )
    model = Agent()
    assert home.cycle(NOW, model)["status"] == "decided"
    evidence = model.frames[0]["sources"][0]
    assert evidence["text"] == "evidence" and evidence["parent"] == first["operation"]
    assert "light@1" in evidence["source"]
    assert not model.frames[0]["pending"]
    assert follow(home, lookup) == "idle"
    home.cycle(NOW + timedelta(minutes=16), Ask(" RU:СВЕЧЕНИЕ "))
    assert follow(home, lookup) == "duplicate"
    assert calls == ["ru:свечение"]
    assert home.status()["queued"] == 0


def test_crash_and_stop_fence(home):
    home.stop(True)
    assert follow(home, None) == "stopped"
    home.stop(False)
    home.cycle(NOW, Ask())

    def crash(q):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        follow(home, crash)
    assert follow(Habitat(home.root), None) == "unknown"
    assert follow(home, None) == "idle"
    assert not home.status()["queued"]
    home.cycle(NOW + timedelta(minutes=20), Ask("new"))

    def stop(q):
        home.stop(True)
        home.stop(False)
        return ("ignored", "evidence")

    assert follow(home, stop) == "stopped"
    assert not home.status()["queued"]


def test_read_failure_and_delayed_revision(home):
    home.cycle(NOW, Ask())

    class Change(Agent):
        def complete(self, frame):
            return super().complete(frame) | dict(
                updates=[
                    dict(
                        key="light",
                        text="changed",
                        kind="question",
                        reason="new",
                        sources=[frame["trigger_id"]],
                        base_revision=1,
                    )
                ]
            )

    home.cycle(NOW + timedelta(minutes=16), Change(15))
    assert follow(home, None) == "superseded"
    assert home.cycle(NOW + timedelta(minutes=32), Ask("new"))["status"] == "decided"

    def fail(q):
        raise TimeoutError

    assert follow(home, fail) == "unavailable"
    assert not home.status()["queued"]


class Connection:
    def __init__(self, host, timeout):
        assert host == "ru.wikipedia.org" and timeout <= 10
        self.closed = False

    def request(self, method, path, headers):
        assert method == "GET" and path.startswith("/w/rest.php/v1/search/page?")
        assert "User-Agent" in headers and " " not in path

    def getresponse(self):
        return self

    def read(self, limit):
        return self.body[:limit]

    def close(self):
        self.closed = True


def test_encodes_untrusted_query_and_sanitizes_snippet():
    conn = Connection("ru.wikipedia.org", 5)
    wiki = Wikipedia(lambda *args, **kw: conn)
    conn.status = 200
    conn.body = json.dumps(
        {
            "pages": [
                {"id": 42, "title": "Title", "excerpt": "<span>Test</span> &amp; text"}
            ]
        }
    ).encode()
    source, text = wiki("ru:любой ?#&")
    assert conn.closed and "curid=42" in source and "Test & text" in text
    assert "<span>" not in text
    for bad in [
        "xx:query",
        "ru:",
        "ru:" + "z" * 512,
        "en:e@example.org",
        "en:https://example.org",
    ]:
        with pytest.raises(ValueError):
            wiki(bad)
    for status, body in [
        (302, b""),
        (200, b"x" * 65537),
        (200, b'{"pages":[]}'),
        (200, b'{"pages":[{}]}'),
        (200, b'{"pages":[{"id":-1}]}'),
    ]:
        conn.status, conn.body = status, body
        with pytest.raises(ValueError):
            wiki("ru:test")


def test_old_shadow_choice_cannot_be_promoted_and_stop_revokes(home):
    ask = Ask()
    ask.public_lookup = False
    home.cycle(NOW, ask)
    assert follow(home, None) == "idle"
    home.enqueue(
        "public",
        "answer",
        "research",
        "old",
        source="fixture",
        parent=home.inspect("public")["operations"][0]["operation"],
    )
    home.cycle(NOW, Ask("nested"))
    assert follow(home, None) == "chain_limit"
    home.cycle(NOW + timedelta(minutes=16), Ask("later"))
    home.stop(True)
    home.stop(False)
    assert follow(home, None) == "stopped"


def test_runner_explicit_read_switch(home, monkeypatch, capsys):
    from app.habitat import HabitatSol
    from app.habitat_cli import main

    path = str(home.root)
    with home._open() as db, db:
        db.execute("INSERT INTO archive VALUES('synthetic',1)")
    model = HabitatSol(None, stopped=lambda: True, max_calls=2)
    monkeypatch.setattr(HabitatSol, "from_config", lambda *a: model)
    assert main([path, "run", "--fixture", "ignored", "--allow-wikipedia"]) == 1
    assert "model_required" in capsys.readouterr().out
    assert (
        main([path, "run", "--config", "dummy", "--allow-paid", "--allow-wikipedia"])
        == 1
    )
    assert "stopped" in capsys.readouterr().out
    assert model.public_lookup and "Wikipedia" in model.instructions


def test_external_pilot_stop_suppresses_the_read(home):
    home.cycle(NOW, Ask())
    assert follow(home, None, halted=lambda: True) == "stopped"
    assert not home.status()["queued"]
