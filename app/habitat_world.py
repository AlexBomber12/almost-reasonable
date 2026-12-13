"""Opt-in public reading for a shadow profile. No publisher or private inputs."""

from hashlib import sha256
from html import unescape
from http.client import HTTPSConnection, HTTPException
import json
import re
from urllib.parse import urlencode

from app.habitat import _key, _json, _text


class Wikipedia:
    """One bounded search excerpt. Never follow a redirect or a result URL."""

    def __init__(self, connect=HTTPSConnection):
        self.connect = connect

    def __call__(self, query):
        language, _, term = query.strip().partition(":")
        if (
            language
            not in {"en", "ru", "hu", "de", "fr", "es", "it", "ja", "zh", "pt", "uk"}
            or not term.strip()
            or len(term.encode()) > 256
            or re.search(r"[@:/\\\x00-\x1f]", term)
        ):
            raise ValueError("invalid_public_query")
        host = language + ".wikipedia.org"
        connection = self.connect(host, timeout=8)
        try:
            connection.request(
                "GET",
                "/w/rest.php/v1/search/page?" + urlencode({"q": term, "limit": 1}),
                headers={
                    "User-Agent": "AlmostReasonable/1.0 (https://github.com/AlexBomber12/almost-reasonable)",
                    "Accept": "application/json",
                },
            )
            response = connection.getresponse()
            body = response.read(65537)
            if response.status != 200 or len(body) > 65536:
                raise ValueError("search_unavailable")
            page = json.loads(body)["pages"][0]
            key = page["id"]
            if type(key) is not int or key < 1:
                raise ValueError("invalid_page")
            text = unescape(re.sub(r"<[^>]*>", "", page["excerpt"]))
            return (
                f"https://{host}/?curid={key}",
                _text(page["title"] + " — " + _text(text)),
            )
        except (KeyError, IndexError, TypeError) as error:
            raise ValueError("invalid_response") from error
        finally:
            connection.close()


def follow(home, lookup, *, halted=lambda: False):
    """Claim the oldest public request once. Interruptions never auto-retry."""
    with home._exclusive(), home._open() as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            stopped, epoch = db.execute(
                "SELECT stopped,generation FROM control"
            ).fetchone()
            if stopped:
                return "stopped"
            home._ensure_reads(db)
            row = db.execute("""
                SELECT o.id,o.rowid,o.result,a.state,json_extract(o.frame,'$.wikipedia_epoch'),e.kind FROM operations o
                JOIN events e ON e.id=o.event
                LEFT JOIN reads a ON a.operation=o.id
                WHERE json_extract(o.frame,'$.wikipedia_epoch') IS NOT NULL AND o.scope='public' AND o.status='decided'
                AND json_extract(o.result,'$.decision.action')='research'
                AND NOT EXISTS (SELECT 1 FROM events WHERE kind='research' AND parent=o.id)
                AND NOT EXISTS (SELECT 1 FROM intake WHERE scope='public' AND started IS NULL
                    AND json_extract(body,'$[0]')='research' AND json_extract(body,'$[3]')=o.id)
                ORDER BY o.rowid LIMIT 1
            """).fetchone()
            if not row:
                return "idle"
            op, seq, raw, claim, issued, trigger = row
            choice = json.loads(raw)["decision"]
            question = choice["question_key"]
            query = choice["text"]
            version, latest = db.execute(
                """
                SELECT MAX(CASE WHEN o.rowid<=? THEN r.revision END), MAX(r.revision)
                FROM revisions r JOIN operations o ON o.id=r.operation
                WHERE r.scope='public' AND r.key=?
            """,
                (seq, question),
            ).fetchone()
            digest = sha256(" ".join(query.casefold().split()).encode()).hexdigest()
            if claim:
                status = "unknown"
            elif issued != epoch:
                status = "stopped"
            elif trigger == "research":
                status = "chain_limit"
            elif version != latest:
                status = "superseded"
            elif db.execute("SELECT 1 FROM reads WHERE digest=?", (digest,)).fetchone():
                status = "duplicate"
            else:
                status = "reading"
            db.execute(
                "INSERT OR IGNORE INTO reads VALUES(?,?,?)", (op, digest, status)
            )
        if status == "reading" and (
            halted()
            or db.execute("SELECT generation FROM control").fetchone()[0] != epoch
        ):
            status = "stopped"
        if status == "reading":
            try:
                source, body = lookup(query)
                _text(source, 360)
                _text(body)
                status = "queued"
            except (ValueError, OSError, HTTPException, RecursionError):
                status = "unavailable"
        with db:
            db.execute("BEGIN IMMEDIATE")
            if (
                halted()
                or db.execute("SELECT generation FROM control").fetchone()[0] != epoch
            ):
                status = "stopped"
            db.execute("UPDATE reads SET state=? WHERE operation=?", (status, op))
            key = _key("public", sha256(("evidence/" + op).encode()).hexdigest())
            label = f"{question}@{version}"
            if status == "queued":
                data = _json(["research", body, label + " " + source, op])
                db.execute(
                    "INSERT INTO intake VALUES(?,'public',?,?,NULL)",
                    (key, sha256(data.encode()).hexdigest(), data),
                )
            else:
                # Close pending without scheduling another paid model call.
                db.execute(
                    "INSERT INTO events VALUES(?,'public','research',?,?,?)",
                    (key, "No evidence: " + status, label, op),
                )
        return status
