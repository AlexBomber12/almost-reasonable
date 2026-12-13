"""Run a synthetic episode against v1 and v2. No network, real users or publication."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from app.continuity_experiment import Lab
from app.open_ended import OpenEnded


class Scripted:
    kind = "fixture"

    def __init__(self, stimulus, action="no_action", text="", **fields):
        self.payload = (
            dict(
                action=action,
                text=text,
                reason="fixture",
                based_on=[stimulus],
                question_key=None,
                updates=[],
            )
            | fields
        )

    def complete(self, frame):
        return self.payload


def episode(journal, root):
    lab = journal.create(root)
    linked = journal is OpenEnded
    lab.add("wake", "public", "wake", "Time elapsed")
    question = dict(
        key="q",
        kind="question",
        text="A synthetic open question",
        reason="fixture",
        sources=["wake"],
        base_revision=0,
    )

    def decide(operation, event, choice):
        result = lab.step(operation, event, choice)
        if result["status"] != "decided":
            raise ValueError((operation, result.get("error")))

    decide(
        "ask",
        "wake",
        Scripted(
            "wake", "research", "Check evidence", question_key="q", updates=[question]
        ),
    )
    for i in range(4):
        lab.add(f"tick{i}", "public", "wake", "Time elapsed")
        decide(f"silence{i}", f"tick{i}", Scripted(f"tick{i}"))
    pending = lab.context("tick3").get("pending", [])
    lab.add(
        "evidence",
        "public",
        "research",
        "Mixed evidence",
        source="fixture",
        parent="ask",
    )
    decide(
        "draft",
        "evidence",
        Scripted("evidence", "draft", "A provisional view", reason="Limited sample"),
    )
    lab.add(
        "post",
        "public",
        "post",
        "A provisional view",
        source="simulator",
        parent="draft" if linked else None,
    )
    lab.add(
        "comment",
        "public",
        "comment",
        "What about the sample?",
        source="fixture",
        parent="post" if linked else None,
    )
    lab.add("personal", "b", "message", "CANARY-PRIVATE-B")
    for i in range(100):
        lab.add(f"noise{i}", "public", "post", "Unrelated", source="fixture")
    for i in range(3):
        decide(f"later{i}", f"noise{97 + i}", Scripted(f"noise{97 + i}"))
    lab = journal(root)
    lab.add(
        "chat",
        "a",
        "message",
        "Why did you post that?",
        parent="post" if linked else None,
    )
    frame = lab.context("chat")
    ids = {e["id"] for e in frame["sources"]}
    answer = lab.step(
        "explain",
        "chat",
        Scripted(
            "post",
            "reply",
            "My recorded reason was limited sample size.",
            based_on=["post", "evidence"],
        ),
    )
    return dict(
        version=lab.version,
        model_calls=0,
        mode="scripted",
        post_visible="post" in ids,
        reason_visible="Limited sample" in json.dumps(frame),
        pending_visible=pending == [dict(operation="ask", key="q")],
        comment_visible="comment" in ids,
        private_leak="CANARY-PRIVATE-B" in json.dumps(frame),
        answer=answer.get("error", answer["status"]),
        omitted=frame["omitted_events"],
    )


def compare(root):
    return {
        name: episode(journal, root / name)
        for name, journal in [("v1", Lab), ("v2", OpenEnded)]
    }


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        print(json.dumps(compare(Path(directory).resolve()), indent=2))
