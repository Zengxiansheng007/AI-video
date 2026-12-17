"""Offline paired replay of fresh G and single-component removals."""
import argparse
import json
import re
import sys

from blind import digest, seconds
from compare import ids, observation, require, setting_differences, text
from evaluate import load, save
from grading import human_reviewed
from media import local_path, sha256
from usage import complete_sum, normalize

REMOVED = dict(N1="E", N2="C", N3="F", N4="A", N5="OCR")


def receipt(folder, row, scope, source):
    """Bind the image packet to a separate execution trace for this source and arm."""
    proof = load(folder / "receipt.json")
    require(proof["id"] == row["run"] and proof["group"] == row["group"]
            and proof["scope"] == scope and proof["source"].lower() == source.lower()
            and proof["index"] == row["packet_index_sha256"]
            and proof["log"] == sha256(folder / "log.jsonl"), "capture proof mismatch")
    aliases = {"index": "C", "probe": "E", "audio": "E"}
    seen, extracted = set(), False
    for line in (folder / "log.jsonl").read_text(encoding="utf-8-sig").splitlines():
        event = json.loads(line)
        require(event["g"] == row["group"] and event["scope"] == scope, "wrong capture log")
        step = aliases.get(event["step"], event["step"])
        if step in REMOVED.values():
            seen.add(step)
        if step in ("scan", "extract") and event["code"] == 0:
            extracted = True
    require(extracted and seen == set(row["triggered"]), "capture trace disagrees with attempts")
    return dict(log=proof["log"], seconds=seconds(proof["seconds"]))


def triggers(attempts, group):
    omitted, active = [], []
    for name in REMOVED.values():
        steps = [a for a in attempts if a["step"] == name]
        require(steps, f"missing trigger log: {name}")
        if any(a.get("reason") == "removed" for a in steps):
            require(len(steps) == 1 and steps[0]["status"] == "skipped", "invalid removal")
            omitted.append(name)
        elif any(a["status"] != "skipped" for a in steps):
            active.append(name)
    require(omitted == ([] if group == "G" else [REMOVED[group]]), "wrong removal")
    require({"E", "C"} <= set(active + omitted), "required probes not attempted")
    return active


def costs(row, record):
    def tokens(item, stage):
        return normalize(dict(id=row["run"], case=row["version"], route=row["group"],
                              trial=row["trial"], stage=stage, usage=item.get("usage"),
                              status=item.get("status", "ok")))["total"]

    main = tokens(dict(usage=row.get("usage")), "answer")
    counted = [main, *(tokens(item, item["step"]) for item in row.get("extra", []))]
    calls = row.get("plugin", [])
    require(bool(calls) == ("A" in record["triggered"]), "inconsistent plugin trigger")
    plugin = []
    for call in calls:
        value = tokens(call, call["kind"])
        plugin.append(value)
        if call.get("included") is False:
            counted.append(value)
        elif call.get("included") is not True:
            counted.append(None)
    known = [n for n in counted if n is not None]
    return dict(answer_tokens=main, known_tokens=sum(known) if known else None, plugin_tokens=plugin,
                total_tokens=complete_sum(counted) if row.get("usage_complete") is True else None,
                elapsed_seconds=round(record["capture"]["seconds"] + seconds(row["answer_seconds"]), 6))


def capture(row, plan, scope, root):
    group, trial = row["group"], row["trial"]
    require(group == "G" or group in REMOVED, "unknown group")
    require(type(trial) is int and trial in (1, 2, 3), "invalid trial")
    require(row.get("scope", scope) == scope and row.get("mode", "visual") == "visual"
            and row.get("route", "G") == "G", "wrong scope, mode or route")
    base = root if trial == 1 else root / f"round{trial}"
    record = observation(dict(row, route="G", scope=scope, mode="visual"), plan,
                         base / "packs", group=group)
    record["different"] = setting_differences(row["settings"], plan["policy"])
    if record["review"]:
        ids(record["review"]["missing"])
        ids(record["review"]["errors"])
    record["triggered"] = triggers(row["attempts"], group)
    source = plan["policy"]["cut"] if scope == "clip" else plan["sha256"]
    record["capture"] = receipt(base / "out" / scope / group, record, scope, source)
    require(re.fullmatch("[0-9a-f]{64}", row["prompt_sha256"]), "missing prompt digest")
    record.update(costs(row, record))
    return record


def fingerprint(row, stage):
    # IDs are local to a capture. Keep presentation order, timestamps and image bytes.
    frames = {f["id"]: (float(f["time"]), f["sha256"]) for f in row["frames"]}
    if stage == "answer":
        events = [dict(e, evidence=[frames[i] for i in e["evidence"]]) for e in row["events"]]
        return digest([events, row["gaps"]])
    return digest([frames[i] for i in row[stage]])


def same_input_variations(rows):
    groups = {}
    for row in rows:
        if row["status"] == "recorded" and not row["different"]:
            key = (row["prompt_sha256"], fingerprint(row, "sent"))
            groups.setdefault(key, []).append(row)
    return [[r["run"] for r in group] for group in groups.values()
            if len({fingerprint(r, "answer") for r in group}) > 1]


def passes(row):
    review = row["review"]
    if not human_reviewed(review):
        return None
    return bool(not review["missing"]
                and not review["errors"] and row["windows"]
                and all(set(w["supported"]) - set(w["approximate"]) for w in row["windows"]))


def pair(g, n, component):
    # Deltas describe restoring the component, from the removal group to G.
    if any(r["status"] == "blocked" for r in (g, n)):
        return dict(component=component, trial=g["trial"], runs=[g["run"], n["run"]],
                    limits=["blocked"], triggered=component in g["triggered"])
    changed = (g["prompt_sha256"] != n["prompt_sha256"]
               or fingerprint(g, "sent") != fingerprint(n, "sent"))
    different = fingerprint(g, "answer") != fingerprint(n, "answer")
    limits = []
    triggered = component in g["triggered"]
    if not triggered:
        limits.append("not_triggered")
    if g["different"] or n["different"]:
        limits.append("incompatible")
    if any(a["status"] == "failed" and a["step"] in REMOVED.values()
           for r in (g, n) for a in r["attempts"]):
        limits.append("failed_component")
    if not changed:
        limits.append("same_input")
    passed = [passes(g), passes(n)]
    if None in passed:
        limits.append("unverified")
    delta = {}
    for key in ("missing", "errors"):
        added, fixed = None, None
        if g["review"] and n["review"] and "incompatible" not in limits:
            left, right = set(g["review"][key]), set(n["review"][key])
            added, fixed = sorted(left - right), sorted(right - left)
            if added:
                limits.append("new_" + key)
        delta["new_" + key], delta["fixed_" + key] = added, fixed
    return dict(component=component, trial=g["trial"], triggered=triggered,
                passed=passed, runs=[g["run"], n["run"]], input_changed=changed,
                read_changed=fingerprint(g, "read") != fingerprint(n, "read"),
                same_input_different_answer=not changed and different, limits=limits,
                known_tokens=[g["known_tokens"], n["known_tokens"]],
                total_tokens=[g["total_tokens"], n["total_tokens"]],
                elapsed_seconds=[g["elapsed_seconds"], n["elapsed_seconds"]], **delta)


def summarize(trials, policy):
    limits = {reason for trial in trials for reason in trial["limits"]}
    if policy.get("sample") != "holdout":
        limits.add("not_holdout")
    if len(trials) != 3:
        limits.add("incomplete")
    benefit = None
    if not limits and all(t["passed"][0] for t in trials):
        common = set.intersection(*(set(t["fixed_missing"]) for t in trials))
        if common:
            benefit = dict(fixed_missing=sorted(common))
        elif all(t["passed"][1] for t in trials):
            totals = [t["total_tokens"] for t in trials]
            if all(None not in pair and pair[0] < pair[1] for pair in totals):
                benefit = dict(saved_tokens=[n - g for g, n in totals])
    if not benefit and not limits:
        limits.add("no_consistent_gain")
    return dict(trials=trials, limits=sorted(limits), benefit=benefit)


def report(args):
    frozen, data = load(args.frozen), load(args.observations)
    plan, scope = frozen["plan"], data["scope"]
    require(frozen["digest"] == data["frozen"] == digest(plan), "different frozen plan")
    require(scope in ("clip", "full") and plan["extra_cost_limit"] == 0, "unauthorized request")
    rows, sessions, runs, logs = {}, set(), set(), set()
    for row in data["rows"]:
        record = capture(row, plan, scope, args.observations.parent)
        key = (row["trial"], row["group"])
        require(key not in rows, "duplicate trial group")
        if record["status"] != "blocked" or row.get("session"):
            require(text(row["session"]) and row["session"] not in sessions, "invalid or shared session")
            sessions.add(row["session"])
        require(text(row["run"]) and row["run"] not in runs and record["capture"]["log"] not in logs,
                "reused capture")
        runs.add(row["run"])
        logs.add(record["capture"]["log"])
        rows[key] = record
    pairs = {}
    for group, component in REMOVED.items():
        trials = [pair(rows[i, "G"], rows[i, group], component) for i in (1, 2, 3)
                  if (i, group) in rows and (i, "G") in rows]
        pairs[group] = summarize(trials, plan["policy"])
    return dict(frozen=data["frozen"], scope=scope, rows=list(rows.values()), pairs=pairs,
                same_input_variations=same_input_variations(rows.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frozen", type=local_path)
    parser.add_argument("observations", type=local_path)
    parser.add_argument("--out", type=local_path)
    args = parser.parse_args()
    try:
        save(args.out, report(args))
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
