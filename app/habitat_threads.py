"""Ingest verified public replies and mentions from a trusted Threads snapshot."""

import argparse
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from app.habitat import Habitat, LabError, _json, _key, _text


def _authorize(db, account):
    if db.execute("SELECT stopped FROM control").fetchone()[0]:
        raise LabError("stopped")
    if not db.execute(
        "SELECT 1 FROM archive WHERE account=? AND posts>0", (account,)
    ).fetchone():
        raise LabError("archive_required")


def receive(home, path, account, since):
    """No cursor writes or access to the publication transport."""
    if since.tzinfo is None:
        raise LabError("naive_clock")
    accepted = held = seen = 0
    uri = Path(path).absolute().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as src, home._open() as db:
        _authorize(db, account)
        events = src.execute(
            """
            SELECT event_id,kind,conversation_id,parent_message_id,occurred_at,content
            FROM threads_inbound_events
            WHERE account_ref=? AND source_ref='meta-threads-v1' AND kind IN ('reply','mention')
            ORDER BY julianday(received_at),event_id,kind DESC
        """,
            (account,),
        )
        for event, kind, root, parent, stamp, text in events:
            if datetime.fromisoformat(stamp) < since:
                continue
            with db:
                db.execute("BEGIN IMMEDIATE")
                _authorize(db, account)
                try:
                    _text(text)
                    identity = sha256(
                        _json(["threads", account, event]).encode()
                    ).hexdigest()
                    key = _key("public", identity)
                    post = db.execute(
                        "SELECT id FROM events WHERE id=? AND kind='post' AND source GLOB 'inherited:threads:*'",
                        (_key("public", root),),
                    ).fetchone()
                    if not post and kind == "reply":
                        raise LabError("post_missing")
                    source = _text(
                        _json(dict(threads=event, root=root, parent=parent, at=stamp)),
                        512,
                    )
                    data = _json(["comment", text, source, post[0] if post else None])
                except LabError:
                    held += 1
                    continue
                digest = sha256(data.encode()).hexdigest()
                previous = db.execute(
                    "SELECT digest FROM intake WHERE id=?", (key,)
                ).fetchone()
                if previous:
                    if previous[0] == digest:
                        seen += 1
                    else:
                        held += 1
                    continue
                db.execute(
                    "INSERT INTO intake VALUES(?,'public',?,?,NULL)",
                    (key, digest, data),
                )
                accepted += 1
    return dict(accepted=accepted, held=held, seen=seen)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "snapshot", "account", "since"):
        cli.add_argument(name)
    args = cli.parse_args(argv)
    try:
        result = receive(
            Habitat(args.root),
            args.snapshot,
            args.account,
            datetime.fromisoformat(args.since),
        )
    except (ValueError, TypeError, sqlite3.Error, OSError):
        print('{"status":"unavailable"}')
        return 1
    print(json.dumps(result))
    return int(bool(result["held"]))


if __name__ == "__main__":
    raise SystemExit(main())
