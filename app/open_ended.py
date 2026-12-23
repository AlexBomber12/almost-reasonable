"""Offline v2 journal. Only the operator's simulator can attest a draft.

A post references an operation, a comment or a chat question references a
public post. No external actions, clock-driven deadlines or injected topics.
"""

import json
import re

from app.continuity_experiment import Lab, LabError, MAX_FRAME_BYTES, _json


class OpenEnded(Lab):
    version = "ar-open-ended-v2"
    check_private_projections = False
    require_all_states = False
    authority = "simulation only; no external effects"

    def _check_parent(self, db, key, scope, kind, text, parent):
        if parent is None or kind == "research":
            return super()._check_parent(db, key, scope, kind, text, parent)
        if kind == "post":
            if db.execute(
                "SELECT 1 FROM events WHERE kind='post' AND parent=? AND id!=?",
                (parent, key),
            ).fetchone():
                raise LabError("already_linked")
            row = db.execute(
                "SELECT result FROM operations WHERE id=? AND scope='public' AND status='decided'",
                (parent,),
            ).fetchone()
            if row:
                decision = json.loads(row[0])["decision"]
                if decision["action"] == "draft" and decision["text"] == text:
                    return
            raise LabError("draft_mismatch")
        if (
            kind not in {"message", "comment"}
            or not db.execute(
                "SELECT 1 FROM events WHERE id=? AND kind='post' AND scope='public'",
                (parent,),
            ).fetchone()
        ):
            raise LabError("post_missing")

    def _validate(self, db, value, frame):
        if (
            isinstance(value, dict)
            and value.get("action") == "no_action"
            and value.get("text")
        ):
            raise LabError("invalid_action")
        if (
            frame["scope"] != "public"
            and isinstance(value, dict)
            and value.get("action") == "draft"
        ):
            raise LabError("invalid_action")
        # Validate revisions against the journal, even when the frame omits
        # an old revision. Each participant has independent working space.
        memory = [
            m for m in self._states(db, frame["scope"]) if m["scope"] == frame["scope"]
        ]
        return super()._validate(db, value, frame | {"memory": memory})

    def _frame_fields(self, db):
        return {}

    def _context(self, db, event):
        row = db.execute("SELECT * FROM events WHERE id=?", (event,)).fetchone()
        if row is None:
            raise LabError("event_missing")
        trigger = dict(row)
        scope = trigger["scope"]
        post = trigger if trigger["kind"] == "post" else None
        if trigger["kind"] in {"message", "comment"} and trigger["parent"]:
            post = dict(
                db.execute(
                    "SELECT * FROM events WHERE id=? AND kind='post'",
                    (trigger["parent"],),
                ).fetchone()
            )
        selected = {event: trigger}
        origin = None
        if post:
            selected[post["id"]] = post
            if post["parent"]:
                result = db.execute(
                    "SELECT result FROM operations WHERE id=?", (post["parent"],)
                ).fetchone()
                choice = json.loads(result[0])["decision"]
                origin = dict(
                    operation=post["parent"],
                    reason=choice["reason"],
                    based_on=choice["based_on"],
                    effect="confirmed"
                    if post["source"].startswith("live:")
                    else "simulated_only",
                )
                for key in origin["based_on"]:
                    selected[key] = dict(
                        db.execute(
                            "SELECT * FROM events WHERE id=? AND scope='public'", (key,)
                        ).fetchone()
                    )

        compact = getattr(self, "compact", False)
        pending = [
            dict(operation=r[0], key=r[1])
            for r in db.execute(
                "SELECT o.id,json_extract(o.result,'$.decision.question_key') FROM operations o "
                "WHERE o.scope='public' AND o.status='decided' AND json_extract(o.result,'$.decision.action')='research' "
                "AND NOT EXISTS (SELECT 1 FROM events e WHERE e.kind='research' AND e.parent=o.id) ORDER BY o.rowid"
            )
        ]
        total = db.execute(
            "SELECT COUNT(*) FROM events WHERE scope IN ('public',?)", (scope,)
        ).fetchone()[0]
        memory = self._states(db, scope)
        frame = dict(
            version=self.version,
            identity="Almost Reasonable",
            scope=scope,
            trigger_id=event,
            origin=origin,
            pending=pending,
            authority="private chat, shared public knowledge and scheduling, no publication"
            if compact and scope != "public"
            else self.authority,
            memory=[],
            decisions=[],
            sources=list(selected.values()),
            omitted_events=total - len(selected),
            omitted_states=len(memory),
            **self._frame_fields(db),
        )

        def fits():
            return len(_json(frame).encode()) <= MAX_FRAME_BYTES

        if not fits():
            raise LabError("context_full")

        hidden_origins = set()
        if compact:
            hidden_origins = {
                row[0]
                for row in db.execute("""SELECT r.operation FROM revisions r JOIN shelved USING(key)
                JOIN events e ON e.id=r.operation WHERE r.scope='public' AND e.source IN ('agent_intention','agent_position')""")
            }

        def include(keys, section=None, item=None):
            new = []
            for key in dict.fromkeys(keys):
                if key not in selected and key not in hidden_origins:
                    new.append(
                        dict(
                            db.execute(
                                "SELECT * FROM events WHERE id=? AND scope IN ('public',?)",
                                (key, scope),
                            ).fetchone()
                        )
                    )
            frame["sources"].extend(new)
            if section:
                frame[section].append(item)
            if not fits():
                del frame["sources"][len(selected) :]
                if section:
                    frame[section].pop()
                return
            selected.update((e["id"], e) for e in new)

        if compact:
            if trigger["kind"] == "research" and trigger["parent"]:
                include([trigger["parent"]])
            for r in db.execute(
                "SELECT id FROM events WHERE scope='public' AND kind='note' ORDER BY rowid DESC LIMIT 4"
            ):
                include([r[0]])
        if post:
            for r in db.execute(
                "SELECT id FROM events WHERE kind='comment' AND parent=? ORDER BY rowid DESC LIMIT 2",
                (post["id"],),
            ):
                include([r[0]])
        # Exact post links outrank heuristic matches. Token comparison is
        # deliberately simple and scoped before any ranking takes place.
        terms = set(re.findall(r"\w{4,}", trigger["text"].casefold()))
        if terms and trigger["kind"] == "message":
            matches = []
            for key, body in db.execute(
                "SELECT id,text FROM events WHERE scope='public' AND kind='post' ORDER BY rowid DESC"
            ):
                score = len(terms.intersection(re.findall(r"\w{4,}", body.casefold())))
                if score:
                    matches.append((score, key))
            for _, key in sorted(matches, key=lambda pair: -pair[0])[:3]:
                include([key])
        for r in db.execute(
            """SELECT id,result FROM operations WHERE status='decided' AND scope IN ('public',?)
            AND (?=0 OR id NOT LIKE 'wake-%' OR json_extract(result,'$.decision.action')!='no_action'
            OR json_array_length(result,'$.decision.updates')>0)
            ORDER BY rowid DESC LIMIT 3""",
            (scope, compact),
        ):
            choice = json.loads(r[1])["decision"]
            include(
                choice["based_on"],
                "decisions",
                dict(
                    operation=r[0],
                    action=choice["action"],
                    text=choice["text"],
                    reason=choice["reason"],
                    based_on=choice["based_on"],
                    effect=json.loads(r[1])["effect"],
                ),
            )
        # Never let lexical key order pin old questions ahead of new
        # decisions. Rank revisions by insertion order within this journal.
        recency = {
            (audience, key): sequence
            for audience, key, sequence in db.execute(
                "SELECT scope,key,MAX(rowid) FROM revisions WHERE scope IN ('public',?) GROUP BY scope,key",
                (scope,),
            )
        }
        memory.sort(
            key=lambda item: recency[(item["scope"], item["key"])], reverse=True
        )
        hidden = (
            {r[0] for r in db.execute("SELECT key FROM shelved")} if compact else set()
        )
        for item in memory:
            if item["scope"] == "public" and item["key"] in hidden:
                continue
            include(
                item["sources"] + item.get("previous", {}).get("sources", []),
                "memory",
                item,
            )
        for r in db.execute(
            "SELECT id FROM events WHERE scope IN ('public',?) AND (?=0 OR kind!='wake') ORDER BY rowid DESC LIMIT 20",
            (scope, compact),
        ):
            include([r[0]])
        frame.update(
            omitted_events=total - len(selected),
            omitted_states=len(memory) - len(frame["memory"]),
        )
        return frame
