import pytest
from acceptance.habitat_replay import rehearse


@pytest.mark.parametrize("stage", ["normal", "before", "after", "lost"])
def test_crash_reconcile_discuss_and_restore(tmp_path, stage):
    report = rehearse(tmp_path, stage)
    assert report["confirmed"] == (stage != "before")
    assert report["publish_calls"] == int(stage != "before")
    assert report["network_calls"] == 0
    assert report["restored_stopped"]
    assert report["model_recovered"] == "unknown"
    if stage != "before":
        assert report["same_origin"] and report["isolated"]


def test_replay_cli(monkeypatch, capsys):
    import runpy
    import sys
    import json

    monkeypatch.setattr(sys, "argv", ["replay", "--fault", "lost"])
    monkeypatch.delitem(sys.modules, "acceptance.habitat_replay")
    runpy.run_module("acceptance.habitat_replay", run_name="__main__")
    assert json.loads(capsys.readouterr().out)["initial"] == "unknown"
