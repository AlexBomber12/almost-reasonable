from datetime import timedelta
import sqlite3
import pytest
from app.habitat import Habitat, LabError
from app.habitat_threads import receive, main
from tests.test_habitat import Agent, NOW
import sys
import runpy


def test_read_checkpoint_does_not_consume_real_cursor(tmp_path, capsys, monkeypatch):
    home = Habitat.create(tmp_path / "lab")
    source = tmp_path / "snapshot"
    with sqlite3.connect(source) as db:
        db.execute("""CREATE TABLE threads_inbound_events(account_ref, source_ref, kind, event_id,
                occurred_at,received_at,conversation_id,parent_message_id,content)""")

        def add(kind, event, root, content="why", account="owner", moment=NOW):
            db.execute(
                "INSERT INTO threads_inbound_events VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    account,
                    "meta-threads-v1",
                    kind,
                    event,
                    moment.isoformat(),
                    moment.isoformat(),
                    root,
                    root,
                    content,
                ),
            )

        add("mention", "1", "outside")
        add("reply", "2", "p")
        add("mention", "2", "p")
        add("reply", "3", "missing")
        add("reply", "4", "p", "x" * 2050)
        add("reply", "5", "p", account="other")
        add("reply", "6", "p", moment=NOW - timedelta(days=1))
    with pytest.raises(LabError, match="archive"):
        receive(home, source, "owner", NOW)
    with home._open() as db, db:
        db.execute("INSERT INTO archive VALUES('owner',1)")
    home.enqueue("public", "p", "post", "old", source="inherited:threads:p:stamp")
    with pytest.raises(LabError):
        receive(home, source, "owner", NOW.replace(tzinfo=None))
    with pytest.raises(LabError, match="archive"):
        receive(home, source, "absent", NOW)
    home.stop(True)
    with pytest.raises(LabError, match="stopped"):
        receive(home, source, "owner", NOW)
    home.stop(False)
    before = source.read_bytes()
    assert receive(home, source, "owner", NOW) == dict(accepted=2, held=2, seen=1)
    assert receive(home, source, "owner", NOW) == dict(accepted=0, held=2, seen=3)
    assert source.read_bytes() == before
    with sqlite3.connect(source) as db:
        db.execute(
            "UPDATE threads_inbound_events SET content='edited' WHERE event_id='1'"
        )
    assert receive(home, source, "owner", NOW)["held"] == 3
    assert home.status()["queued"] == 2
    agent = Agent()
    home.cycle(NOW, agent)
    home.cycle(NOW, agent)
    assert any(e["text"] == "old" for e in agent.frames[1]["sources"])
    args = [str(home.root), str(source), "owner", NOW.isoformat()]
    assert main(args) == 1
    assert "held" in capsys.readouterr().out
    assert main(args[:-1] + ["bad"]) == 1
    monkeypatch.setattr(sys, "argv", ["receive", "--help"])
    monkeypatch.delitem(sys.modules, "app.habitat_threads")
    with pytest.raises(SystemExit):
        runpy.run_module("app.habitat_threads", run_name="__main__")
