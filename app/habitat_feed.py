"""One-way Threads reader. No publishing endpoint, OpenAI key or model calls."""

import argparse
from datetime import datetime, timedelta, UTC
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlencode

from app.habitat import Habitat, LabError
from app.continuity_experiment import _identity
from app.habitat_threads import _authorize, accept


def require(condition):
    if not condition:
        raise ValueError("invalid feed")


def fetch(path, token, params):
    headers = {"Accept": "application/json"}
    if path == "refresh_access_token":
        params = dict(grant_type="th_refresh_token", access_token=token)
    else:
        headers["Authorization"] = "Bearer " + token
    client = HTTPSConnection("graph.threads.com", timeout=15)
    try:
        client.request("GET", "/" + path + "?" + urlencode(params), headers=headers)
        response = client.getresponse()
        raw = response.read(2097153)
        require(response.status == 200 and len(raw) <= 2097152)
        result = json.loads(raw)
        require(isinstance(result, dict) and "error" not in result)
        return result
    finally:
        client.close()


def number(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{1,64}", value))
    return value


def replace(path, record):
    # One private file prevents token/expiry drift across restarts.
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        try:
            json.dump(record, out)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def event(row, root, account, since, now):
    stamp = datetime.fromisoformat(row["timestamp"])
    require(stamp <= now)
    if (
        stamp < since
        or not row.get("text")
        or not row.get("username")
        or row["username"] == account
    ):
        return None
    eid = number(row["id"])
    if root:
        require(number(row["root_post"]["id"]) == root)
        require(type(row["is_reply_owned_by_me"]) is bool)
        if row["is_reply_owned_by_me"] or row.get("hide_status") not in (
            "NOT_HUSHED",
            "UNHUSHED",
        ):
            return None
        parent = number(row["replied_to"]["id"])
    else:
        parent = None
    return (
        eid,
        "reply" if root else "mention",
        root or eid,
        parent,
        stamp.astimezone(UTC).isoformat(),
        row["text"],
    )


def credentials(path, now):
    _identity(path)
    require(os.name != "posix" or (path.stat().st_mode & 0o077) == 0)
    config = json.loads(path.read_text())
    account = config["account"]
    uid = number(config["uid"])
    token = config["token"]
    require(
        isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,2048}", token)
    )
    since = datetime.fromisoformat(config["since"])
    expires = datetime.fromisoformat(config["expires"])
    require(since.tzinfo and now < expires)
    return account, uid, token, since, expires, config


def poll(home, path, now, request=fetch):
    account, uid, token, since, expires, config = credentials(path, now)
    counts = dict(accepted=0, seen=0, held=0, renewed=False, partial=0)
    with home._open() as db:
        _authorize(db, account)

        def generation():
            return db.execute(
                "SELECT generation FROM control WHERE stopped=0"
            ).fetchone()

        epoch = generation()

        def active():
            if epoch is None or generation() != epoch:
                raise LabError("stopped")

        def get(route, **params):
            active()
            return request(route, token, params)

        def verify():
            me = get("v1.0/me", fields="id,username")
            require(me["id"] == uid and me["username"] == account)

        verify()
        if expires - now <= timedelta(days=10):
            updated = get("refresh_access_token")
            token = updated["access_token"]
            lifetime = updated["expires_in"]
            require(
                isinstance(token, str)
                and re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,2048}", token)
                and type(lifetime) is int
                and lifetime > 86400
            )
            verify()
            active()
            replace(
                path,
                config
                | dict(
                    token=token, expires=(now + timedelta(seconds=lifetime)).isoformat()
                ),
            )
            counts["renewed"] = True

        roots = [
            number(r[0].split(":")[2])
            for r in db.execute(
                "SELECT source FROM events WHERE scope='public' AND kind='post' AND (source GLOB 'inherited:threads:*' OR source GLOB 'live:threads:*')"
            )
        ]
        require(roots)
        # Replies precede mentions so overlapping entries retain the post link.
        events = {}
        conflicts = set()
        for root in [*roots, None]:
            route = f"v1.0/{root}/conversation" if root else f"v1.0/{uid}/mentions"
            params = dict(fields="id,text,username,timestamp", limit=50)
            if root:
                params["fields"] += (
                    ",root_post,replied_to,is_reply_owned_by_me,hide_status"
                )
                params["reverse"] = "true"
            try:
                for _ in range(10):
                    page = get(route, **params)
                    rows = page["data"]
                    require(type(rows) is list and len(rows) <= 50)
                    for row in rows:
                        try:
                            entry = event(row, root, account, since, now)
                            if entry:
                                previous = events.setdefault(entry[0], entry)
                                if previous[-1] != entry[-1]:
                                    conflicts.add(entry[0])
                        except (TypeError, KeyError, ValueError, AttributeError):
                            counts["held"] += 1
                    paging = page.get("paging", {})
                    after = paging.get("cursors", {}).get("after")
                    if not after and not paging.get("next"):
                        break
                    require(isinstance(after, str) and 0 < len(after) <= 4096)
                    params["after"] = after
                else:
                    counts["partial"] += 1
            except LabError:
                raise
            except Exception:
                counts["partial"] += 1
        for bad in conflicts:
            events.pop(bad)
            counts["held"] += 1
        with db:
            db.execute("BEGIN IMMEDIATE")
            active()
            _authorize(db, account)
            for entry in sorted(events.values(), key=lambda item: item[4]):
                counts[accept(db, account, *entry)] += 1
    return counts


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("journal")
    cli.add_argument("credentials", type=Path)
    cli.add_argument("--watch", action="store_true")
    args = cli.parse_args(argv)
    while True:
        try:
            result = poll(Habitat(args.journal), args.credentials, datetime.now(UTC))
            error = int(bool(result["partial"] or result["held"]))
        except Exception:
            # Provider failures may include secrets, cursors or user text.
            result = dict(status="unavailable_or_stopped")
            error = 1
        print(
            json.dumps(dict(checked_utc=datetime.now(UTC).isoformat(), **result)),
            flush=True,
        )
        if not args.watch:
            return error
        time.sleep(600)


if __name__ == "__main__":
    raise SystemExit(main())
