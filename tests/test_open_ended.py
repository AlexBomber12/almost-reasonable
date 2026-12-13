"""Synthetic open-ended experiment. No live model or platform."""

import json
import pytest

from app.continuity_cli import main
from app.continuity_experiment import Lab, LabError, MAX_FRAME_BYTES, _json
from app.open_ended import OpenEnded


class Choice:
    def __init__(self, action="no_action", text="", **options):
        self.action = action
        self.text = text
        self.options = options
        self.frames = []

    def complete(self, frame):
        self.frames.append(frame)
        return (
            dict(
                action=self.action,
                text=self.text,
                reason="recorded then",
                based_on=[frame["trigger_id"]],
                question_key=None,
                updates=[],
            )
            | self.options
        )


def change(key, source, rev=0):
    return dict(
        key=key,
        kind="question",
        text="unsolved",
        reason="initial",
        sources=[source],
        base_revision=rev,
    )


@pytest.fixture
def lab(tmp_path):
    return OpenEnded.create(tmp_path / "new")


def test_choice_to_conversation_and_restart(lab):
    lab.add("wake", "public", "wake", "time")
    ask = Choice(
        "research", "look into it", question_key="q", updates=[change("q", "wake")]
    )
    assert lab.step("ask", "wake", ask)["status"] == "decided"
    for i in range(4):
        lab.step(f"wait{i}", "wake", Choice())
    assert lab.context("wake")["pending"] == [dict(operation="ask", key="q")]
    assert (
        lab.step("repeat", "wake", Choice("research", "again", question_key="q"))[
            "error"
        ]
        == "research_pending"
    )
    lab.add(
        "result",
        "public",
        "research",
        "source material",
        source="fixture",
        parent="ask",
    )
    assert not lab.context("result")["pending"]
    draft = Choice("draft", "my post", updates=[change("q", "result", 1)])
    assert lab.step("draft", "result", draft)["effect"] == "shadow_only"
    lab.add("post", "public", "post", "my post", source="simulator", parent="draft")
    lab.add(
        "objection",
        "public",
        "comment",
        "later objection",
        source="fixture",
        parent="post",
    )
    lab.add("chat", "a", "message", "why?", parent="post")
    lab.add("secret", "b", "message", "unrelated-canary")
    for i in range(100):
        lab.add(f"other{i}", "public", "post", "noise", source="fixture")
    lab = OpenEnded(lab.root)
    answer = Choice("reply", "my earlier reason", based_on=["post", "result"])
    assert lab.step("answer", "chat", answer)["status"] == "decided"
    frame = answer.frames[0]
    assert frame["origin"] == dict(
        operation="draft",
        reason="recorded then",
        based_on=["result"],
        effect="simulated_only",
    )
    assert {"post", "chat", "objection", "result"} <= {
        e["id"] for e in frame["sources"]
    }
    assert "unrelated-canary" not in _json(frame)
    assert frame["memory"][0]["revision"] == 2
    assert frame["omitted_events"] > 0
    assert lab.context("objection")["origin"] == frame["origin"]
    assert lab.context("post")["origin"] == frame["origin"]
    assert lab.step("answer", "chat", answer)["status"] == "decided"
    assert len(answer.frames) == 1
    assert "my earlier reason" not in _json(lab.context("wake"))
    assert lab.inspect("public")["version"] == OpenEnded.version


def test_participant_never_vetoes_public_commit(lab):
    lab.add("a", "a", "message", "canary")
    for i in range(6):
        assert (
            lab.step(
                f"m{i}",
                "a",
                Choice(updates=[change(f"k{i}_{n}", "a") for n in range(4)]),
            )["status"]
            == "decided"
        )
    lab.add("w", "public", "wake", "time")
    assert (
        lab.step("first", "w", Choice(updates=[change("common", "w")]))["status"]
        == "decided"
    )
    assert "canary" not in _json(lab.context("w"))
    assert lab.step("next", "a", Choice())["status"] == "decided"
    assert (
        lab.step("extra", "a", Choice(updates=[change("overflow", "a")]))["status"]
        == "decided"
    )


def test_dense_history_and_priority(lab):
    for i in range(4):
        lab.add(
            f"p{i}",
            "public",
            "post" if i < 2 else "comment",
            "я" * 1024,
            source="s" * 160,
        )
    for i in range(20):
        lab.add(f"m{i}", "a", "message", "я" * 1024)
    lab.add("w", "public", "wake", "time")
    for trigger in ("m19", "w"):
        assert lab.step("op" + trigger, trigger, Choice())["status"] == "decided"
        frame = lab.context(trigger)
        assert len(_json(frame).encode()) <= MAX_FRAME_BYTES
        ids = [e["id"] for e in frame["sources"]]
        assert len(ids) == len(set(ids)) and trigger in ids


def test_links_and_scopes(lab):
    lab.add("w", "public", "wake", "time")
    lab.add("p", "public", "post", "import", source="fixture")
    assert lab.context("p")["origin"] is None
    lab.add("b", "b", "message", "private")
    assert (
        lab.step("private", "b", Choice("draft", "private"))["error"]
        == "invalid_action"
    )
    lab.step("wrong", "w", Choice())
    lab.step("d", "w", Choice("draft", "exact"))
    for kind, parent in (
        ("post", "wrong"),
        ("post", "absent"),
        ("post", "d"),
        ("message", "b"),
        ("wake", "p"),
    ):
        with pytest.raises(LabError):
            lab.add("bad", "public", kind, "different", source="test", parent=parent)
    with pytest.raises(LabError):
        lab.context("absent")
    with pytest.raises(LabError):
        Lab(lab.root)
    with pytest.raises(LabError):
        OpenEnded(Lab.create(lab.root.parent / "legacy").root)


def test_cli_is_offline(tmp_path, capsys):
    root = str(tmp_path / "v2")
    assert main(["--open-ended", "create", root]) == 0
    assert OpenEnded.version in capsys.readouterr().out
    assert main(["--open-ended", "event", root, "wake", "public", "wake", "time"]) == 0
    assert (
        main(
            [
                "--open-ended",
                "step",
                root,
                "op",
                "wake",
                "--live-config",
                "unused",
                "--allow-paid",
            ]
        )
        == 1
    )
    assert "offline_only" in capsys.readouterr().out
    assert main(["--open-ended", "context", root, "wake"]) == 0
    assert json.loads(capsys.readouterr().out)["trigger_id"] == "wake"


def test_archive_relevance_and_bounds(lab, monkeypatch):
    lab.add("old", "public", "post", "Пульсары в архиве", source="archive")
    for n in range(100):
        lab.add(f"noise{n}", "public", "post", "шум", source="fixture")
    lab.add("why", "a", "message", "Пульсары?")
    assert "old" in {e["id"] for e in lab.context("why")["sources"]}
    lab.add("w", "public", "wake", "time")
    assert lab.step("note", "w", Choice("draft", "x" * 1700))["status"] == "decided"
    monkeypatch.setattr("app.open_ended.MAX_FRAME_BYTES", 900)
    assert lab.context("w")["decisions"] == []
    lab.add("huge", "a", "message", "x" * 1500)
    model = Choice()
    assert lab.step("over", "huge", model)["error"] == "context_full"
    assert not model.frames


def test_replayed_simulated_post_is_unique(lab):
    lab.add("w", "public", "wake", "time")
    lab.step("draft", "w", Choice("draft", "same"))
    for _ in range(2):
        lab.add("p", "public", "post", "same", source="fixture", parent="draft")
    with pytest.raises(LabError, match="already_linked"):
        lab.add("duplicate", "public", "post", "same", source="fixture", parent="draft")


def test_no_action_cannot_smuggle_a_draft(lab):
    lab.add("wake", "public", "wake", "time")
    assert (
        lab.step("fake", "wake", Choice("no_action", "post anyway"))["error"]
        == "invalid_action"
    )


def test_same_synthetic_episode_both_journals(tmp_path):
    from acceptance.open_ended import compare

    result = compare(tmp_path)
    assert result["v1"]["post_visible"] is False
    assert result["v2"]["post_visible"] is True
    assert result["v2"]["reason_visible"] is True
    assert result["v2"]["pending_visible"] is True
    assert result["v2"]["comment_visible"] is True
    assert result["v2"]["private_leak"] is False
    assert result["v2"]["model_calls"] == 0
    assert result["v2"]["answer"] == "decided"
    assert result["v1"]["answer"] == "invalid_sources"


def test_year_later_changed_model_keeps_journal_and_no_observer_schedule(
    lab, monkeypatch
):
    from datetime import UTC, datetime
    import app.continuity_experiment as experiment

    class Clock:
        year = 2026

        @classmethod
        def now(cls, tz):
            assert tz == UTC
            return datetime(cls.year, 1, 1, tzinfo=tz)

    monkeypatch.setattr(experiment, "datetime", Clock)
    lab.add("w", "public", "wake", "time")
    before = Choice("draft", "original")
    before.kind = "model_before"
    lab.step("original", "w", before)
    lab.add("p", "public", "post", "original", source="fixture", parent="original")
    Clock.year = 2028
    reopened = OpenEnded(lab.root)
    reopened.add("a", "a", "message", "why?", parent="p")
    after = Choice("reply", "because", based_on=["p"])
    after.kind = "model_after"
    assert reopened.step("response", "a", after)["status"] == "decided"
    assert after.frames[0]["origin"]["reason"] == "recorded then"
    assert "checkpoint" not in _json(after.frames[0])
    records = reopened.inspect("a")["operations"]
    assert [r["model_kind"] for r in records] == ["model_before", "model_after"]
    assert [r["observed_at"][:4] for r in records] == ["2026", "2028"]


def test_recent_decision_and_changed_state_survive_a_full_archive(lab):
    lab.add("wake", "public", "wake", "time")
    for n in range(24):
        updates = [
            change(f"q{4 * n + i:03}", "wake") | dict(text="q" * 180, reason="r" * 180)
            for i in range(4)
        ]
        assert (
            lab.step(f"batch{n}", "wake", Choice(updates=updates))["status"]
            == "decided"
        )
    lab.add("new", "public", "wake", "time")
    draft = Choice("draft", "important text" * 80, updates=[change("q081", "new", 1)])
    assert lab.step("last", "new", draft)["status"] == "decided"
    frame = OpenEnded(lab.root).context("new")
    assert frame["decisions"][0]["operation"] == "last"
    assert frame["memory"][0]["key"] == "q081"
    assert frame["omitted_states"] > 0
    assert len(frame["memory"]) + frame["omitted_states"] == 96
    assert len(_json(frame).encode()) <= MAX_FRAME_BYTES
