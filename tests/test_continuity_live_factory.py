"""Real local broker + fake SDK: no paid provider calls or production files."""

import json
import os
import threading
from types import SimpleNamespace

import pytest

from app.continuity_experiment import Lab, VERSION
from app.continuity_sol import Sol
from app.trusted import openai_credential_files as credentials
from app.trusted.private_pilot_worker import STOP_VERSION
from app.trusted.shared_budget_service import BudgetServer
from tests.test_continuity_experiment import post
from tests.test_continuity_sol import Responses
from tests.test_shared_budget_service import config as route_config
from tests.test_shared_monthly_budget import PROJECT, wallet


@pytest.fixture
def setup(tmp_path, monkeypatch):
    read = credentials.read_protected_worker_file
    from acceptance.guards import install

    install(monkeypatch, local_ipc=True)
    budget = wallet(tmp_path)
    ipc = tmp_path / "ipc"
    ipc.mkdir(mode=0o700)
    server = BudgetServer(ipc / "budget.sock", budget, {os.geteuid(): "private_sol"})
    server.start()
    stopped = threading.Event()
    thread = threading.Thread(
        target=server.serve, kwargs={"should_stop": stopped.is_set}
    )
    thread.start()
    route = route_config(tmp_path, server.socket.socket_path, lane="private_sol")
    lab = Lab.create(tmp_path / "lab")
    post(lab)
    stop = tmp_path / "stop.json"
    stop.write_text(json.dumps(dict(version=STOP_VERSION, stop=False)))
    stop.chmod(0o400)
    activation = tmp_path / "activation.json"
    settings = dict(
        version=VERSION,
        experiment_root=str(lab.root),
        project_id=PROJECT,
        organization_id="org-synthetic",
        budget_route=str(route),
        stop_path=str(stop),
        max_calls=2,
    )
    activation.write_text(json.dumps(settings))
    activation.chmod(0o400)
    # Only experiment configuration, routes and stop files may cross this read.
    allowed = {activation, route, stop}

    def protected(path, **kwargs):
        assert path in allowed
        return read(path, **kwargs)

    monkeypatch.setattr(credentials, "read_protected_worker_file", protected)
    # shared_budget_service imports the reader by value; explicitly scope it too.
    monkeypatch.setattr(
        "app.trusted.shared_budget_service.read_protected_worker_file", protected
    )
    monkeypatch.setattr(
        "app.trusted.private_pilot.read_protected_worker_file", protected
    )
    responses = Responses()
    responses.response.usage = SimpleNamespace(
        input_tokens=1000, output_tokens=100, total_tokens=1100
    )
    calls = []

    def factory(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(_client=SimpleNamespace(responses=responses))

    monkeypatch.setattr(credentials, "build_worker_openai_transport", factory)
    try:
        yield lab, budget, activation, settings, responses, calls
    finally:
        stopped.set()
        thread.join(timeout=3)
        server.close()


def test_factory_uses_same_shared_wallet_and_never_resets_it(setup):
    lab, budget, activation, settings, responses, calls = setup
    assert budget.reserve("research", "existing-unknown")
    before = budget.snapshot("private_sol")
    model = Sol.from_config(activation, lab.root)
    assert budget.snapshot("private_sol") == before
    assert calls == [dict(project_id=PROJECT, organization_id="org-synthetic")]
    assert lab.step("live-fake", "post", model)["status"] == "decided"
    after = budget.snapshot("private_sol")
    assert after["limit_microusd"] == 40_000_000
    assert after["charged_microusd"] > before["charged_microusd"]
    assert after["unresolved_attempts"] == before["unresolved_attempts"]
    assert len(responses.requests) == 1
    assert budget.snapshot("research")["charged_microusd"] == after["charged_microusd"]


@pytest.mark.parametrize(
    "changes",
    [
        {"version": "wrong"},
        {"experiment_root": "/other"},
        {"unexpected": True},
        {"max_calls": 0},
    ],
)
def test_bad_activation_cannot_build_sdk_or_spend(setup, changes):
    lab, budget, activation, settings, responses, calls = setup
    before = budget.snapshot("private_sol")
    activation.chmod(0o600)
    activation.write_text(json.dumps(settings | changes))
    activation.chmod(0o400)
    with pytest.raises(ValueError):
        Sol.from_config(activation, lab.root)
    assert budget.snapshot("private_sol") == before
    assert calls == []


def test_missing_broker_and_stop_prevent_sdk_requests(setup):
    lab, budget, activation, settings, responses, calls = setup
    stop = activation.parent / "stop.json"
    stop.chmod(0o600)
    stop.write_text(json.dumps(dict(version=STOP_VERSION, stop=True)))
    stop.chmod(0o400)
    model = Sol.from_config(activation, lab.root)
    before = budget.snapshot("private_sol")
    assert lab.step("stopped", "post", model)["error"] == "stopped"
    assert budget.snapshot("private_sol") == before
    assert responses.requests == []


def test_habitat_bound_broker_and_restart(setup):
    from app.habitat import Habitat, HabitatSol
    from datetime import UTC, datetime

    lab, budget, activation, settings, responses, calls = setup
    home = Habitat.create(lab.root.parent / "habitat")
    activation.chmod(0o600)
    activation.write_text(
        json.dumps(
            settings | dict(version=home.version, experiment_root=str(home.root))
        )
    )
    activation.chmod(0o400)
    model = HabitatSol.from_config(activation, home.root)
    result = home.cycle(datetime.now(UTC), model)
    assert result["error"] == "invalid_output"
    assert len(responses.requests) == 1
    assert budget.snapshot("private_sol")["attempts"] == 1
    assert not budget.reserve("private_sol", "habitat-pilot-v1-1")


def test_project_control_requires_distinct_activation_no_broker(setup):
    from app.habitat import Habitat, HabitatSol, ProjectSol
    from datetime import UTC, datetime

    lab, budget, activation, settings, responses, calls = setup
    home = Habitat.create(lab.root.parent / "habitat")
    with pytest.raises(ValueError):
        ProjectSol.from_config(activation, home.root)
    settings.pop("max_calls")
    settings.pop("budget_route")
    settings.update(
        version=home.version,
        experiment_root=str(home.root),
        spend_control="openai_project",
    )

    def write(data):
        activation.chmod(0o600)
        activation.write_text(json.dumps(data))
        activation.chmod(0o400)

    for change in [
        dict(spend_control="disabled"),
        dict(version="other"),
        dict(experiment_root="/other"),
        dict(max_calls=1),
    ]:
        write(settings | change)
        with pytest.raises(ValueError):
            ProjectSol.from_config(activation, home.root)
    assert not calls
    write(settings)
    with pytest.raises(ValueError):
        HabitatSol.from_config(activation, home.root)
    model = ProjectSol.from_config(activation, home.root)
    assert not responses.requests
    home.cycle(datetime.now(UTC), model)
    assert len(responses.requests) == 1
    assert budget.snapshot("private_sol")["attempts"] == 0
