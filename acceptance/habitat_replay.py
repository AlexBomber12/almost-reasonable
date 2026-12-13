"""Exercise the existing Threads outbox with an isolated agent. No real transport."""

import argparse
from contextlib import closing
from datetime import datetime, UTC, timedelta
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from app.habitat import Habitat
from app.threads import (
    AccountPolicy,
    Fault,
    OutboxState,
    PublicationType,
    ReconciliationResult,
    SimulationAuthorizationProvider,
    SourceProvenance,
    Stage,
    ThreadsService,
    ThreadsSimulator,
    ThreadsStore,
    issue_approval,
)
from app.threads.simulator import SimulatedCrash

NOW = datetime(2026, 1, 1, tzinfo=UTC)
ACCOUNT = "fixture"
FAULTS = {
    "normal": Fault.NONE,
    "before": Fault.CRASH_BEFORE_TRANSMISSION,
    "after": Fault.CRASH_AFTER_TRANSMISSION,
    "lost": Fault.AFTER_PUBLISH_SUCCESS,
}


class Script:
    kind = "synthetic"

    def __init__(self, action="no_action", text=""):
        self.action, self.text = action, text
        self.frames = []

    def complete(self, frame):
        self.frames.append(frame)
        return dict(
            action=self.action,
            text=self.text,
            reason="Ограниченная выборка",
            updates=[],
            question_key=None,
            wake_minutes=0 if frame["scope"] == "public" else None,
            based_on=[frame["trigger_id"]],
        )


def service(path, sim):
    policy = AccountPolicy(
        account_ref=ACCOUNT,
        stage=Stage.SIMULATION,
        simulation_enabled=True,
        account_authorized=True,
        scopes=frozenset(
            {
                "threads_basic",
                "threads_content_publish",
                "threads_read_replies",
                "threads_manage_mentions",
            }
        ),
        privacy_gate_available=True,
        russian_output_gate_available=True,
        publication_capability_enabled=True,
    )
    return ThreadsService(
        ThreadsStore(path),
        sim,
        policy,
        utc_now=lambda: NOW,
        authorization_provider=SimulationAuthorizationProvider(),
    )


def rehearse(root, stage):
    home = Habitat.create(root / "agent")
    draft = home.cycle(NOW, Script("draft", "Пока не хватает наблюдений."))
    op = draft["operation"]
    sim = ThreadsSimulator(account_ref=ACCOUNT)
    path = root / "outbox.sqlite"
    public = service(path, sim)
    public.propose(
        operation_id=op,
        draft_id="draft-" + op,
        publication_type=PublicationType.POST,
        content=draft["decision"]["text"],
        source_provenance=SourceProvenance.PUBLIC,
        privacy_authorized=True,
        russian_output_authorized=True,
        correlation_id="corr-" + op,
        now=NOW,
    )
    public.submit_for_approval(op, now=NOW)
    approval = issue_approval(
        reference="approval-" + op,
        account_ref=ACCOUNT,
        operation_id=op,
        expires_at=NOW + timedelta(hours=1),
    )
    public.authorization_provider.set_privacy(ACCOUNT, op, True)
    public.authorization_provider.set_approval(approval)
    public.authorize(op, approval, now=NOW)
    sim.set_fault(op, "publish", FAULTS[stage])
    try:
        item = public.dispatch(op, approval, now=NOW)
    except SimulatedCrash:
        public = service(path, sim)
        item = public.recover_sending(op, now=NOW)
    initial = item.state.value
    if item.state == OutboxState.UNKNOWN:
        sim.reconciliation[op] = (
            ReconciliationResult.REJECTED
            if stage == "before"
            else ReconciliationResult.CONFIRMED
        )
        item = service(path, sim).reconcile(
            op, correlation_id="reconcile-" + op, now=NOW
        )
    confirmed = item.state == OutboxState.CONFIRMED
    report = dict(
        stage=stage,
        initial=initial,
        final=item.state.value,
        confirmed=confirmed,
        publish_calls=sum(name == "publish_container" for name, _ in sim.trace),
        network_calls=sim.network_calls,
    )
    if confirmed:
        post = item.provider_publication_id
        for _ in range(2):
            home.enqueue(
                "public",
                post,
                "post",
                item.content,
                source="simulated:threads:" + post,
                parent=op,
            )
        home.enqueue("a", "chat", "message", "Почему? CANARY", parent=post)
        home.enqueue(
            "public", "comment", "comment", "Почему?", source="fixture", parent=post
        )
        home.enqueue("b", "other", "message", "Почему?", parent=post)
        agent = Script("reply", "Из-за размера выборки.")
        for _ in range(3):
            assert Habitat(home.root).cycle(NOW, agent)["status"] == "decided"
        report["same_origin"] = all(
            f["origin"]["operation"] == op for f in agent.frames
        )
        report["isolated"] = all(
            ("CANARY" in json.dumps(f)) == (f["scope"] == "a") for f in agent.frames
        )
    home.enqueue("a", "interrupted", "message", "synthetic")
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os,sys
from datetime import datetime,UTC
from app.habitat import Habitat
class Crash:
    def complete(self,frame):
        os._exit(73)
Habitat(sys.argv[1]).cycle(datetime(2026,1,1,tzinfo=UTC),Crash())
""",
            str(home.root),
        ],
        timeout=30,
    )
    assert child.returncode == 73
    home = Habitat(home.root)
    assert home.recover() == 1 and home.recover() == 0
    report["model_recovered"] = home.result("a", "interrupted")["status"]
    home.stop(True)
    restore = Habitat.create(root / "restore")
    with (
        home._exclusive(),
        home._open() as db,
        closing(sqlite3.connect(restore.path)) as dest,
    ):
        db.backup(dest)
        assert dest.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    restored = Habitat(restore.root)
    report["restored_stopped"] = restored.cycle(NOW, Script())["status"] == "stopped"
    assert restored.inspect("public") == home.inspect("public")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fault", choices=FAULTS, default="lost")
    args = parser.parse_args()
    with TemporaryDirectory() as root:
        print(json.dumps(rehearse(Path(root), args.fault), indent=2))


if __name__ == "__main__":
    main()
