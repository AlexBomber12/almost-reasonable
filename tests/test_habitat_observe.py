from datetime import timedelta
import json
import runpy
import sys
from types import SimpleNamespace
import pytest

from app.habitat import Habitat, HabitatSol
from app.habitat_observe import main, observe
from tests.test_habitat import Agent, NOW


def test_observation_counts_failed_and_unknown_without_exposing_people(tmp_path):
    home = Habitat.create(tmp_path / "lab")
    home.enqueue("a", "chat", "message", "CANARY")
    home.cycle(NOW, Agent(None, "reply", "SECRET"))
    home.cycle(NOW, Agent())
    home.cycle(NOW + timedelta(days=1), Agent(1))

    class Interrupted(Agent):
        def complete(self, frame):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        home.cycle(NOW + timedelta(days=2), Interrupted())
    image = home.path.read_bytes()
    report = observe(home)
    assert report["operations"] == {"decided": 2, "failed": 1, "running": 1}
    assert home.path.read_bytes() == image
    home.recover()
    report = observe(home)
    assert report["operations"]["unknown"] == 1
    assert report["wake_actions"] == {"no_action": 1}
    assert report["wake_attempts"] == 3
    assert report["errors"] == {"invalid_decision": 1, "interrupted": 1}
    assert report["timed_sol_decisions"] == 0 and report["p95_ms"] is None
    assert not any(token in json.dumps(report) for token in ["CANARY", "SECRET"])


def test_cli_readonly_and_limits(tmp_path, monkeypatch, capsys):
    home = Habitat.create(tmp_path / "lab")
    path = str(home.root)
    assert main([path]) == 0
    assert main([path, "--config", "missing"]) == 1
    assert "archive_required" in capsys.readouterr().out
    with home._open() as db, db:
        db.execute("INSERT INTO archive VALUES('account',3)")
    state = dict(
        limit_microusd=40000000,
        next_reservation_microusd=400000,
        admission_available=True,
        remaining_microusd=400000,
    )
    model = SimpleNamespace(
        stopped=lambda: False,
        max_calls=20,
        responses=SimpleNamespace(
            budget=SimpleNamespace(broker=SimpleNamespace(snapshot=lambda: state))
        ),
    )
    monkeypatch.setattr(HabitatSol, "from_config", lambda *a: model)
    assert main([path, "--config", "dummy"]) == 0
    assert json.loads(capsys.readouterr().out)["preflight"] == "available"
    state["admission_available"] = False
    assert main([path, "--config", "dummy"]) == 1
    home.stop(True)
    assert main([path, "--config", "dummy"]) == 1
    home.stop(False)
    agent = Agent()
    agent.kind = "habitat-sol"
    for i in range(20):
        home.cycle(NOW + timedelta(days=i), agent)
    failed = Agent(1)
    failed.kind = "habitat-sol"
    home.cycle(NOW + timedelta(days=21), failed)
    report = observe(home)
    assert report["pilot_operations"] == 21
    assert report["p95_ms"] >= 0 and report["timed_sol_decisions"] == 20
    assert main([path, "--config", "dummy"]) == 1
    assert "limit" in capsys.readouterr().out
    assert main([path + "-absent"]) == 1
    monkeypatch.setattr(sys, "argv", ["observe", "--help"])
    monkeypatch.delitem(sys.modules, "app.habitat_observe")
    with pytest.raises(SystemExit):
        runpy.run_module("app.habitat_observe", run_name="__main__")
