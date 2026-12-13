"""Two independent chat principals and a separate control view."""

import json
from datetime import timedelta

import pytest

from app.habitat import Habitat, LabError
from app.habitat_views import Portal
from tests.test_habitat import Agent, NOW


@pytest.fixture
def portal(tmp_path):
    return Portal(Habitat.create(tmp_path / "instance"))


def send(text="test", **opts):
    return dict(action="send", id="one", text=text, post=None, confirmed=True) | opts


def test_independent_inputs_pending_history_and_no_admin(portal):
    home = portal.home
    assert portal.view("a") == dict(turns=[], posts=[], memory=[])
    assert portal.act("a", send("distinct-a")) == {"status": "queued"}
    assert portal.view("a")["turns"][0]["status"] == "queued"
    assert portal.view("b")["turns"] == []
    assert portal.act("b", send("distinct-b")) == {"status": "queued"}
    home.cycle(NOW, Agent(None, "reply", "A answer"))
    assert portal.act("a", send("distinct-a")) == {"status": "decided"}
    assert portal.view("a")["turns"][0]["answer"] == "A answer"
    assert "distinct-b" not in json.dumps(portal.view("a"))
    assert "A answer" not in json.dumps(portal.view("b"))
    for data in [
        dict(action="stop"),
        send(confirmed=False),
        send(id=""),
        send(extra=True),
        None,
    ]:
        with pytest.raises(LabError):
            portal.act("a", data)
    for name in ("public", "owner", "other"):
        with pytest.raises(LabError):
            portal.view(name)
    assert not home.status()["stopped"]


def test_erasure_removes_sources_and_revisions_without_clearing_call_counts(portal):
    home = portal.home
    portal.act("a", send("private-a"))

    class Remember(Agent):
        def complete(self, frame):
            return super().complete(frame) | dict(
                updates=[
                    dict(
                        key="secret",
                        kind="position",
                        text="private-a",
                        reason="test",
                        sources=[frame["trigger_id"]],
                        base_revision=0,
                    )
                ]
            )

    home.cycle(NOW, Remember(None, "reply", "private-reply"))
    assert portal.view("a")["memory"][0]["text"] == "private-a"
    assert portal.view("b")["memory"] == []
    portal.act("b", send("untouched"))
    portal.act("a", send("pending", id="queued"))
    assert portal.act("a", dict(action="erase", confirmed=True))["status"] == "erased"
    assert portal.view("a")["turns"] == []
    assert portal.view("b")["turns"][0]["text"] == "untouched"
    assert home.inspect("a")["memory"] == []
    with home._open() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM operations WHERE model_kind='recorded'"
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM operations WHERE model_kind='erased' AND frame IS NULL"
            ).fetchone()[0]
            == 1
        )
        dump = " ".join(db.iterdump())
    for text in ("private-a", "private-reply", "pending"):
        assert text not in dump
    with pytest.raises(LabError):
        portal.act("a", send("private-a"))
    assert home.cycle(NOW, Agent())["scope"] == "public"
    assert portal.act("a", send(id="new"))["status"] == "queued"
    assert home.cycle(NOW, Agent())["scope"] == "b"
    assert home.cycle(NOW, Agent())["scope"] == "a"


def test_public_records_and_owner_controls_are_separate(portal):
    home = portal.home
    home.enqueue("public", "p", "post", "old", source="fixture")
    home.enqueue("a", "chat", "message", "canary")
    home.cycle(NOW, Agent())
    home.cycle(NOW, Agent(30, "draft", "proposal"))
    assert portal.view("b")["posts"] == []
    owner = Portal(home, owner=True)
    view = owner.view("operator")
    assert view["decisions"][0]["action"] == "draft"
    assert "canary" not in json.dumps(view)
    assert owner.act("operator", {"action": "stop"})["stopped"]
    assert not owner.act("operator", {"action": "resume"})["stopped"]
    with pytest.raises(LabError):
        owner.view("a")
    with pytest.raises(LabError):
        owner.act("operator", send())
    with pytest.raises(LabError):
        portal.act("a", send(post="unknown"))
    with home._open() as db, db:
        db.execute(
            "UPDATE events SET source=? WHERE kind='post'",
            ("inherited:threads:p:" + NOW.isoformat(),),
        )
    assert portal.view("a")["posts"][0]["id"] == "p"
    portal.act("a", send(post="p"))
    home.cycle(NOW + timedelta(seconds=1), Agent())
    assert portal.view("a")["turns"][-1]["status"] == "no_action"


def test_erase_mid_call_and_before_dispatch(portal, monkeypatch):
    home = portal.home

    def erase():
        portal.act("a", dict(action="erase", confirmed=True))

    class Late(Agent):
        def complete(self, frame):
            erase()
            return super().complete(frame)

    portal.act("a", send("forget-me"))
    assert home.cycle(NOW, Late(None, "reply", "late-canary"))["status"] == "erased"
    assert home.result("a", "one")["status"] == "erased"
    assert home.cycle(NOW, Agent())["scope"] == "public"
    original = home._complete

    def before(model, frame):
        erase()
        return original(model, frame)

    monkeypatch.setattr(home, "_complete", before)
    portal.act("a", send("forget-me", id="new"))
    model = Agent()
    assert home.cycle(NOW, model)["status"] == "erased"
    assert not model.frames
    with home._open() as db:
        dump = " ".join(db.iterdump())
    assert "late-canary" not in dump and "forget-me" not in dump


def test_simulated_receipt_is_labeled_and_links_to_original_motive(portal):
    home = portal.home
    result = home.cycle(NOW, Agent(0, "draft", "proposal"))
    home.enqueue(
        "public",
        "p",
        "post",
        "proposal",
        source="simulated:threads:p",
        parent=result["operation"],
    )
    assert portal.view("a")["posts"] == [dict(id="p", text="proposal", simulated=True)]
    portal.act("a", send("Why?", post="p"))
    model = Agent()
    home.cycle(NOW, model)
    assert model.frames[0]["origin"]["reason"] == "recorded"
    assert portal.view("a")["turns"][0]["post"] == "proposal"
    owner = Portal(home, owner=True).view("operator")
    assert owner["control"]["pilot_slots"] == 0 and owner["control"]["unknown"] == 0
    assert owner["decisions"][0]["sources"][0]["kind"] == "wake"
    assert owner["decisions"][0]["receipt"] == "simulated:threads:p"
