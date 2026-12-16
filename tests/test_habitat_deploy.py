import json
import tempfile
import subprocess
import sys
import sqlite3
from pathlib import Path
from unittest.mock import patch


def test_deploy():
    src = (
        Path("scripts/habitat-live.sh")
        .read_text(encoding="utf-8")
        .split("<<'PY'")[1]
        .split("\nPY\n")[0]
    )
    with tempfile.TemporaryDirectory() as d:
        home = Path(d)
        base = home / ".local/state/almost-reasonable-pilot"
        (base / "journal").mkdir(parents=True)
        sqlite3.connect(base / "journal/mutex.sqlite").close()
        (base / "threads").mkdir()
        (base / "threads/credentials.json").write_text('{"account":"fixture"}')
        for fail in [False, True]:
            calls = []

            def docker(args, **kw):
                calls.append(args)
                if args[0] == "git":
                    return b""
                op = args[1]
                if "--volumes-from" in args:
                    assert (
                        args[args.index("--volumes-from") + 1]
                        == "original-volume-owner"
                    )
                if op == "inspect":
                    field = args[3]
                    return {
                        "{{.Id}}": "original-volume-owner",
                        "{{.State.Running}}": "true",
                        "{{json .Config.Cmd}}": json.dumps(
                            [
                                *(
                                    ["from app.habitat_live import run"]
                                    if args[-1].endswith("-project")
                                    else []
                                ),
                                "python",
                                "-B",
                                "-m",
                                "app.private_web.habitat",
                                "--host",
                                "fixture",
                            ]
                        ),
                        "{{.Config.Image}}": "previous-version",
                        "{{.Config.User}}": "11021:11021",
                    }[field]
                if op == "run" and "app.habitat_observe" in args:
                    return '{"preflight":"local_only","next_wake_utc":null}'
                if fail and op == "run" and args[-1] == "fixture":
                    raise RuntimeError("probe")
                return "test"

            with (
                patch("os.getuid", create=True, return_value=1000),
                patch("os.getgid", create=True, return_value=1000),
                patch.object(Path, "home", return_value=home),
                patch.object(subprocess, "check_output", docker),
                patch.object(subprocess, "run"),
                patch("time.sleep"),
                patch.object(
                    sys, "argv", ["-", "abcdef", "fixture", "--publish-and-reply", ""]
                ),
            ):
                try:
                    exec(src, {})
                except RuntimeError:
                    assert fail
                else:
                    assert not fail
            assert sum(1 for c in calls if c[1] == "rename") == (4 if fail else 3)
            print("rollback" if fail else "success", "OK")


def test_interrupted_install(tmp_path):
    src = (
        Path("scripts/habitat-live.sh")
        .read_text(encoding="utf-8")
        .split("<<'PY'")[1]
        .split("\nPY\n")[0]
    )
    base = tmp_path / ".local/state/almost-reasonable-pilot"
    (base / "threads").mkdir(parents=True)
    (base / "threads/credentials.json").write_text('{"account":"fixture"}')
    journal = base / "install.json"
    name = "almost-reasonable-habitat-chat"
    calls = []

    def docker(args, **kw):
        calls.append(args)
        if args[1] == "ps":
            return name + "\n" + name + "-previous"
        if args[1] == "inspect":
            if args[3] == "{{.Id}}":
                return "old" if args[-1].endswith("-previous") else "new"
            if ".Config.Labels" in args[3]:
                return "transaction"
        return ""

    import pytest

    with (
        patch.object(Path, "home", return_value=tmp_path),
        patch.object(subprocess, "check_output", docker),
        patch.object(
            sys, "argv", ["-", "abcdef", "fixture", "--publish-and-reply", ""]
        ),
    ):
        for committed in (False, True):
            calls.clear()
            journal.write_text(
                json.dumps(
                    dict(
                        old={name: "old"},
                        transaction="transaction",
                        committed=committed,
                    )
                )
            )
            with pytest.raises(SystemExit, match="Check container"):
                exec(src, {})
            assert not journal.exists()
            assert (["docker", "rename", name + "-previous", name] in calls) is (
                not committed
            )
            assert (["docker", "rm", "-f", name] in calls) is (not committed)
