"""Free choices, a controlled clock, synthetic events and no network."""

from datetime import datetime, UTC, timedelta
import json
import pytest
from app.habitat import Habitat, HabitatSol, LabError
from types import SimpleNamespace


NOW = datetime(2026, 1, 1, tzinfo=UTC)


class Agent:
    def __init__(self, delay=None, action="no_action", text="", **fields):
        self.frames = []
        self.fields = (
            dict(
                wake_minutes=delay,
                action=action,
                text=text,
                reason="recorded",
                updates=[],
                question_key=None,
            )
            | fields
        )

    def complete(self, frame):
        self.frames.append(frame)
        return self.fields | dict(based_on=[frame["trigger_id"]])


@pytest.fixture
def home(tmp_path):
    return Habitat.create(tmp_path / "lab")


def test_coalescing_choice_and_pause(home):
    model = Agent(30)
    first = home.cycle(NOW, model)
    assert first["decision"]["action"] == "no_action"
    assert first["decision"]["wake_minutes"] == 30
    assert home.cycle(NOW, model)["status"] == "waiting"
    later = NOW + timedelta(days=400)
    reopened = Habitat(home.root)
    assert reopened.cycle(later, Agent(0))["status"] == "decided"
    assert reopened.cycle(later + timedelta(days=500), model)["status"] == "paused"
    assert len(model.frames) == 1 and "checkpoint" not in json.dumps(model.frames[0])
    assert reopened.status()["next_wake"] is None
    with pytest.raises(LabError, match="clock_regressed"):
        reopened.cycle(NOW, model)


def test_durable_inbox_is_available_during_inference(home):
    class Concurrent(Agent):
        def complete(self, frame):
            other = Habitat(home.root)
            assert other.enqueue("a", "id", "message", "canary") == "queued"
            assert other.enqueue("a", "id", "message", "canary") == "queued"
            with pytest.raises(LabError, match="event_conflict"):
                other.enqueue("a", "id", "message", "changed")
            assert other.status()["queued"] == 1
            with pytest.raises(LabError, match="busy"):
                other.cycle(NOW, self)
            return super().complete(frame)

    assert home.cycle(NOW, Concurrent(0))["status"] == "decided"
    assert home.enqueue("b", "id", "message", "separate") == "queued"
    assert home.result("a", "id") == {"status": "queued"}
    assert home.result("b", "other") == {"status": "absent"}
    a = Agent(None, "reply", "A")
    assert home.cycle(NOW, a)["decision"]["text"] == "A"
    assert home.result("a", "id")["decision"]["text"] == "A"
    assert home.enqueue("a", "id", "message", "canary") == "decided"
    assert "separate" not in json.dumps(a.frames)
    b = Agent()
    assert home.cycle(NOW, b)["scope"] == "b"
    assert "canary" not in json.dumps(b.frames)
    assert home.cycle(NOW, b)["status"] == "paused"
    assert len(b.frames) == 1
    assert "canary" not in json.dumps(home.status())


def test_stop_blocks_admission_and_commit(home):
    home.stop(True)
    assert home.cycle(NOW, Agent())["status"] == "stopped"
    home.stop(False)

    class Stop(Agent):
        def complete(self, frame):
            home.stop(True)
            return super().complete(frame)

    assert home.cycle(NOW, Stop())["error"] == "stopped"
    home.stop(False)
    assert home.cycle(NOW, Agent())["status"] == "waiting"
    assert home.status()["last_status"] == "failed"


def test_recover_unknown_once(home):
    class Crash(Agent):
        def complete(self, frame):
            raise KeyboardInterrupt

    home.enqueue("a", "one", "message", "hello")
    with pytest.raises(KeyboardInterrupt):
        home.cycle(NOW, Crash())
    other = Habitat(home.root)
    assert other.result("a", "one")["status"] == "running"
    model = Agent()
    assert other.cycle(NOW, model)["scope"] == "public"
    assert other.result("a", "one")["status"] == "unknown"
    assert other.enqueue("a", "one", "message", "hello") == "unknown"
    assert len(model.frames) == 1


def test_research_followup_draft_discussion_and_separation(home):
    w = Agent(0, "research", "question", question_key="q")

    def ask(frame):
        return Agent.complete(w, frame) | dict(
            updates=[
                dict(
                    key="q",
                    text="question",
                    kind="question",
                    sources=[frame["trigger_id"]],
                    reason="curiosity",
                    base_revision=0,
                )
            ]
        )

    w.complete = ask
    result = home.cycle(NOW, w)
    home.enqueue(
        "public",
        "answer",
        "research",
        "evidence",
        source="fixture",
        parent=result["operation"],
    )
    draft = home.cycle(NOW, Agent(None, "draft", "claim"))
    assert draft["status"] == "decided"
    assert home.status()["next_wake"] is None
    home.enqueue(
        "public", "post", "post", "claim", source="mock", parent=draft["operation"]
    )
    home.enqueue(
        "public", "comment", "comment", "objection", source="mock", parent="post"
    )
    assert home.cycle(NOW, Agent())["scope"] == "public"
    home.enqueue("a", "chat", "message", "why?", parent="post")
    explain = Agent(None, "reply", "recorded")
    assert home.cycle(NOW, explain)["scope"] == "a"
    assert explain.frames[0]["origin"]["operation"] == draft["operation"]
    assert home.cycle(NOW, explain)["status"] == "paused"


@pytest.mark.parametrize("delay", [True, -1, 5, 1.0, 99999999, "later"])
def test_invalid_schedule(home, delay):
    assert home.cycle(NOW, Agent(delay))["error"] == "invalid_decision"


def test_private_message_cannot_drive_public_clock(home):
    home.enqueue("a", "one", "message", "wake up")
    assert home.cycle(NOW, Agent(15))["error"] == "invalid_decision"
    assert home.cycle(NOW, Agent())["status"] == "decided"
    assert home.status()["next_wake"] == (NOW + timedelta(hours=6)).isoformat()
    for scope, kind in [
        ("public", "wake"),
        ("public", "message"),
        ("a", "research"),
        ("a", "post"),
        ("public", "bad"),
    ]:
        with pytest.raises(LabError):
            home.enqueue(scope, "x", kind, "not allowed")
    with pytest.raises(LabError):
        home.stop("yes")
    with pytest.raises(LabError):
        home.cycle(NOW.replace(tzinfo=None), Agent())


def test_new_adapter_is_explicit(home):
    payload = dict(Agent(60).fields, based_on=["initial"])

    def create(**kwargs):
        assert "wake_minutes" in kwargs["text"]["format"]["schema"]["required"]
        assert "checkpoint" not in kwargs["input"][0]["content"]
        return SimpleNamespace(status="completed", output_text=json.dumps(payload))

    model = HabitatSol(
        SimpleNamespace(create=create), stopped=lambda: False, max_calls=1
    )
    assert model.complete({}) == payload
    assert HabitatSol.version == home.version


def test_replay_receipt_is_not_a_model_turn(home):
    for _ in range(2):
        assert (
            home.enqueue("public", "p", "post", "old", source="fixture") == "recorded"
        )
    assert home.result("public", "p") == {"status": "recorded"}
    with pytest.raises(LabError, match="event_conflict"):
        home.enqueue("public", "p", "comment", "new", source="fixture")
    with pytest.raises(LabError, match="use_cycle"):
        home.step("manual", "id", Agent())
    with pytest.raises(LabError, match="use_enqueue"):
        home.add("manual", "public", "wake", "invented")
    assert home.cycle(NOW, Agent())["status"] == "decided"


def test_recover_before_model_admission(home, monkeypatch):
    home.enqueue("a", "x", "message", "hello")

    def crash(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(home, "_step_locked", crash)
    with pytest.raises(KeyboardInterrupt):
        home.cycle(NOW, Agent())

    class Invalid(Agent):
        def complete(self, frame):
            return {}

    reopened = Habitat(home.root)
    assert reopened.cycle(NOW, Invalid())["error"] == "invalid_decision"
    assert reopened.result("a", "x")["status"] == "failed"


def test_stop_during_projection_and_public_replacement(home, monkeypatch):
    project = home._context

    def pause(*args):
        frame = project(*args)
        home.stop(True)
        return frame

    monkeypatch.setattr(home, "_context", pause)
    model = Agent()
    assert home.cycle(NOW, model)["error"] == "stopped"
    assert model.frames == []


def test_confirmed_legacy_posts_only(home, tmp_path):
    import sqlite3
    from hashlib import sha256

    source = tmp_path / "archive.sqlite"
    with sqlite3.connect(source) as db:
        db.execute(
            "CREATE TABLE threads_outbox(account_ref,publication_type,provider_publication_id,content,content_fingerprint,state,dispatch_evidence,updated_at,privacy_authorized)"
        )
        good = [
            "own",
            "post",
            "123",
            "Old",
            sha256(b"old").hexdigest(),
            "confirmed",
            "provider_publication_details_verified",
            NOW.isoformat(),
            1,
        ]
        db.execute("INSERT INTO threads_outbox VALUES(?,?,?,?,?,?,?,?,?)", good)
        for i, bad in [
            (0, "other"),
            (1, "reply"),
            (2, None),
            (5, "sending"),
            (6, "unknown"),
            (8, 0),
        ]:
            row = good.copy()
            row[i] = bad
            db.execute("INSERT INTO threads_outbox VALUES(?,?,?,?,?,?,?,?,?)", row)
    assert home.inherit(source, "own") == 1
    with sqlite3.connect(source) as db:
        db.execute(
            "UPDATE threads_outbox SET updated_at=?",
            ((NOW + timedelta(days=1)).isoformat(),),
        )
    with pytest.raises(LabError, match="archive_conflict"):
        home.inherit(source, "own")
    with sqlite3.connect(source) as db:
        db.execute("UPDATE threads_outbox SET updated_at=?", (NOW.isoformat(),))
    assert home.inherit(source, "own") == 1
    with pytest.raises(LabError, match="archive_bound"):
        home.inherit(source, "other")
    with sqlite3.connect(source) as db:
        db.execute("UPDATE threads_outbox SET content='changed'")
    with pytest.raises(LabError, match="archive_invalid"):
        home.inherit(source, "own")
    assert home.status()["inherited_posts"] == 1
    assert home.inspect("public")["event_count"] == 1
    home.enqueue("a", "chat", "message", "why?", parent="123")
    agent = Agent()
    assert home.cycle(NOW, agent)["status"] == "decided"
    frame = agent.frames[0]
    assert frame["origin"] is None
    assert [x["source"] for x in frame["sources"] if x["kind"] == "post"] == [
        "inherited:threads:123:" + NOW.isoformat()
    ]
    with pytest.raises(LabError, match="archive_closed"):
        home.inherit(source, "own")


def test_pilot_fence_survives_lost_journal():
    from app.habitat import PilotWallet

    reservations = set()
    settled = []

    def reserve(key):
        if key in reservations:
            return False
        reservations.add(key)
        return True

    broker = SimpleNamespace(
        reserve=reserve,
        settle=lambda *a: settled.append(a),
        lane="private_sol",
        policy=("sol", 40000000, 400000),
        snapshot=lambda: {"next_reservation_microusd": 400000},
    )
    wallet = PilotWallet(broker)
    assert not wallet.reserve("without-slot")
    wallet.arm(1)
    assert wallet.reserve("first")
    assert not wallet.reserve("repeat")
    wallet.settle("first", {"total_tokens": 1})
    assert settled[0][0] in reservations
    with pytest.raises(ValueError):
        wallet.settle("foreign", {})
    reopened = PilotWallet(broker)
    reopened.arm(1)
    assert not reopened.reserve("after-loss")
    with pytest.raises(ValueError):
        reopened.arm(38)
    broker.snapshot = lambda: {"next_reservation_microusd": 500000}
    with pytest.raises(ValueError):
        reopened.arm(2)
    with pytest.raises(ValueError):
        HabitatSol(None, stopped=lambda: False, max_calls=38)


def test_freshness_pilot_uses_single_stable_slot_and_validates_replay(
    home, monkeypatch
):
    from app.habitat import PilotWallet
    from app.continuity_sol import Sol

    reservations = []
    broker = SimpleNamespace(
        policy=(),
        lane="private_sol",
        snapshot=lambda: {"next_reservation_microusd": 400000},
        reserve=lambda slot: reservations.append(slot) or True,
    )

    def create(**kw):
        assert responses.budget.reserve("sdk")
        trigger = json.loads(kw["input"][1]["content"])["trigger_id"]
        return SimpleNamespace(
            status="completed",
            output_text=json.dumps(Agent().fields | dict(based_on=[trigger])),
        )

    responses = SimpleNamespace(budget=broker, create=create)
    raw = HabitatSol(responses, stopped=lambda: False, max_calls=1)
    monkeypatch.setattr(Sol, "from_config", lambda *a: raw)
    model = HabitatSol.from_config("example", home.root)
    assert isinstance(responses.budget, PilotWallet)
    assert home.cycle(NOW, model)["status"] == "decided"
    assert (
        Habitat(home.root).cycle(NOW + timedelta(days=2), model)["error"]
        == "operation_limit"
    )
    assert reservations == ["habitat-pilot-v1-1"]


def test_virtual_72h_without_requests_or_automatic_retries(home):
    model = Agent()
    decisions = 0
    for hour in range(72):
        result = Habitat(home.root).cycle(NOW + timedelta(hours=hour), model)
        if hour % 6 == 0:
            assert result["status"] == "decided"
            decisions += 1
        else:
            assert result["status"] == "waiting"
    assert len(model.frames) == decisions == 12
