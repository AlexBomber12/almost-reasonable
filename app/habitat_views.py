"""Role-specific views over an isolated pilot. No secret or model access."""

import json

from app import initiative as init, fieldwork as fw
from app.habitat import LabError, _json


class Portal:
    def __init__(self, home, *, owner=False, owner_participant=None):
        self.home = home
        self.owner = owner
        self.owner_participant = owner_participant

    def _authorize(self, scope):
        allowed = ("operator",) if self.owner else self.home.participants
        if scope not in allowed:
            raise LabError("forbidden")

    def act(self, scope, data):
        self._authorize(scope)
        if scope == self.owner_participant and data in (
            {"action": "stop"},
            {"action": "resume"},
        ):
            return Portal(self.home, owner=True).act("operator", data)
        if self.owner:
            if data not in ({"action": "stop"}, {"action": "resume"}):
                raise LabError("invalid_control")
            self.home.stop(data["action"] == "stop")
            return self.home.status()
        if type(data) is not dict or data.get("confirmed") is not True:
            raise LabError("confirmation_required")
        if (
            set(data) == {"action", "confirmed", "id"} and data["action"] == "cancel"
        ) or (
            set(data) == {"action", "confirmed", "id", "request"}
            and data["action"] == "continue"
        ):
            return fw.control(self.home, scope, data)
        if set(data) == {"action", "confirmed", "text"} and data["action"] == "find":
            from app.continuity_experiment import _text

            with self.home._open() as db:
                return dict(matches=fw.history(db, scope, _text(data["text"], 512)))
        if set(data) == {"action", "confirmed", "text"} and data["action"] == "share":
            return init.share(self.home, data["text"])
        if set(data) == {"action", "confirmed", "text", "id"} and data["action"] in (
            "search",
            "research",
        ):
            return dict(
                status=self.home.enqueue(
                    scope,
                    data["id"],
                    "message",
                    data["text"],
                    source="chat_" + data["action"],
                )
            )
        if data == dict(action="erase", confirmed=True):
            return self._erase(scope)
        source = ""
        if data.get("autonomy") is True:
            data = data.copy()
            del data["autonomy"]
            source = "chat_agent"
        if (
            set(data) != {"action", "id", "text", "post", "confirmed"}
            or data["action"] != "send"
        ):
            raise LabError("invalid_input")
        parent = data["post"]
        if parent is not None and parent not in {
            post["id"] for post in self.view(scope)["posts"]
        }:
            raise LabError("post_missing")
        return dict(
            status=self.home.enqueue(
                scope, data["id"], "message", data["text"], source=source, parent=parent
            )
        )

    def view(self, scope):
        self._authorize(scope)
        with self.home._open() as db, db:
            db.execute("BEGIN")
            if self.owner:
                decisions = []
                for operation, body, receipt in db.execute(
                    """SELECT o.id,o.result,(SELECT source FROM events WHERE kind='post' AND parent=o.id)
                    FROM operations o WHERE o.scope='public' AND o.status='decided' ORDER BY o.rowid DESC LIMIT 50"""
                ):
                    result = json.loads(body)
                    choice = result["decision"]
                    decisions.append(
                        dict(
                            operation=operation,
                            at=result.get("observed_at"),
                            action=choice["action"],
                            reason=choice["reason"],
                            text=choice["text"],
                            effect=result["effect"],
                            receipt=receipt,
                            searched=bool(
                                db.execute(
                                    """SELECT 1 FROM events WHERE scope='public' AND parent=? AND source='web_search'
                                AND text!='No verified web sources'""",
                                    (operation,),
                                ).fetchone()
                            ),
                            delay=choice.get("wake_minutes"),
                            web=[
                                url
                                for row in db.execute(
                                    """SELECT text FROM events WHERE scope='public' AND kind='research'
                                AND parent=? AND id GLOB 'web-*' AND source='web_search'""",
                                    (operation,),
                                )
                                for url in row[0].splitlines()
                                if url.startswith(("https://", "http://"))
                            ],
                            sources=[
                                dict(row)
                                for row in db.execute(
                                    "SELECT kind,text,source FROM events WHERE scope='public' AND id IN (SELECT value FROM json_each(?))",
                                    (_json(choice["based_on"]),),
                                )
                            ],
                            changes=[
                                dict(
                                    kind=item["kind"],
                                    text=item["text"],
                                    revision=item["base_revision"] + 1,
                                )
                                for item in choice["updates"]
                            ],
                        )
                    )
                counts = db.execute("""SELECT count(*) FILTER(WHERE model_kind='habitat-sol') AS pilot_slots,
                     count(*) FILTER(WHERE model_kind='habitat-project') AS project_operations,
                     count(*) FILTER(WHERE status='unknown' OR json_extract(result,'$.effect')='unknown') AS unknown,
                     count(*) FILTER(WHERE status='failed') AS failed,
                     count(*) FILTER(WHERE json_extract(result,'$.effect') IN ('queued','prepared')) AS outgoing,
                     count(*) FILTER(WHERE json_extract(result,'$.retry_at') IS NOT NULL AND json_extract(result,'$.effect') IN ('queued','prepared')) AS delayed,
                     count(*) FILTER(WHERE json_extract(result,'$.effect') IN ('queued','prepared') AND json_extract(result,'$.observed_at') IS NULL) AS interrupted,
                     max(json_extract(result,'$.observed_at')) FILTER(WHERE status='decided' AND scope='public') AS last_public
                     FROM operations""").fetchone()
                return dict(
                    control=self.home.snapshot_status(db) | dict(counts),
                    decisions=decisions,
                    observations=init.summary(db) if init.enabled(db) else [],
                )
            posts = [
                dict(
                    id=source.split(":", 3)[2],
                    text=text,
                    simulated=source.startswith("simulated:"),
                )
                for source, text in db.execute(
                    "SELECT source,text FROM events WHERE scope='public' AND kind='post' AND ((source GLOB 'inherited:threads:*' AND parent IS NULL) OR ((source GLOB 'simulated:threads:*' OR source GLOB 'live:threads:*' OR source GLOB 'live:reply:*') AND parent IS NOT NULL)) ORDER BY rowid DESC LIMIT 100"
                )
            ]
            rows = db.execute(
                """
                SELECT i.id,i.body,e.text,coalesce(o.status,'queued'),o.result,p.text,coalesce(e.source,json_extract(i.body,'$[2]'))
                FROM intake i LEFT JOIN events e ON e.id=i.id AND e.scope=i.scope
                LEFT JOIN operations o ON o.id=i.id AND o.scope=i.scope
                LEFT JOIN events p ON p.scope='public' AND p.kind='post' AND p.id=coalesce(e.parent,json_extract(i.body,'$[3]'))
                WHERE i.scope=? AND i.digest!='' ORDER BY i.rowid DESC LIMIT 100
            """,
                (scope,),
            ).fetchall()
            ready = db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='notebook'"
            ).fetchone()
            turns = []
            for key, body, text, status, raw, linked, source in reversed(rows):
                result = json.loads(raw) if raw else {}
                decision = result.get("decision", {})
                turns.append(
                    dict(
                        id=key,
                        post=linked,
                        text=text or json.loads(body)[1],
                        status=decision.get("action", result.get("error", status)),
                        answer=decision.get("text", ""),
                    )
                )
                if ready:
                    items = fw.materials(db, scope, key)
                    turns[-1].update(
                        fw.receipt(items),
                        materials=items,
                        web=fw.receipt(items)["urls"],
                        memory_status=decision.get("memory_status"),
                        can_resume=status in ("failed", "unknown", "cancelled"),
                    )
                if (
                    source.startswith("resume:")
                    and turns[-1]["text"] == "Возврат к разговору по расписанию"
                ):
                    turns[-1]["scheduled"] = True
                if "handoff" in decision:
                    turns[-1]["followup"] = fw.followup(db, decision["handoff"])
                if "bridge" in result:
                    turns[-1]["reading"] = result["bridge"]["action"]
                if "progress" in result:
                    turns[-1]["progress"] = result["progress"]
                receipt = db.execute(
                    "SELECT text FROM events WHERE scope=? AND source='private_search' AND parent=?",
                    (scope, key),
                ).fetchone()
                if receipt:
                    search = json.loads(receipt[0])
                    turns[-1]["web"] = search["urls"]
                    queries = search.get("queries") or (
                        [search["query"]] if search.get("query") else []
                    )
                    turns[-1].update(
                        queries=queries,
                        query=next(iter(queries), None),
                        blocked=search.get("blocked", 0),
                        failures=search.get("failures", 0),
                    )
                if "intention" in decision:
                    turns[-1]["intention"] = decision["intention"]
                if decision.get("wake_minutes") is not None:
                    turns[-1]["delay"] = decision["wake_minutes"]
            memory = [
                dict(text=item["text"], revision=item["revision"], kind=item["kind"])
                for item in self.home._states(db, scope)
                if item["scope"] == scope
            ]
            result = dict(posts=posts, turns=turns, memory=memory)
            if ready:
                result.update(
                    plans=fw.plans(db),
                    clock=fw.clock(db),
                    library=fw.library(db, scope),
                    watches=init.summary(db),
                    next_wake=self.home.snapshot_status(db)["next_wake"],
                )
            if init.enabled(db):
                result["shared"] = init.shared(db)
                result["common"] = [
                    m["text"]
                    for m in self.home._states(db, "public")
                    if not db.execute(
                        "SELECT 1 FROM shelved WHERE key=?", (m["key"],)
                    ).fetchone()
                ]
        if scope == self.owner_participant:
            result["management"] = Portal(self.home, owner=True).view("operator")
        return result

    def _erase(self, scope):
        # Shared interests have their own public provenance. Keep
        # only spent operation identities and fences against a delayed retry.
        with self.home._open() as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            erased = _json(dict(scope=scope, status="erased"))
            db.execute(
                "INSERT OR IGNORE INTO operations SELECT id,id,scope,'erased','erased',NULL,? FROM intake WHERE scope=?",
                (erased, scope),
            )
            db.execute(
                "UPDATE operations SET frame=NULL,result=?,status='erased' WHERE scope=?",
                (erased, scope),
            )
            db.execute(
                "UPDATE intake SET body=NULL,digest='',started=coalesce(started,-rowid) WHERE scope=?",
                (scope,),
            )
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='notebook'"
            ).fetchone():
                fw.ensure(db)
                db.execute("DELETE FROM dialog_returns WHERE scope=?", (scope,))
                db.execute("DELETE FROM reading_pages WHERE scope=?", (scope,))
                db.execute("DELETE FROM notebook WHERE scope=?", (scope,))
                db.execute("UPDATE plans SET scope='public' WHERE scope=?", (scope,))
            db.execute("DELETE FROM revisions WHERE scope=?", (scope,))
            db.execute("DELETE FROM events WHERE scope=?", (scope,))
        return dict(status="erased")
