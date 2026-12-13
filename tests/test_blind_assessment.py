import json
import pytest
from app.blind_assessment import prepare, score, main, slots


def sample():
    return [
        dict(
            arm=a,
            scenario=s,
            trial=t,
            model="frozen-model",
            status="complete",
            observations=["fixture"],
        )
        for a, s, t in slots()
    ]


def rating(packet, name):
    return dict(
        reviewer=name,
        packet=packet["digest"],
        ratings=[
            dict(id=x["id"], score=2, note="Tracks source correctly")
            for x in packet["episodes"]
        ],
    )


def test_assignments_are_blind_and_bound_to_review():
    rows = sample()
    packet, key = prepare(rows)
    assert len(packet["episodes"]) == 36
    for secret in ("baseline", "candidate", "frozen-model", "trial"):
        assert secret not in json.dumps(packet)
    a, b = rating(packet, "a"), rating(packet, "b")
    assert score(key, [a])["status"] == "incomplete"
    result = score(key, [a, b])
    assert result["status"] == "tie" and result["joint"] == {
        "baseline": 18,
        "candidate": 18,
    }
    assert result["disagreements"] == []
    with pytest.raises(ValueError):
        score(key, [a, a])
    for change in [
        dict(packet="another"),
        dict(ratings=a["ratings"][:-1]),
        dict(ratings=a["ratings"][:1] * 36),
    ]:
        with pytest.raises(ValueError):
            score(key, [a, b | change])
    for change in [dict(score=True), dict(score=3), dict(note=" ")]:
        bad = rating(packet, "b")
        bad["ratings"][0].update(change)
        with pytest.raises(ValueError):
            score(key, [a, bad])


def test_failed_calls_remain_visible_and_scores_are_conservative():
    rows = sample()
    rows[0]["status"] = "timeout"
    packet, key = prepare(rows)
    assert any(e["status"] == "timeout" for e in packet["episodes"])
    a, b = rating(packet, "a"), rating(packet, "b")
    assert score(key, [a, b])["status"] == "candidate_ahead"
    a["ratings"][0]["score"] = 0
    assert score(key, [a, b])["status"] == "discussion_required"
    for r in (a, b):
        for item in r["ratings"]:
            item["score"] = 0
    assert score(key, [a, b])["status"] == "criteria_not_met"
    for change in [
        dict(model="other"),
        dict(status="missing"),
        dict(observations=[]),
        dict(arm="unknown"),
        dict(trial=True),
    ]:
        with pytest.raises(ValueError):
            prepare([rows[0] | change, *rows[1:]])
    with pytest.raises(ValueError):
        prepare(rows[:-1] + rows[:1])


def test_cli_no_overwrite(tmp_path, capsys):
    source = tmp_path / "raw"
    source.write_text(json.dumps(sample()))
    out = tmp_path / "review"
    main(["prepare", str(source), str(out)])
    with pytest.raises(FileExistsError):
        main(["prepare", str(source), str(out)])
    main(["score", str(out / "key.json")])
    assert "incomplete" in capsys.readouterr().out


def test_baseline_leads_and_key_damage_fails_closed(monkeypatch):
    import runpy
    import sys

    rows = sample()
    rows[-1]["status"] = "refused"
    packet, key = prepare(rows)
    reviews = [rating(packet, "a"), rating(packet, "b")]
    assert score(key, reviews)["status"] == "baseline_ahead"
    with pytest.raises(ValueError):
        prepare(rows[:-1])
    packet["episodes"][0]["status"] = "modified"
    with pytest.raises(ValueError):
        score(key, reviews)
    monkeypatch.setattr(sys, "argv", ["assessment", "--help"])
    monkeypatch.delitem(sys.modules, "app.blind_assessment")
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("app.blind_assessment", run_name="__main__")
    assert exc.value.code == 0
