"""Agent-owned plans, scoped notebook and restartable readings."""

from datetime import timedelta
import json
from hashlib import sha256
from app.continuity_experiment import LabError, _json, _id, _text

PLANNING = ("plan", "cancel_plan", "link")


def clock(db):
    wake = db.execute("SELECT next_wake FROM control").fetchone()[0]
    plan = db.execute("SELECT min(due) FROM plans").fetchone()[0]
    if plan and (wake is None or plan <= wake):
        return "plan"
    if wake is None:
        return "paused"
    return (
        "fallback"
        if db.execute("SELECT 1 FROM reserve_clock WHERE due=?", (wake,)).fetchone()
        else "chosen"
    )


def ensure(db):
    db.execute("CREATE TABLE IF NOT EXISTS reserve_clock(due TEXT)")
    db.execute("""CREATE TABLE IF NOT EXISTS notebook(
        seq INTEGER PRIMARY KEY, scope TEXT NOT NULL, op TEXT NOT NULL, body TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS book_op ON notebook(scope,op)")
    db.execute("""CREATE TABLE IF NOT EXISTS plans(
        name TEXT PRIMARY KEY, scope TEXT NOT NULL, due TEXT NOT NULL, topic TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS threads_seen(
        id TEXT PRIMARY KEY, op TEXT NOT NULL)""")


def plans(db):
    return [
        dict(row)
        for row in db.execute("SELECT name,due,topic FROM plans ORDER BY due,name")
    ]


def schedule(db, name, scope, due, topic):
    if due:
        db.execute(
            "INSERT OR REPLACE INTO plans VALUES(?,?,?,?)", (name, scope, due, topic)
        )
    else:
        db.execute("DELETE FROM plans WHERE name=?", (name,))


def change(db, now, action, text, op=""):
    if action == "link":
        left, right, description = text.split(" ", 2)
        if (
            db.execute(
                "SELECT COUNT(*) FROM notebook WHERE scope='public' AND '#'||seq IN (?,?)",
                (left, right),
            ).fetchone()[0]
            != 2
        ):
            raise LabError("invalid_sources")
        record(
            db,
            "public",
            op,
            dict(
                source="link",
                query=left + " ↔ " + right,
                excerpt=_text(description, 1024),
            ),
        )
        return
    if action == "cancel_plan":
        schedule(db, _id(text), "public", None, "")
        return
    name, delay, topic = text.split(" ", 2)
    if not delay.isdecimal() or not 1 <= int(delay) <= 525600:
        raise LabError("invalid_decision")
    schedule(
        db,
        _id(name),
        "public",
        (now + timedelta(minutes=int(delay))).isoformat(),
        _text(topic, 512),
    )


def offer(db, now):
    for name, due, topic in db.execute(
        "SELECT name,due,topic FROM plans WHERE due<=? ORDER BY due", (now.isoformat(),)
    ).fetchall():
        key = sha256(_json([name, due, topic, now.isoformat()]).encode()).hexdigest()
        body = _json(["wake", topic, "plan " + name, None])
        db.execute("INSERT INTO intake VALUES(?,'public','',?,NULL)", (key, body))
        db.execute("DELETE FROM plans WHERE name=?", (name,))


def record(db, scope, op, item):
    db.execute(
        "INSERT INTO notebook(scope,op,body) VALUES(?,?,?)", (scope, op, _json(item))
    )


def materials(db, scope, op):
    return [
        json.loads(row[0])
        for row in db.execute(
            "SELECT body FROM notebook WHERE scope=? AND op=? ORDER BY seq", (scope, op)
        )
    ]


def library(db, scope):
    return [
        dict(
            ref=str(n),
            visibility="public" if owner == "public" else "private",
            **json.loads(raw),
        )
        for n, owner, raw in db.execute(
            "SELECT seq,scope,body FROM notebook WHERE scope IN ('public',?) ORDER BY seq DESC LIMIT 50",
            (scope,),
        )
    ]


def history(db, scope, query):
    db.create_function("fold", 1, str.casefold)
    rows = db.execute(
        """SELECT ref,body FROM (
        SELECT '#'||seq AS ref,body FROM (SELECT seq,body FROM notebook WHERE scope IN ('public',?) ORDER BY seq DESC)
        UNION ALL SELECT id,text FROM events WHERE scope IN ('public',?) AND kind!='wake'
        UNION ALL SELECT key,json_extract(payload,'$.text') FROM revisions WHERE scope IN ('public',?)
        UNION ALL SELECT id,json_extract(result,'$.decision.text') FROM operations WHERE scope IN ('public',?) AND status='decided'
        ) WHERE instr(fold(coalesce(body,'')),?) OR ref=? ORDER BY ref=? DESC LIMIT 20""",
        (scope, scope, scope, scope, query.casefold(), query, query),
    )
    return [dict(id=key, text=body) for key, body in rows]


def receipt(items):
    return dict(
        queries=[i["query"] for i in items if i.get("query") and not i.get("error")],
        urls=list(dict.fromkeys(url for i in items for url in i.get("urls", []))),
        blocked=sum(i.get("error") == "private" for i in items),
        failures=sum(i.get("error") in ("timeout", "unavailable") for i in items),
    )


def window(items):
    # Keep every entry searchable. Retain the newest whole excerpts in the active window.
    remaining = 24000
    result = []
    for item in reversed(items):
        size = len(_json(item).encode())
        if size > remaining:
            break
        remaining -= size
        result.append(item)
    return result[::-1]


def control(home, scope, data):
    op = data["id"]
    with home._open() as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT status FROM operations WHERE id=? AND scope=?", (op, scope)
        ).fetchone()
        if not row:
            raise LabError("invalid_id")
        if data["action"] == "cancel":
            if row[0] not in ("running", "yielded"):
                raise LabError("invalid_action")
            db.execute(
                "UPDATE operations SET status='cancelled',result=? WHERE id=?",
                (_json(dict(scope=scope, status="cancelled")), op),
            )
            return dict(status="cancelled")
        if row[0] not in ("failed", "cancelled", "unknown"):
            raise LabError("invalid_action")
        # A continuation is a new deliberate request, never replay a write.
        key = sha256(_json([scope, _id(data["request"])]).encode()).hexdigest()
        body = _json(
            ["message", "Продолжить прерванное исследование.", "resume:" + op, None]
        )
        digest = sha256(body.encode()).hexdigest()
        db.execute(
            "INSERT OR IGNORE INTO intake VALUES(?,?,?,?,NULL)",
            (key, scope, digest, body),
        )
        if (
            db.execute("SELECT digest FROM intake WHERE id=?", (key,)).fetchone()[0]
            != digest
        ):
            raise LabError("event_conflict")
        return dict(status="queued")


def entry(source, query, row):
    return dict(
        source=source,
        query=query,
        excerpt=(row.get("text") or row.get("extract") or "")[:4096],
        author=row.get("username"),
        external_id=row.get("id"),
        title=row.get("title"),
        timestamp=row.get("timestamp"),
        urls=[row["permalink"]] if row.get("permalink") else [],
    )
