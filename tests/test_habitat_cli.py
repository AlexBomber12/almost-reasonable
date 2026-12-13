import json
import runpy
import sys
from types import SimpleNamespace
import pytest
from app.habitat import Habitat, HabitatSol
from app.habitat_cli import main, run


def test_commands_are_persistent_and_private(tmp_path, capsys):
    root = str(tmp_path / "h")

    def call(*args, code=0):
        assert main([root, *args]) == code
        return json.loads(capsys.readouterr().out)

    assert not call("create")["stopped"]
    assert (
        call("inherit", str(tmp_path / "absent"), "test", code=1)["error"]
        == "unavailable"
    )
    assert call("stop")["stopped"]
    assert not call("resume")["stopped"]
    assert call("submit", "a", "one", "message", "synthetic")["status"] == "queued"
    assert call("status")["queued"] == 1
    assert call("result", "a", "one")["status"] == "queued"
    choice = tmp_path / "choice.json"
    choice.write_text(
        json.dumps(
            dict(
                action="reply",
                text="private-canary",
                based_on=["TRIGGER"],
                reason="test",
                question_key=None,
                updates=[],
                wake_minutes=None,
            )
        )
    )
    assert call("tick", "--fixture", str(choice))["status"] == "decided"
    assert call("result", "a", "one")["decision"]["text"] == "private-canary"
    assert call("result", "b", "one")["status"] == "absent"
    assert "private-canary" not in json.dumps(call("status"))
    assert (
        call("tick", "--config", "missing", code=1)["error"]
        == "paid_activation_required"
    )
    assert call("tick", "--fixture", "missing", code=1)["error"] == "unavailable"
    assert call("tick", "--fixture", str(choice))["status"] == "decided"
    assert call("tick", "--fixture", str(choice))["status"] == "waiting"
    assert call("submit", "a", "two", "message", "second")["status"] == "queued"
    choice.write_text("{}")
    assert call("tick", "--fixture", str(choice), code=1)["error"] == "invalid_output"


def test_runner_waits_stops_and_returns_failure(tmp_path, monkeypatch, capsys):
    root = tmp_path / "h"
    lab = Habitat.create(root)
    model = HabitatSol(None, stopped=lambda: True, max_calls=1)
    assert main([str(root), "run", "--config", "example", "--allow-paid"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "profile_archive_required"
    with lab._open() as db, db:
        db.execute("INSERT INTO archive VALUES('synthetic',1)")
    monkeypatch.setattr(HabitatSol, "from_config", lambda *a: model)
    assert main([str(root), "run", "--config", "example", "--allow-paid"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "stopped"
    calls = []

    def wait(n):
        calls.append(n)
        lab.stop(True)

    assert run(lab, model, wait=wait)["status"] == "stopped"
    assert calls == [1]
    outcomes = iter([{"status": "decided"}, {"status": "stopped"}])
    assert (
        run(SimpleNamespace(cycle=lambda *a: next(outcomes)), None)["status"]
        == "stopped"
    )
    monkeypatch.setattr(sys, "argv", ["habitat", str(root), "status"])
    monkeypatch.delitem(sys.modules, "app.habitat_cli")
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("app.habitat_cli", run_name="__main__")
    assert exc.value.code == 0
