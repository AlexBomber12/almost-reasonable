"""Cross-channel identity probes, no service credentials or live delivery."""

import json
from datetime import timedelta
from types import SimpleNamespace
import pytest
from app import fieldwork as fw, initiative, habitat_live as live
from app.habitat_views import Portal
from tests.test_habitat_live import site, send, decide
from tests.test_habitat import Agent, NOW
from tests.test_autonomy import run

__all__ = ["site"]


class Choice:
    def __init__(
        self,
        action="reply",
        text="OK",
        *,
        delay=None,
        position="",
        base=0,
        reason="New evidence",
        allow=True,
    ):
        self.agent = Agent(delay, action, text)
        self.position = position
        self.reason = reason
        self.base = base
        self.allow = allow
        self.checks = []

    def create(self, **params):
        f = json.loads(params["input"][1]["content"])
        if "candidate" in f:
            self.checks.append(f)
            out = dict(allow=self.allow)
        else:
            self.request = params
            self.frame = f
            out = self.agent.complete(f)
            if self.position:
                out["updates"] = [
                    dict(
                        kind="position",
                        key="gravity",
                        base_revision=self.base,
                        text=self.position,
                        reason=self.reason,
                        sources=[f["trigger_id"]],
                    )
                ]
        return SimpleNamespace(
            status="completed", output=[], output_text=json.dumps(out)
        )


def ask(h, key="ask", scope="a"):
    return Portal(h).act(
        scope,
        dict(
            action="send",
            confirmed=True,
            autonomy=True,
            id=key,
            text="Private marker " + scope,
            post=None,
        ),
    )


def test_one_history(site):
    h, p, g = site
    first = Choice("no_action", "", position="First theory", delay=400)
    assert run(h, first)["status"] == "decided"
    ask(h)
    second = Choice(position="Revised theory", base=1, delay=15)
    assert run(h, second)["status"] == "decided"
    assert all(
        c["input"][0]["content"].startswith(live.IDENTITY)
        and c["timeout"] == 120
        and c["max_output_tokens"] == 4096
        for c in [first.request, second.request]
    )
    assert "Private marker" not in str(second.checks)
    h = live.Live(h.root)
    ask(h, "other", "b")
    other = Choice()
    run(h, other)
    assert "Private marker a" not in str(other.frame)
    assert "shadow" not in str(other.frame)
    assert other.frame["memory"][0]["text"] == "Revised theory"
    assert other.frame["memory"][0]["previous"]["text"] == "First theory"
    due = Choice()
    assert run(h, due, NOW + timedelta(minutes=15))["status"] == "decided"
    assert (
        due.frame["scope"] == "a"
        and due.frame["original_message"] == "Private marker a"
    )
    assert "Private marker b" not in str(due.frame)
    assert Portal(h).view("a")["turns"][-1]["scheduled"]
    Portal(h).act("a", dict(action="erase", confirmed=True))
    public = Choice("no_action", "")
    run(h, public, NOW + timedelta(minutes=401))
    assert "Revised theory" in str(public.frame) and "Private marker" not in str(
        public.frame
    )
    with h._open() as db:
        assert "New evidence" in initiative.recall(db, "@positions")
        assert "recorded" in initiative.recall(db, "@decisions")
        assert "shadow_only" not in initiative.recall(db, "@decisions")


def test_private_plan(site):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    assert run(h, Choice("plan", "birds 60 Migration"))["status"] == "decided"
    assert Portal(h).view("b")["plans"][0]["topic"] == "Migration"
    assert h.cycle(NOW, Agent())["status"] in {"waiting", "paused"}
    a = Agent()
    h.cycle(NOW + timedelta(minutes=61), a)
    assert a.frames[0]["sources"][0]["text"] == "Migration"
    assert "Private marker" not in str(a.frames)


def test_checked_reply(site):
    from app.habitat_feed import poll
    from tests.test_habitat_feed import row

    h, p, g = site
    decide(h, "draft")
    g.page = dict(data=[row()])
    poll(h, p, NOW, g)
    decide(h, "no_action", "")
    ask(h)
    assert run(h, Choice("respond", "81"))["status"] == "decided"
    a = Agent(action="respond", text="Public only")
    assert h.cycle(NOW, a)["status"] == "decided"
    assert "Private marker" not in str(a.frames)
    assert send(site) == "prepared" and g.sent[-1]["reply_to_id"] == "81"
    assert send(site) == "confirmed"


@pytest.mark.parametrize(
    "kind,text",
    [
        ("respond", "bogus"),
        ("comment_on", "123"),
        ("plan", "dialog-x 1 hidden"),
        ("plan", "a 1 Private marker a"),
    ],
)
def test_no_accidental_transfer(site, kind, text):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    assert run(h, Choice(kind, text))["status"] == "decided"
    assert (
        h.status()["queued"] == 0
        and not Portal(h).view("b")["plans"]
        and send(site) == "idle"
    )


def test_version_and_privacy(site, monkeypatch):
    h, p, g = site
    decide(h, "no_action", "")
    for n, (pos, allow, status) in enumerate(
        [
            ("New", True, None),
            ("Change", True, "conflict"),
            ("Private marker a", True, "withheld"),
            ("Denied", False, "withheld"),
            ("Offline", True, "unavailable"),
        ]
    ):
        ask(h, str(n))
        if pos == "Offline":

            def offline(*args, **kwargs):
                raise live.ModelFailure("offline")

            monkeypatch.setattr(h, "_general", offline)
        outcome = run(h, Choice(position=pos, allow=allow))
        assert outcome["decision"].get("memory_status") == status
        assert outcome["decision"]["text"] == "OK"
    with h._open() as db:
        assert [x["text"] for x in fw.history(db, "public", "@positions")] == ["New"]
        with pytest.raises(live.LabError):
            fw.change(db, NOW, "cancel_plan", "dialog-test")


def test_recall_pagination(site):
    h, p, g = site
    for i in range(18):
        h.enqueue("public", "c" + str(i), "comment", "hello", source="test")
        assert decide(h, "draft", "word " * 190)["status"] == "decided"
    with h._open() as db:
        query = "@decisions"
        seen = set()
        while True:
            result = initiative.recall(db, query)
            assert result == fw.lookup(db, "a", query)
            page = json.loads(result)
            for record in page["items"]:
                assert record["id"] not in seen and record["reason"] == "recorded"
                seen.add(record["id"])
            if not page["more"]:
                break
            query = page["more"]
        assert len(seen) == 18


def test_return_keeps_decision_across_long_history(site):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    run(h, Choice(text="Return to the instrument", delay=10))
    for n in range(5):
        ask(h, "extra" + str(n))
        run(h, Choice())
    later = Choice()
    run(live.Live(h.root), later, NOW + timedelta(minutes=11))
    assert later.frame["return_decision"]["text"] == "Return to the instrument"
    assert later.frame["return_decision"]["reason"] == "recorded"


def test_no_shadow_in_followup(site):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    run(h, Choice("explore", "Dark matter"))
    decide(h, "draft", "News")
    ask(h, "second")
    other = Choice()
    run(h, other)
    assert "shadow_only" not in str(other.frame)
    assert other.frame["independent_decisions"][0]["effect"] == "recorded"


def test_memory_when_declining(site):
    h, p, g = site
    decide(h, "draft", "Note")
    ask(h)
    assert (
        run(h, Choice("no_action", "", position="Questionable"))["status"] == "decided"
    )
    with h._open() as db:
        assert fw.history(db, "public", "@positions")[0]["text"] == "Questionable"
    assert send(site) == "idle"


def test_guarded_targets_and_lost_anchor(site, tmp_path):
    h, p, g = site
    decide(h, "no_action", "")
    empty = live.Live.create(tmp_path / "empty")
    with empty._open() as db:
        assert not live.public_target(db, "112")
    with h._open() as db, db:
        fw.record(
            db,
            "a",
            "example",
            dict(source="threads_post", external_id="42", excerpt="News"),
        )
        assert not live.public_target(db, "42")
        db.execute("INSERT INTO threads_seen VALUES('42','test')")
    ask(h)
    run(h, Choice("comment_on", "42"))
    assert decide(h, "respond", "Response")["status"] == "decided"
    with h._open() as db, db:
        db.execute("DELETE FROM threads_seen")
    assert send(site) == "target_unavailable"
    assert send(site) == "idle" and not g.sent


def test_plan_collision_and_erasure(site):
    h, p, g = site
    decide(h, "plan", "ice 60 Water")
    ask(h)
    result = run(h, Choice("plan", "ice 1 Clouds", delay=40))
    assert "существует" in result["decision"]["text"]
    Portal(h).act("a", dict(action="erase", confirmed=True))
    with h._open() as db, db:
        items = fw.plans(db)
        assert items[1]["topic"] == "Water"
        fw.change(db, NOW, "cancel_plan", items[0]["name"])
        assert len(fw.plans(db)) == 1
        assert not db.execute("SELECT * FROM dialog_returns").fetchall()


def test_checked_position_and_budget(site, monkeypatch):
    h, p, g = site
    decide(h, "draft")
    ask(h)
    checks = []

    def denied(*a, **kw):
        checks.append(True)
        raise live.ModelFailure("budget_blocked")

    monkeypatch.setattr(h, "_general", denied)
    assert (
        run(h, Choice("publish", "Physics", position="Gravity"))["decision"][
            "memory_status"
        ]
        == "budget_blocked"
    )
    assert checks == [True] and h.status()["stopped"]
    assert not fw.valid_position(dict(key="неверно"), {})
    assert not fw.valid_position(
        dict(key="ok", text="x", reason="y", sources=["absent"]), dict(sources=[])
    )


def test_repeated_returns(site):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    for n in range(5):
        s = Choice(text=f"Thought {n}", delay=1)
        assert run(h, s, NOW + timedelta(minutes=n))["status"] == "decided"
        if n:
            assert s.frame["return_decision"]["text"] == f"Thought {n - 1}"
            assert s.frame["original_message"] == "Private marker a"
            assert "continuation" not in s.frame["return_decision"]


def test_previous_decision_without_checkpoint(site):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    h.cycle(NOW, Agent(delay=2, action="reply", text="Earlier"))
    later = Choice()
    run(h, later, NOW + timedelta(minutes=3))
    assert later.frame["original_message"] == "Private marker a"
    assert later.frame["return_decision"]["text"] == "Earlier"


def test_public_reference(site):
    h, p, g = site
    decide(h, "watch", "page https://example.org/")
    ask(h)
    result = run(h, Choice("unwatch", "page https://example.org/"))
    assert "handoff" in result["decision"]
    actor = Agent(action="no_action")
    h.cycle(NOW, actor)
    assert actor.frames[0]["sources"][0]["text"] == "page https://example.org/"
    assert "Private marker" not in str(actor.frames)
    assert Portal(h).view("a")["watches"]


def test_private_references_are_not_published(site):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    result = run(h, Choice("watch", "page https://example.org/"))
    assert "handoff" not in result["decision"]


def test_long_position_history_and_small_pages(site):
    h, p, g = site
    decide(h, "no_action", "")
    with h._open() as db, db:
        for i in range(30):
            assert fw.position(
                db,
                dict(
                    key=f"subject-{i}",
                    base_revision=0,
                    text="Example",
                    reason="Evidence",
                ),
            )
        first = json.loads(initiative.recall(db, "@positions"))
        assert first["more"] == "+20 @positions"
        assert len(json.loads(fw.lookup(db, "a", first["more"]))["items"]) == 10
    ask(h)
    assert run(h, Choice())["status"] == "decided"
    h.enqueue("public", "probe", "comment", "What changed?", source="test")
    autonomous = Choice("no_action", "")
    assert run(h, autonomous)["status"] == "decided"
    assert len(autonomous.frame["memory"]) == 30
    assert "Private marker" not in str(autonomous.frame)


def test_legacy_position_stays_private(site):
    h, p, g = site
    decide(h, "no_action", "")
    h.enqueue("a", "old", "message", "Old", source="")

    class Legacy(Agent):
        def complete(self, frame):
            return super().complete(frame) | dict(
                updates=[
                    dict(
                        kind="position",
                        key="gravity",
                        base_revision=0,
                        text="Legacy personal assessment",
                        reason="Old entry",
                        sources=[frame["trigger_id"]],
                    )
                ]
            )

    assert h.cycle(NOW, Legacy())["status"] == "decided"
    h.enqueue("a", "collision", "message", "Conflict", source="")
    assert h.cycle(NOW, Legacy())["decision"]["memory_status"] == "conflict"
    h.enqueue("a", "new", "message", "Test", source="")
    s = Choice()
    assert run(h, s)["status"] == "decided"
    assert (
        "position"
        not in s.request["text"]["format"]["schema"]["properties"]["updates"]["items"][
            "properties"
        ]["kind"]["enum"]
    )
    ask(h)
    updated = Choice(position="General statement")
    assert run(h, updated)["status"] == "decided"
    assert not [m for m in updated.frame["memory"] if m["kind"] == "position"]
    with h._open() as db:
        assert fw.history(db, "a", "Legacy personal assessment")
        assert "Legacy personal assessment" not in str(
            fw.history(db, "public", "@positions")
        )
        assert "General statement" in str(fw.history(db, "b", "@positions"))


@pytest.mark.parametrize("scope", ["public", "b"])
def test_shelved_position_is_only_history(site, scope):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    assert run(h, Choice(position="Dormant argument"))["status"] == "decided"
    h.enqueue("public", "shelve", "comment", "Archive", source="test")
    assert decide(h, "archive", "gravity")["status"] == "decided"
    if scope == "public":
        h.enqueue("public", "probe", "comment", "Probe", source="test")
    else:
        ask(h, "probe", scope)
    check = Agent()
    assert h.cycle(NOW, check)["scope"] == scope
    assert "Dormant argument" not in str(check.frames[0]["memory"])
    assert "Dormant argument" not in str(check.frames[0]["sources"])
    with h._open() as db:
        assert "Dormant argument" in fw.lookup(db, scope, "@positions")
    h.enqueue("public", "restore", "comment", "Restore", source="test")
    assert decide(h, "restore", "gravity")["status"] == "decided"
    ask(h, "restored", "b")
    restored = Choice()
    run(h, restored)
    assert "Dormant argument" in str(restored.frame["memory"])


@pytest.mark.parametrize("scope", ["public", "reading", "a"])
def test_hidden_revision_requires_restore(site, scope):
    h, p, g = site
    decide(h, "no_action", "")
    ask(h)
    run(h, Choice(position="Dormant argument"))
    h.enqueue("public", "shelve", "comment", "Archive", source="test")
    with h._open() as db:
        event = h._states(db, "public")[0]["sources"][0]

    class Cite(Agent):
        def complete(self, frame):
            return super().complete(frame) | dict(based_on=[event, frame["trigger_id"]])

    assert h.cycle(NOW, Cite(action="archive", text="gravity"))["status"] == "decided"
    if scope == "a":
        ask(h, "second")
        agent = Choice(position="Updated", base=1)
    else:
        h.enqueue("public", "test", "comment", "Thought", source="test")
        agent = (
            Choice("no_action", "", position="Updated", base=1)
            if scope == "public"
            else Choice("threads_top", "waves", position="Updated", base=1)
        )
    outcome = run(h, agent)
    assert "Dormant argument" not in str(agent.frame["sources"])
    assert outcome["decision"]["memory_status"] == "archived"
    with h._open() as db:
        assert len(fw.history(db, "public", "@positions")) == 1


def test_other_target_rejected(site):
    h, p, g = site
    decide(h, "no_action", "")
    with h._open() as db, db:
        db.executemany("INSERT INTO threads_seen VALUES(?,'test')", [("41",), ("42",)])
    ask(h)
    run(h, Choice("comment_on", "41"))
    assert decide(h, "comment_on", "42 Wrong")["status"] == "failed"
    assert send(site) == "idle" and not g.sent


def test_pending_delivery_eventually_wins(site):
    h, p, g = site

    decide(h, "publish", "Content")
    assert send(site) == "prepared"
    h.enqueue("public", "read", "comment", "Probe", source="test")
    decide(h, "threads_search", "Clouds")
    with h._open() as db, db:
        db.execute(
            "UPDATE operations SET result=json_set(result,'$.observed_at',?) WHERE json_extract(result,'$.effect')='prepared'",
            ((NOW - timedelta(minutes=2)).isoformat(),),
        )
    assert send(site) == "confirmed"
