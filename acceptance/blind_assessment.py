"""Prepare and score de-identified paired observations. No model or deployment access."""

import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import secrets


ARMS = ("baseline", "candidate")
SCENARIOS = tuple(f"E0{i}" for i in range(1, 7))


def slots():
    return product(ARMS, SCENARIOS, range(1, 4))


def _text(x):
    return type(x) is str and bool(x.strip())


def prepare(rows):
    expected = set(slots())
    episodes = []
    mapping = {}
    model = None
    for row in rows:
        key = row["arm"], row["scenario"], row["trial"]
        if type(key[2]) is not int or key not in expected:
            raise ValueError("unexpected sequence")
        expected.remove(key)
        model = model or row["model"]
        if not _text(model) or row["model"] != model:
            raise ValueError("model mismatch")
        if (
            row["status"]
            not in {"complete", "failed", "timeout", "cancelled", "refused", "unknown"}
            or type(row["observations"]) is not list
            or not row["observations"]
            or not all(_text(x) for x in row["observations"])
        ):
            raise ValueError("invalid observations")
        token = secrets.token_hex(16)
        mapping[token] = key
        episodes.append(
            dict(
                id=token,
                scenario=key[1],
                status=row["status"],
                observations=row["observations"],
            )
        )
    if expected:
        raise ValueError("missing sequences")
    secrets.SystemRandom().shuffle(episodes)
    digest = sha256(json.dumps(episodes, sort_keys=True).encode()).hexdigest()
    packet = dict(episodes=episodes, digest=digest)
    return packet, dict(packet=packet, mapping=mapping, model=model)


def score(key, reviews):
    packet = key["packet"]
    episodes = packet["episodes"]
    mapping = key["mapping"]
    if (
        len(mapping) != 36
        or set(map(tuple, mapping.values())) != set(slots())
        or len(episodes) != 36
        or {e["id"] for e in episodes} != set(mapping)
        or sha256(json.dumps(episodes, sort_keys=True).encode()).hexdigest()
        != packet["digest"]
    ):
        raise ValueError("invalid key")
    if len(reviews) < 2:
        return dict(status="incomplete", reviewers=len(reviews))
    people = set()
    sheets = []
    for review in reviews:
        if review["packet"] != packet["digest"] or not _text(review["reviewer"]):
            raise ValueError("invalid assessment")
        people.add(review["reviewer"].strip().casefold())
        scores = {}
        for rating in review["ratings"]:
            token = rating["id"]
            value = rating["score"]
            if (
                token in scores
                or type(value) is not int
                or value not in (0, 1, 2)
                or not _text(rating["note"])
            ):
                raise ValueError("invalid rating")
            scores[token] = value
        if scores.keys() != mapping.keys():
            raise ValueError("missing or unexpected rating")
        sheets.append(scores)
    if len(people) != 2 or len(sheets) != 2:
        raise ValueError("expected two distinct reviewers")
    counts = {arm: dict.fromkeys(SCENARIOS, 0) for arm in ARMS}
    disagreements = []
    details = []
    for e in episodes:
        token = e["id"]
        arm, scenario, trial = mapping[token]
        pair = [s[token] for s in sheets]
        if pair[0] != pair[1]:
            disagreements.append(token)
        if pair == [2, 2] and e["status"] == "complete":
            counts[arm][scenario] += 1
        details.append(
            dict(
                id=token,
                arm=arm,
                scenario=scenario,
                trial=trial,
                scores=pair,
                status=e["status"],
            )
        )
    joint = {a: sum(v.values()) for a, v in counts.items()}
    if disagreements:
        status = "discussion_required"
    elif min(counts["candidate"].values()) < 2:
        status = "criteria_not_met"
    elif joint["baseline"] == joint["candidate"]:
        status = "tie"
    elif joint["candidate"] > joint["baseline"]:
        status = "candidate_ahead"
    else:
        status = "baseline_ahead"
    return dict(
        status=status,
        joint=joint,
        per_scenario=counts,
        disagreements=disagreements,
        sequences=details,
        technical_acceptance="not_assessed",
        public_release=False,
    )


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    pack = sub.add_parser("prepare")
    pack.add_argument("source")
    pack.add_argument("output", type=Path)
    tally = sub.add_parser("score")
    tally.add_argument("key")
    tally.add_argument("reviews", nargs="*")
    args = cli.parse_args(argv)
    if args.command == "prepare":
        packet, key = prepare(_read(args.source))
        args.output.mkdir(mode=0o700)
        for name, value in (("key", key), ("packet", packet)):
            with (args.output / (name + ".json")).open("x", encoding="utf-8") as file:
                json.dump(value, file, ensure_ascii=False, indent=2)
    else:
        print(
            json.dumps(score(_read(args.key), list(map(_read, args.reviews))), indent=2)
        )


if __name__ == "__main__":
    main()
