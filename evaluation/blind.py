"""Freeze private instructions and separate respondent, reviewer and custodian views."""
import hashlib
import json
import math
import secrets


def digest(value):
    raw = json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("time must be a finite nonnegative number")
    return value


def check_fact(fact):
    kind, expected = fact["kind"], fact["value"]
    if kind not in {"text", "parameter", "order", "ownership", "motion", "cause", "result",
                    "premise", "semantic", "unknown"}:
        raise ValueError(f"unknown fact type: {kind}")
    ignore = fact.get("ignore", "")
    allowed = " \t\n\r　" + ("，,。！？!?、" if kind == "text" else "")
    if any(c not in allowed for c in ignore):
        raise ValueError("unsafe ignore characters")
    if kind == "unknown":
        if expected is not None:
            raise ValueError("unknown requires null")
    elif not isinstance(expected, str) or not expected.translate(str.maketrans("", "", ignore)).strip():
        raise ValueError("empty expected value")


def freeze(rubric):
    if not isinstance(rubric["request"], str) or not rubric["request"].strip():
        raise ValueError("missing public request")
    if not rubric["conditions"] or not rubric["questions"]:
        raise ValueError("missing controls or questions")
    facts = {}
    for rule in rubric["questions"].values():
        seconds(rule["tolerance"])
        if not rule["windows"] or not rule["facts"]:
            raise ValueError("missing evidence windows or facts")
        for start, end in rule["windows"]:
            if seconds(start) >= seconds(end):
                raise ValueError("empty evidence window")
        for key, fact in rule["facts"].items():
            check_fact(fact)
            if facts.setdefault(key, fact) != fact:
                raise ValueError(f"inconsistent fact: {key}")
    return dict(rubric=rubric, digest=digest(rubric))


def verify(frozen):
    if freeze(frozen["rubric"])["digest"] != frozen["digest"]:
        raise ValueError("frozen rubric digest mismatch")
    return frozen["rubric"]


def blind(frozen, batch):
    questions = verify(frozen)["questions"]
    if not batch or len({r["id"] for r in batch}) != len(batch):
        raise ValueError("empty batch or duplicate paper")
    key, forms = {}, {}
    for paper in batch:
        uid = secrets.token_hex(12)
        key[uid] = paper["id"]
        if not paper["answers"].keys() <= questions.keys():
            raise ValueError(f"unknown question on {uid}")
        forms[uid] = {}
        for q, answer in paper["answers"].items():
            if not isinstance(answer["text"], str):
                raise ValueError("answer text required")
            forms[uid][q] = dict(text=answer["text"], times=list(map(seconds, answer["times"])),
                                 evidence=list(map(seconds, answer["evidence"])))
    # Don't reveal run order in the anonymous packet.
    packet = dict(frozen=frozen["digest"], forms=dict(sorted(forms.items())))
    return dict(packet, digest=digest(packet)), key
