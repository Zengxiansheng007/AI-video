"""Replay old private judgments. Do not execute code in an input directory."""
import csv
import hashlib
import json
from collections import Counter, defaultdict

from usage import FIELDS, summarize


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def compare(path, rows, key):
    indexed = {r[key]: r for r in rows}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for expected in csv.DictReader(handle):
            uid = expected[key]
            actual = indexed.pop(uid, {})
            for k, v in expected.items():
                observed = str(actual.get(k))
                if observed != v:
                    yield dict(id=uid, field=k, csv=v, actual=observed)
    for uid in indexed:
        yield dict(id=uid, field="missing CSV row")


def marks(raw, auto, changes):
    content = auto["content"].copy()
    clock = auto["clock"]
    if len(content) != len(clock) or len(content) != len(raw["answers"]):
        raise ValueError("inconsistent question counts")
    for number, correction in changes.items():
        if not 1 <= int(number) <= len(content):
            raise ValueError("unknown correction target")
        content[int(number) - 1] = correction
    if any(x not in (0, 1) for x in content + clock):
        raise ValueError("non-binary judgment")
    mask = "".join(str(a * b) for a, b in zip(content, clock))
    return dict(text="".join(map(str, content)), time_match="".join(map(str, clock)),
                mask=mask, correct=mask.count("1"), questions=len(mask))


def replay(root):
    changes = load(root / "exceptions.json")
    records, checks = [], []
    errors = defaultdict(Counter)
    for directory in sorted((root / "records").iterdir()):
        if not directory.is_dir():
            continue
        suite = directory.name
        answers = load(root / "review" / f"{suite}.json")
        auto = load(root / "review" / f"{suite}-auto.json")
        for path in sorted(directory.glob("*/*/*.json")):
            raw = load(path)
            _, case, route, trial = raw["job"]
            uid = hashlib.sha256(("review-1" + raw["thread_ids"][0]).encode()).hexdigest()[:6]
            if (raw["job"][0] != suite or len(raw["thread_ids"]) != 1
                    or not raw["ok"] or raw["code"] or raw["tool_calls"]
                    or answers.pop(uid) != dict(case=case, answers=raw["answers"])
                    or auto[uid]["case"] != case):
                raise ValueError(f"{uid}: inconsistent archived record")
            decisions = marks(raw, auto.pop(uid), changes.pop(uid, {}))
            stage = {"recheck": "repair", "fullfix": "repair",
                     f"follow{trial}": "follow"}.get(suite, suite)
            errors[stage].update(questions=decisions["questions"], correct=decisions["correct"],
                                 content=decisions["text"].count("0"),
                                 time=decisions["time_match"].count("0"))
            row = dict(id=uid, case=case, route=route, trial=trial, stage=stage, suite=suite,
                       usage=raw["usage"], seconds=raw["seconds"], status="ok",
                       retry_events=raw["network_retries"], **decisions)
            records.append(row)
            checks.append(dict(row, blind_id=uid, images=len(raw["images"]),
                               candidate_frames=raw["cells"],
                               record=path.relative_to(root).as_posix().replace("/", "\\")))
        if answers or auto:
            raise ValueError(f"{suite}: unmatched anonymous entries")
    if changes:
        raise ValueError("unmatched corrections")
    report = summarize(records)
    by_id = {r["id"]: r for r in checks}
    for row in report["attempts"]:
        cached = row["usage"].get("cached_input_tokens")
        net = None if cached is None or row["total"] is None else row["total"] - cached
        metrics = {name: row["usage"].get(name) for name in FIELDS}
        by_id[row["id"]].update(metrics, total=row["total"], uncached_plus_output=net)
    for cycle in report["cycles"]:
        a, b = (by_id[cycle[k]] for k in ("first_id", "follow_id"))
        score = a["correct"] + b["correct"]
        net = [a["uncached_plus_output"], b["uncached_plus_output"]]
        cycle.update(first=a["total"], follow=b["total"], score=score,
                     pass_all=score == a["questions"] + b["questions"],
                     uncached_plus_output=sum(net) if None not in net else None)
    differences = list(compare(root / "usage.csv", checks, "blind_id"))
    differences.extend(compare(root / "cycle.csv", report["cycles"], "first_id"))
    return dict(report, errors=errors, human_reviewed=False, differences=differences)
