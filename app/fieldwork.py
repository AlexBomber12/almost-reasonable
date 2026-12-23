"""Agent-owned plans, scoped notebook and restartable readings."""

from datetime import timedelta
import json
import re
from hashlib import sha256
from app.continuity_experiment import LabError, _json, _id, _text

PLANNING = ("plan", "cancel_plan", "link")


def reading_key(op):
    from app.habitat import _key

    return _key("public", "lookup-" + sha256(op.encode()).hexdigest()[:48])


def followup(db, key):
    # Follow the same public research chain even before the next turn starts.
    while True:
        row = db.execute(
            """SELECT status,json_extract(result,'$.decision.action'),json_extract(result,'$.effect')
            FROM operations WHERE scope='public' AND id=?""",
            (key,),
        ).fetchone()
        status, action, effect = row or ("queued", None, None)
        child = reading_key(key)
        if (
            effect not in ("read", "unavailable")
            or not db.execute(
                "SELECT 1 FROM intake WHERE id=? AND scope='public' AND coalesce(json_extract(body,'$[3]'),(SELECT parent FROM events WHERE id=intake.id AND scope='public'))=?",
                (child, key),
            ).fetchone()
        ):
            return dict(status=status, action=action, effect=effect)
        key = child


def next_due(db, base):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='plans'").fetchone():
        return base
    first = db.execute("SELECT min(due) FROM plans").fetchone()[0]
    return min(filter(None, (base, first)), default=None)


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
    db.execute("""CREATE TABLE IF NOT EXISTS reading_pages(
        handle TEXT PRIMARY KEY, scope TEXT NOT NULL, action TEXT NOT NULL, query TEXT NOT NULL, cursor TEXT NOT NULL)""")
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
            "SELECT seq,scope,json_remove(body,'$.document') FROM notebook WHERE scope IN ('public',?) AND json_extract(body,'$.term') IS NULL ORDER BY seq DESC LIMIT 50",
            (scope,),
        )
    ]


def history(db, scope, query):
    db.create_function("fold", 1, str.casefold)
    offset = 0
    if page := re.fullmatch(r"\+(\d{1,9}) (.+)", query):
        offset = int(page[1])
        query = page[2]
    if query == "@chat":
        return [
            dict(row)
            for row in db.execute(
                """SELECT e.id,e.text||char(10)||coalesce(json_extract(o.result,'$.decision.text'),'') AS text
        FROM events e LEFT JOIN operations o ON e.id=o.id AND e.scope=o.scope
        WHERE e.scope=? AND e.scope!='public' AND e.kind='message' ORDER BY e.rowid DESC LIMIT 20 OFFSET ?""",
                (scope, offset),
            )
        ]
    if query == "@decisions":
        return [
            dict(row)
            for row in db.execute(
                """SELECT id,json_extract(result,'$.decision.action') AS action,
            json_extract(result,'$.decision.text') AS text,json_extract(result,'$.decision.reason') AS reason,
            json_extract(result,'$.effect') AS effect,json_extract(result,'$.observed_at') AS at_utc
            FROM operations WHERE scope='public' AND status='decided' ORDER BY rowid DESC LIMIT 20 OFFSET ?""",
                (offset,),
            )
        ]
    if query == "@posts":
        return [
            dict(row)
            for row in db.execute(
                "SELECT id,text FROM events WHERE scope='public' AND kind='post' ORDER BY rowid DESC LIMIT 20 OFFSET ?",
                (offset,),
            )
        ]
    if query in ("@plans", "@watches"):
        sql = (
            "SELECT name AS id,due||' '||topic AS text FROM plans ORDER BY due,name"
            if query == "@plans"
            else "SELECT source AS id,mode||' '||state||' '||source AS text FROM observations ORDER BY rowid DESC"
        )
        return [dict(row) for row in db.execute(sql + " LIMIT 20 OFFSET ?", (offset,))]
    if part := re.fullmatch(r"#(\d{1,18}) \+(\d{1,9})", query):
        start = int(part[2] or 0)
        return [
            dict(id="#" + part[1], text=row[0], fragment=True)
            for row in db.execute(
                """SELECT substr(coalesce(json_extract(body,'$.document'),body),?,4000)
        FROM notebook WHERE seq=? AND scope IN ('public',?) AND json_extract(body,'$.term') IS NULL""",
                (start + 1, part[1], scope),
            )
        ]
    rows = db.execute(
        """SELECT ref,body FROM (
        SELECT id AS ref,text AS body,0 AS priority,rowid AS n FROM events WHERE scope IN ('public',?) AND kind!='wake' AND source NOT IN ('recall','private_search')
        UNION ALL SELECT id,json_extract(result,'$.decision.text')||char(10)||coalesce(json_extract(result,'$.decision.reason'),''),1,rowid FROM operations WHERE scope IN ('public',?) AND status='decided' AND json_extract(result,'$.decision.action')!='recall'
        UNION ALL SELECT key,json_extract(payload,'$.text'),2,rowid FROM revisions WHERE scope IN ('public',?)
        UNION ALL SELECT '#'||seq,body,3,seq FROM notebook WHERE scope IN ('public',?) AND json_extract(body,'$.term') IS NULL
        ) WHERE instr(fold(coalesce(body,'')),?) OR ref=? ORDER BY ref=? DESC,priority,n DESC LIMIT 20 OFFSET ?""",
        (scope, scope, scope, scope, query.casefold(), query, query, offset),
    )
    results = []
    for key, body in rows:
        if key.startswith("#"):
            item = json.loads(body)
            document = item.pop("document", "")
            if document:
                pos = max(0, document.casefold().find(query.casefold()) - 80)
                item["excerpt"] = document[pos : pos + 4000]
                item["length"] = len(document)
                item["offset"] = pos
            body = _json(item)
        results.append(dict(id=key, text=body))
    return results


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
        **({"document": row["document"]} if "document" in row else {}),
        source=source,
        query=query,
        excerpt=(row.get("text") or row.get("extract") or "")[:4096],
        author=row.get("username"),
        external_id=row.get("id"),
        title=row.get("title"),
        timestamp=row.get("timestamp"),
        urls=[row["permalink"]] if row.get("permalink") else [],
    )
