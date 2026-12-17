"""Grade a frozen paper using evidence explicitly verified by the reviewer."""
from collections import Counter
from decimal import Decimal

from blind import digest, seconds, verify


def distances(citations, evidence, windows, tolerance):
    cited, direct = ([Decimal(str(x)) for x in values] for values in (citations, evidence))
    tol = Decimal(str(tolerance))

    def nearest(x, points):
        return min((abs(x - y) for y in points), default=None)

    errors = [nearest(x, direct) for x in cited]
    missing = []
    for i, (start, end) in enumerate(windows, 1):
        # Tolerance applies only to the citation, never to the evidence bounds.
        if not any(Decimal(str(start)) <= p < Decimal(str(end))
                   and cited and nearest(p, cited) <= tol for p in direct):
            missing.append(i)
    ok = not missing and all(x is not None and x <= tol for x in errors)
    return ok, missing, [float(x) if x is not None else None for x in errors]


def classify(fact, key, text, observations):
    expected = fact["value"]
    if not text.strip() or key not in observations:
        return "unknown_omitted" if expected is None else "missing"
    observed = observations[key]
    if expected is None:
        return None if observed is None else "unknown"
    if observed is None:
        return "missing"
    table = str.maketrans("", "", fact.get("ignore", ""))
    literal = observed.translate(table)
    if literal != expected.translate(table):
        return fact["kind"]
    if fact["kind"] in {"text", "parameter"} and literal not in text.translate(table):
        return fact["kind"]
    return None


def resolved(review):
    return not review.get("dispute") or bool((review.get("decision") or "").strip())


def human_reviewed(review):
    return bool(review and review["by"] == "human" and resolved(review)
                and (review.get("source") or "").strip() and (review.get("reviewer") or "").strip())


def question(rule, answer, review):
    direct = list(map(seconds, review["direct"]))
    if (review["by"] not in {"ai", "human"} or not review["note"].strip()
            or not isinstance(review["unsupported"], list)
            or not review["facts"].keys() <= rule["facts"].keys()):
        raise ValueError("invalid review")
    if not set(direct) <= set(answer["evidence"]):
        raise ValueError("unavailable evidence")
    timing, missing, errors = distances(answer["times"], direct, rule["windows"], rule["tolerance"])
    hits, mistakes = [], {}
    unsupported = len(review["unsupported"])
    for key, fact in rule["facts"].items():
        error = classify(fact, key, answer["text"], review["facts"])
        if error:
            mistakes[key] = error
            unsupported += int(error == "unknown")
        else:
            hits.append(key)
    correct = timing and not mistakes and not unsupported and resolved(review)
    return dict(hits=hits, mistakes=mistakes, unsupported=unsupported,
                timing=timing, time_errors=errors, missing_windows=missing,
                correct=correct, human_reviewed=human_reviewed(review), review=review)


def paper(rules, answers, reviews):
    questions, errors = {}, Counter()
    if reviews.keys() != rules.keys():
        raise ValueError("review must cover all questions")
    known, exact, recalled, matched = set(), set(), set(), set()
    for q, rule in rules.items():
        item = question(rule, answers.get(q, dict(text="", times=[], evidence=[])), reviews[q])
        questions[q] = item
        errors.update(item["mistakes"].values())
        if not item["timing"]:
            errors["time"] += 1
        if item["unsupported"]:
            errors["unsupported"] += item["unsupported"]
        for key, fact in rule["facts"].items():
            if fact["kind"] == "unknown":
                continue
            known.add(key)
            if key in item["hits"] and item["timing"]:
                recalled.add(key)
            if fact["kind"] in {"text", "parameter"}:
                exact.add(key)
                if key in item["hits"]:
                    matched.add(key)
    return dict(questions=questions, errors=errors, recall=dict(matched=len(recalled), required=len(known)),
                exact=dict(matched=len(matched), required=len(exact)),
                all_correct=all(item["correct"] for item in questions.values()),
                human_reviewed=all(item["human_reviewed"] for item in questions.values()))


def score(frozen, packet, opinions, revision=None):
    rubric = verify(frozen)
    forms = packet["forms"]
    if (not forms or packet["frozen"] != frozen["digest"]
            or packet["digest"] != digest(dict(frozen=packet["frozen"], forms=forms))):
        raise ValueError("anonymous packet digest mismatch")
    if revision is not None:
        updated = verify(revision)
        if (any(rubric[k] != updated[k] for k in ("request", "conditions"))
                or rubric["questions"].keys() != updated["questions"].keys()):
            raise ValueError("a changed task requires a new batch")
        rubric, frozen = updated, revision
    if opinions.keys() != forms.keys():
        raise ValueError("review must cover all papers")
    papers = {uid: paper(rubric["questions"], answers, opinions[uid])
              for uid, answers in forms.items()}
    return dict(frozen=frozen, packet_digest=packet["digest"], papers=papers,
                human_reviewed=all(p["human_reviewed"] for p in papers.values()))
