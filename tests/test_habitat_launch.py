"""Exercise the Linux operator wrapper without secret files or remote effects."""

import json
import os
from pathlib import Path
import subprocess
import sys


def test_separate_journal_and_explicit_gates(tmp_path):
    base = tmp_path / "pilot with spaces"
    env = dict(
        PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
        HOME=str(tmp_path),
        TMPDIR=str(tmp_path),
        AR_HOME=str(base),
    )
    shell = "bash"
    if sys.platform == "win32":
        shell = os.path.join(os.environ["ProgramFiles"], "Git", "bin", "bash.exe")
        env["SystemRoot"] = os.environ["SystemRoot"]

    def run(*args, code=0):
        proc = subprocess.run(
            [shell, "scripts/habitat.sh", *args],
            capture_output=True,
            env=env,
            text=True,
            timeout=35,
        )
        assert proc.returncode == code, proc.stderr
        return proc.stdout

    assert "next_wake" in run("demo")
    assert not base.exists()
    assert "inherited_posts" in run("init")
    assert json.loads(run("stop"))["stopped"]
    assert json.loads(run("status"))["stopped"]
    assert not json.loads(run("resume"))["stopped"]
    run("tick", code=2)
    run("run", "--allow-paid", "--publish", code=2)
    run("run", "--allow-paid", code=1)
    run("publish", code=2)
    env.update(AR_CHAT_HOST="one.test", AR_OWNER_HOST="one.test")
    run("owner", code=2)
    env.update(AR_CONFIG="missing")
    run("tick", "--allow-paid", code=1)
    assert json.loads(run("status"))["last_status"] is None

    partial = tmp_path / "incomplete"
    (partial / "app").mkdir(parents=True)
    (partial / "app" / "habitat_cli.py").touch()
    proc = subprocess.run(
        [shell, str(Path("scripts/habitat.sh").resolve()), "verify"],
        cwd=partial,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 3 and "Incomplete pilot checkout" in proc.stderr
