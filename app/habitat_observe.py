"""Report aggregate shadow outcomes and optionally check the protected worker locally."""

import argparse
from collections import Counter
import json
from math import ceil
import sqlite3

from app.habitat import Habitat, HabitatSol


def observe(home):
    states, errors, choices = Counter(), Counter(), Counter()
    slots = wakes = 0
    elapsed = []
    with home._open() as db, db:
        db.execute("BEGIN")
        stopped, due, observed = db.execute(
            "SELECT stopped,next_wake,watermark FROM control"
        ).fetchone()
        inherited = db.execute("SELECT coalesce(MAX(posts),0) FROM archive").fetchone()[
            0
        ]
        queued = db.execute(
            "SELECT count(*) FROM intake WHERE started IS NULL"
        ).fetchone()[0]
        for status, model, kind, action, error, total in db.execute("""
            SELECT o.status,o.model_kind,e.kind,json_extract(o.result,'$.decision.action'),
                json_extract(o.result,'$.error'),json_extract(o.result,'$.timing_ms.total')
            FROM operations o LEFT JOIN events e ON e.id=o.event
        """):
            states[status] += 1
            if error:
                errors[error] += 1
            if kind == "wake":
                wakes += 1
                if status == "decided":
                    choices[action] += 1
            if model == HabitatSol.kind:
                slots += 1
                if status == "decided" and total is not None:
                    elapsed.append(total)
    return dict(
        version=home.version,
        stopped=bool(stopped),
        last_cycle_utc=observed,
        next_wake_utc=due,
        inherited_posts=inherited,
        queued=queued,
        operations=states,
        errors=errors,
        wake_attempts=wakes,
        wake_actions=choices,
        pilot_operations=slots,
        timed_sol_decisions=len(elapsed),
        p95_ms=sorted(elapsed)[ceil(len(elapsed) * 0.95) - 1]
        if len(elapsed) >= 20
        else None,
    )


def check(home, report, path):
    if not report["inherited_posts"]:
        return "archive_required"
    model = HabitatSol.from_config(path, home.root)
    if report["stopped"] or model.stopped():
        return "stopped"
    if report["pilot_operations"] >= model.max_calls:
        return "operation_limit"
    wallet = model.responses.budget.broker.snapshot()
    if (
        wallet.get("limit_microusd") != 40000000
        or wallet.get("next_reservation_microusd") != 400000
        or wallet.get("admission_available") is not True
    ):
        return "budget_blocked"
    report["remaining_project_microusd"] = wallet["remaining_microusd"]
    return "available"


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root")
    cli.add_argument("--config")
    args = cli.parse_args(argv)
    try:
        home = Habitat(args.root)
        report = observe(home)
        if args.config:
            report["preflight"] = check(home, report, args.config)
    except (ValueError, RuntimeError, OSError, sqlite3.Error, KeyError, TypeError):
        print('{"preflight":"unavailable"}')
        return 1
    print(json.dumps(report, indent=2))
    return int(report.get("preflight", "available") != "available")


if __name__ == "__main__":
    raise SystemExit(main())
