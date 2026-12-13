import json
from datetime import timedelta
from types import SimpleNamespace
import pytest

from app.habitat import Habitat, ProjectSol
from app.habitat_cli import main
from app.habitat_observe import main as report, observe
from tests.test_habitat import Agent, NOW


@pytest.fixture
def home(tmp_path):
    home = Habitat.create(tmp_path / "lab")
    with home._open() as db, db:
        db.execute("INSERT INTO archive VALUES('synthetic',2)")
    return home


def test_project_model_has_no_lifetime_cap(home, monkeypatch, capsys):
    calls = []

    def create(**kw):
        calls.append(kw)
        trigger = json.loads(kw["input"][1]["content"])["trigger_id"]
        return SimpleNamespace(
            status="completed",
            output_text=json.dumps(Agent().fields | dict(based_on=[trigger])),
        )

    model = ProjectSol(SimpleNamespace(create=create), stopped=lambda: False)
    monkeypatch.setattr(ProjectSol, "from_config", lambda *a: model)
    args = [str(home.root), "tick", "--config", "protected", "--project-budget"]
    assert main(args) == 1
    assert not calls
    assert main(args + ["--allow-paid"]) == 0
    assert (
        main([str(home.root), "run", "--fixture", "ignored", "--project-budget"]) == 1
    )
    for i in range(40):
        assert home.cycle(NOW + timedelta(days=2000 + i), model)["status"] == "decided"
    assert len(calls) == 41
    assert observe(home)["project_operations"] == 41
    assert observe(home)["pilot_operations"] == 0
    capsys.readouterr()
    assert report([str(home.root), "--config", "protected", "--project-budget"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["preflight"] == "local_only"
    assert "remaining_project_microusd" not in result


@pytest.mark.parametrize(
    "code",
    [
        "organization_spend_limit_exceeded",
        "project_spend_limit_exceeded",
        "api_key_spend_limit_exceeded",
        "rate_limit_exceeded",
    ],
)
def test_spend_limit_halts_without_blind_replay(home, code):
    calls = []

    def reject(**kwargs):
        calls.append(1)
        error = RuntimeError()
        error.code = code
        raise error

    model = ProjectSol(SimpleNamespace(create=reject), stopped=lambda: False)
    result = home.cycle(NOW, model)
    hard = code != "rate_limit_exceeded"
    assert result["error"] == ("budget_blocked" if hard else "provider_error")
    assert home.status()["stopped"] is hard
    if hard:
        assert (
            Habitat(home.root).cycle(NOW + timedelta(days=1), model)["status"]
            == "stopped"
        )
    assert len(calls) == 1
