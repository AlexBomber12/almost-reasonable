"""Local operator interface for the isolated shadow runtime."""

import argparse
from datetime import datetime, UTC
import json
from pathlib import Path
import sqlite3
import time

from app.continuity_sol import decode
from app.habitat_world import follow, Wikipedia
from app.habitat import Habitat, HabitatSol, LabError, ProjectSol, WebProjectSol


class Fixture:
    kind = "synthetic"

    def __init__(self, path):
        self.payload = Path(path).read_text(encoding="utf-8")

    def complete(self, frame):
        value = decode(self.payload, HabitatSol.schema)
        for item, field in [
            (value, "based_on"),
            *((u, "sources") for u in value["updates"]),
        ]:
            item[field] = [
                frame["trigger_id"] if key == "TRIGGER" else key for key in item[field]
            ]
        return value


def run(home, model, *, wait=time.sleep, lookup=None):
    while True:
        if lookup is not None:
            follow(home, lookup, halted=model.stopped)
        result = home.cycle(datetime.now(UTC), model)
        if result["status"] in {"waiting", "paused"}:
            wait(1)
        elif result["status"] not in {"decided", "erased"}:
            return result


def execute(args):
    if args.command == "create":
        return Habitat.create(args.root).status()
    home = Habitat(args.root)
    if args.command in {"stop", "resume", "status"}:
        if args.command != "status":
            home.stop(args.command == "stop")
        return home.status()
    if args.command == "inherit":
        return dict(inherited=home.inherit(args.archive, args.account))
    if args.command == "submit":
        return dict(
            status=home.enqueue(
                args.scope,
                args.id,
                args.kind,
                args.text,
                source=args.source,
                parent=args.parent,
            )
        )
    if args.command == "result":
        return home.result(args.scope, args.id)
    if args.project_budget and not args.config:
        raise LabError("model_required")
    web = getattr(args, "allow_web", False)
    if web and not args.project_budget:
        raise LabError("project_budget_required")
    lookup = None
    if getattr(args, "allow_wikipedia", False):
        if not args.config:
            raise LabError("model_required")
        lookup = Wikipedia()
    if args.config:
        if not args.allow_paid:
            raise LabError("paid_activation_required")
        if not home.status()["inherited_posts"]:
            raise LabError("profile_archive_required")
        factory = ProjectSol if args.project_budget else HabitatSol
        if web:
            factory = WebProjectSol
        model = factory.from_config(args.config, args.root)
        if lookup is not None:
            model.public_lookup = True
            model.instructions = model.reading_instructions
    else:
        model = Fixture(args.fixture)
    result = (
        run(home, model, lookup=lookup)
        if args.command == "run"
        else home.cycle(datetime.now(UTC), model)
    )
    return {
        k: v
        for k, v in result.items()
        if k in {"status", "error", "operation", "timing_ms"}
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("create", "status", "stop", "resume"):
        commands.add_parser(name)
    archive = commands.add_parser("inherit")
    archive.add_argument("archive")
    archive.add_argument("account")
    for name in ("submit", "result"):
        cmd = commands.add_parser(name)
        cmd.add_argument("scope")
        cmd.add_argument("id")
        if name == "submit":
            cmd.add_argument("kind")
            cmd.add_argument("text")
            cmd.add_argument("--source", default="")
            cmd.add_argument("--parent")
    for name in ("tick", "run"):
        cmd = commands.add_parser(name)
        choose = cmd.add_mutually_exclusive_group(required=True)
        choose.add_argument("--fixture")
        choose.add_argument("--config")
        cmd.add_argument("--allow-paid", action="store_true")
        cmd.add_argument("--project-budget", action="store_true")
        reading = cmd.add_mutually_exclusive_group()
        reading.add_argument("--allow-web", action="store_true")
        if name == "run":
            reading.add_argument("--allow-wikipedia", action="store_true")
    try:
        result = execute(parser.parse_args(argv))
    except (ValueError, OSError, sqlite3.Error) as error:
        result = dict(
            status="failed",
            error=str(error) if isinstance(error, LabError) else "unavailable",
        )
    print(json.dumps(result, ensure_ascii=False))
    return int(result.get("status") in {"failed", "unknown"})


if __name__ == "__main__":
    raise SystemExit(main())
