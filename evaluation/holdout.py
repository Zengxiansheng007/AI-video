"""Audit frozen whole-video trials from private offline records. No media or provider access."""
import argparse
from collections import Counter
import re
import sys

from blind import freeze, seconds, verify
from compare import SETTINGS, ids, interval, require, text
from evaluate import load, save
from grading import paper, score
from media import local_path, sha256
from usage import complete_sum, summarize

REQUEST = "$video-analysis 请分析整片，给出完整时间线、依据、覆盖与缺口。"
CATEGORIES = ("comic", "drama", "tutorial")
STAGES = ("full", "follow")
SIDE_TASKS = ("clip", "version", "reuse")
SOUNDS = {"dialogue", "tone", "pause", "effect", "conflict", "subtitle_shift"}
SPECIFIC = {"comic_changes": "comic", "inset_text": "drama", "unsampled": "tutorial"}


def prepare(rules):
    c = rules["conditions"]
    require(rules["request"] == REQUEST and text(c["follow"]), "expected unprompted whole-video request")
    require(c["category"] in CATEGORIES and c["difficulty"] in ("normal", "hard")
            and c["sample"] in ("holdout", "regression"), "unknown sample")
    require(re.fullmatch("[a-f0-9]{64}", c["sha256"]) and seconds(c["duration"]) > 0
            and all(text(c[k]) for k in ("version", "audio", "subtitles")), "missing source or tracks")
    require(all(text(c["settings"][k]) for k in SETTINGS)
            and type(c["allow_clip"]) is bool, "missing settings or permission")
    routes = list(c["strategies"])
    require(set(routes) <= set("BCDEFGH") and all(map(text, c["strategies"].values())),
            "invalid strategy or whole plugin denied")
    c["order"] = [routes, routes[::-1], routes]
    for rule in rules["questions"].values():
        tags = ids(rule["tags"])
        require(not tags & SOUNDS or "audio" in tags, "sound event requires audio")
        require("boundary" not in tags or len(rule["windows"]) > 1, "need windows on each side")
        require(all(SPECIFIC.get(tag, c["category"]) == c["category"] for tag in tags),
                "event tag for different category")
        for window in rule["windows"]:
            interval(window, [0, c["duration"]])
    require({q["stage"] for q in rules["questions"].values()} == set(STAGES),
            "missing full or follow reference")
    return freeze(rules)


def spans(intervals, end):
    frontier = 0
    for start, stop in sorted(intervals):
        if start > frontier:
            break
        frontier = max(frontier, stop)
    return frontier >= end


def check_plugins(c, rows):
    calls, intervals = {}, []
    for r in rows:
        if r["stage"] == "plugin":
            require(c["allow_clip"] and r["route"] == "G" and r["kind"] in ("metadata", "analysis"),
                    "plugin denied")
            intervals.append(interval(r["range"], [0, c["duration"]]))
            calls.setdefault(r.get("included_in", r.get("charge_to")), set()).add(r["id"])
    require(not spans(intervals, c["duration"]), "whole plugin denied, including split requests")
    missing = set()
    for r in rows:
        if r["stage"] in (*STAGES, *SIDE_TASKS):
            if r.get("plugin"):
                require(c["allow_clip"] and r["route"] == "G", "plugin denied")
            if r.get("plugin") is None or ids(r["plugin"]) != calls.pop(r["id"], set()):
                missing.add(r["id"])
    require(not calls, "plugin must reference its task")
    return missing


def billing_gaps(row, rows, duplicate_meters):
    if "included_in" in row:
        return []
    missing = []
    if row.get("basis") != "increment" or row.get("meter") in duplicate_meters:
        missing.append("meter_basis")
    if not text(row.get("meter")) or not text(row.get("maintenance")) or row.get("complete") is not True:
        missing.append("incomplete_log")
    if row["stage"] not in STAGES:
        return missing
    billing = row.get("billing") or {}
    for key in ("context", "tools", "text", "images", "audio", "video", "output", "reasoning"):
        if billing.get(key) not in ("included", "none"):
            missing.append(key)
    for key in ("review", "extra", "plugin"):
        separate = any(r["stage"] == key and r.get("charge_to") == row["id"] for r in rows)
        included = any(r["stage"] == key and r.get("included_in") == row["id"] for r in rows)
        if separate:
            valid = billing.get(key) == "separate"
        elif included:
            valid = billing.get(key) == "included"
        else:
            valid = billing.get(key) in (("none",) if key == "plugin" else ("none", "included"))
        if not valid:
            missing.append(key)
    return missing


def account(rows, frozen, duplicates):
    if not rows:
        return {}, {}, {}
    c = frozen["rubric"]["conditions"]
    for row in rows:
        require(row["route"] in c["strategies"] and row["trial"] in (1, 2, 3)
                and row.setdefault("case", frozen["digest"]) == frozen["digest"], "unexpected trial")
        stage = row["stage"]
        linked = "charge_to" in row or "included_in" in row
        require(stage in (*STAGES, *SIDE_TASKS, "plugin", "review", "extra")
                and linked == (stage in ("plugin", "review", "extra")), "invalid step or allocation")
        if row.get("cost") is not None:
            require(seconds(row["cost"]) == 0, "extra charges forbidden")
        if row.get("seconds") is not None:
            seconds(row["seconds"])
    incomplete = check_plugins(c, rows)
    accounting = summarize(rows)
    by_id = {r["id"]: r for r in accounting["attempts"]}
    cycles = {}
    for cycle in accounting["cycles"]:
        billed = [by_id[key] for key in cycle["attempt_ids"]]
        for field in ("seconds", "cost"):
            cycle[field] = complete_sum(r.get(field) for r in billed)
        cycle["plugin_unaccounted"] = bool(incomplete.intersection(cycle["attempt_ids"]))
        first, follow = by_id[cycle["first_id"]], by_id[cycle["follow_id"]]
        cycle["continuous"] = text(first.get("session")) and first["session"] == follow.get("session")
        cycle["billing_gaps"] = {r["id"]: missing for r in billed
                                 if (missing := billing_gaps(r, rows, duplicates["meter"]))}
        cycle["measured"] = (not cycle["plugin_unaccounted"] and not cycle["billing_gaps"]
                             and cycle["total"] is not None and cycle["seconds"] is not None
                             and cycle["cost"] is not None)
        cycles[cycle["route"], cycle["trial"]] = cycle
    stats = {g["route"]: {k: g[k] for k in ("median", "minimum", "maximum")}
             for g in accounting["groups"] if g["n"] == 3 and all(
                 cycles[g["route"], i]["measured"] and cycles[g["route"], i]["continuous"]
                 for i in (1, 2, 3))}
    return accounting, cycles, stats


def grades(args, frozen, cycles, rows):
    if not (args.answers or args.reviews or args.key):
        return {}
    require(args.answers and args.reviews and args.key, "provide anonymous answers, key and reviews")
    packet, mapping, reviews = map(load, (args.answers, args.key, args.reviews))
    require(packet["forms"].keys() == mapping.keys()
            and len(set(mapping.values())) == len(mapping), "invalid anonymous key")
    papers = score(frozen, packet, reviews)["papers"]
    follow_ids = {cycle["first_id"]: cycle["follow_id"] for cycle in cycles.values()}
    result = {}
    questions = frozen["rubric"]["questions"]
    for uid, first in mapping.items():
        require(first in follow_ids, "no matching cycle")
        answers = {}
        by_stage = {}
        for stage, key in zip(STAGES, (first, follow_ids[first])):
            excerpts = rows[key]["answers"]
            rubric = {k: q for k, q in questions.items() if q["stage"] == stage}
            require(excerpts.keys() <= rubric.keys(), "answer at wrong stage")
            answers.update(excerpts)
            opinions = {k: reviews[uid][k] for k in rubric}
            grade = paper(rubric, excerpts, opinions)
            by_stage[stage] = {k: grade[k] for k in ("recall", "exact", "errors", "all_correct")}
        require(packet["forms"][uid] == answers, "anonymous answer does not match original extracts")
        result[first] = dict(papers[uid], stages=by_stage, anonymous=uid)
    return result


def isolation(c, rows):
    """Validate chronology and freshness independently of answer correctness."""
    order = [(trial, route, stage) for trial, routes in enumerate(c["order"], 1)
             for route in routes for stage in STAGES]
    observed = [(r["trial"], r["route"], r["stage"]) for r in rows
                if r["stage"] in STAGES and r["status"] == "ok"]
    limits = [] if observed == [slot for slot in order if slot in observed] else ["out_of_order"]
    duplicates = {}
    for key in ("session", "capture", "archive", "log", "meter"):
        values = Counter(r.get(key) for r in rows if "included_in" not in r and
                         (key in ("meter", "log") or r["stage"] in ("full", *SIDE_TASKS)))
        duplicates[key] = {v for v, count in values.items() if count > 1 and text(v)}
    return limits, duplicates


def logged(root, row):
    """Check the sealed turn extract before trusting the later custodian ledger."""
    key = row.get("log")
    if not text(key) or not re.fullmatch("[a-f0-9]{64}", key):
        return False
    folder = root / "logs"
    path = (folder / (key + ".json")).resolve()
    if path.parent != folder or not path.is_file() or sha256(path) != key:
        return False
    trace = load(path)
    fields = ("id", "session", "request", "version", "sha256", "range", "settings", "strategy",
              "archive", "capture", "cold", "coverage", "meter", "usage", "answers",
              "audio", "subtitles", "isolated", "gaps")
    return all(k in trace and trace[k] == row.get(k) for k in fields) and all(
        trace.get(k) == row.get(k) for k in ("sent", "heard", "listen"))


def inspect_pair(c, first, follow, duplicates, root):
    gaps = set()
    if first.get("cold") is not True:
        gaps.add("not_cold")
    for key in ("session", "capture", "archive"):
        if not text(first.get(key)) or first[key] != follow.get(key):
            gaps.add("not_continuous")
        if first.get(key) in duplicates[key]:
            gaps.add("reused_" + key)
    for row, request in ((first, REQUEST), (follow, c["follow"])):
        if row.get("isolated") is not True:
            gaps.add("not_isolated")
        if row.get("request") != request:
            gaps.add("different_request")
        if row.get("range") != [0, c["duration"]]:
            gaps.add("not_whole")
        if (any(row.get(k) != c[k] for k in ("version", "sha256", "audio", "subtitles", "settings"))
                or row.get("strategy") != c["strategies"][row["route"]]):
            gaps.add("different_setup")
        if not logged(root, row):
            gaps.add("missing_proof")
        coverage = row.get("coverage")
        if not isinstance(coverage, list) or not spans(
                [interval(v, [0, c["duration"]]) for v in coverage], c["duration"]) or row.get("gaps") != []:
            gaps.add("coverage_gap")
        for key in ("log", "meter"):
            if row.get(key) in duplicates[key]:
                gaps.add("reused_" + key)
    return sorted(gaps)


def audio_gaps(rules, first, follow, grade):
    c = rules["conditions"]
    bounds = [0, c["duration"]]
    events = {k: q for k, q in rules["questions"].items() if "audio" in q["tags"]}
    if c["audio"] == "none":
        return ["no_audio_track"] if events or any(r.get("heard") for r in (first, follow)) else []
    if (c.get("allow_audio") is not True or c.get("audio_comparable") is not True
            or not any(q["stage"] == "full" for q in events.values())):
        return ["no_comparable_original"]
    missing = []
    for key, rule in events.items():
        row = first if rule["stage"] == "full" else follow
        sent = [interval(pair, bounds) for pair in row.get("sent", [])]
        heard = [interval(pair, bounds) for pair in row.get("heard", [])]
        review = grade["questions"][key]["review"] if grade else {}
        if (row.get("listen") != "original" or review.get("heard_original") is not True
                or any(not any(x <= a < b <= y for x, y in sent) for a, b in heard)
                or not all(any(a <= t < b and start <= t < end
                               for t in review.get("direct", []) for a, b in heard)
                           for start, end in rule["windows"])):
            missing.append("unheard:" + key)
    return missing


def report(args, frozen):
    rules = verify(frozen)
    c = rules["conditions"]
    ledger = load(args.ledger)
    require(ledger["frozen"] == frozen["digest"] == prepare(rules)["digest"], "different frozen plan")
    limits, duplicates = isolation(c, ledger["attempts"])
    if not c["strategies"]:
        limits.append("no_candidate")
    elif not text(c.get("screening")):
        limits.append("missing_screening")
    if c["sample"] != "holdout" or c.get("exposed") is not False or c.get("tuned") is not False:
        limits.append("regression_only")
    if (not text(c.get("reference")) or c.get("independent") is not True
            or c.get("exhaustive") is not True or not any(
                fact["kind"] != "unknown" for q in rules["questions"].values()
                if q["stage"] == "full" for fact in q["facts"].values())):
        limits.append("missing_reference")
    if ledger.get("independent_review") is not True:
        limits.append("not_independent")
    accounting, cycles, stats = account(ledger["attempts"], frozen, duplicates)
    side = {k: accounting.get("stages", {}).get(k) for k in SIDE_TASKS}
    rows = {r["id"]: r for r in ledger["attempts"]}
    papers = grades(args, frozen, cycles, rows)
    routes = {}
    for route in c["strategies"]:
        rounds = []
        for i in (1, 2, 3):
            visible = cycles.get((route, i))
            grade = papers.get(visible["first_id"]) if visible else None
            missing = []
            if not visible:
                missing.append("missing_cycle")
            elif not grade:
                missing.append("missing_review")
            elif not grade["human_reviewed"]:
                missing.append("human_review")
            elif not grade["all_correct"]:
                missing.append("event_error")
            if visible:
                first, follow = rows[visible["first_id"]], rows[visible["follow_id"]]
                missing.extend(inspect_pair(c, first, follow, duplicates, args.ledger.parent))
                missing.extend(audio_gaps(rules, first, follow, grade))
            if visible and not visible["measured"]:
                missing.append("unknown_cost")
                if visible["plugin_unaccounted"]:
                    missing.append("plugin_unaccounted")
            rounds.append(dict(trial=i, visible=visible, grade=grade, limits=missing))
        status = "failed" if any("event_error" in r["limits"] for r in rounds) else "unverified"
        if not limits and all(not r["limits"] for r in rounds):
            status = "passed"
        routes[route] = dict(status=status, rounds=rounds, cycle_stats=stats.get(route))
    qualified = [route for route, result in routes.items() if result["status"] == "passed"]
    tags = {tag for q in rules["questions"].values() if q["stage"] == "full" for tag in q["tags"]}
    return dict(accounting=accounting, side_tasks=side, frozen=frozen["digest"], sha256=c["sha256"],
                category=c["category"], sample=c["sample"], tags=sorted(tags),
                difficulty=c["difficulty"], version=c["version"], plugin_full=None,
                reasons=ledger.get("reasons", []), limits=limits, routes=routes, qualified=qualified,
                retest=None if qualified else "修复失败项，补齐独立参照与授权后，用未曝光新片重新冻结，三轮盲答、实听、匿名真人复核并计量。")


def inventory(paths):
    """List documentary gaps, without pooling accuracy across types or routes."""
    sources = {}
    samples = {category: set() for category in CATEGORIES}
    unverified = SOUNDS | set(SPECIFIC) | {"boundary"}
    trials = []
    for path in paths:
        result = load(path)
        category, difficulty = result["category"], result["difficulty"]
        source = result["sha256"]
        require(sources.setdefault(source, (category, difficulty)) == (category, difficulty),
                "conflicting labels for same source")
        limits = result["limits"]
        if "missing_reference" not in limits:
            samples[category].add(difficulty)
            if result["sample"] == "holdout" and "regression_only" not in limits:
                samples[category].add("holdout")
        if not limits and result["qualified"]:
            unverified.difference_update(result["tags"])
        trials.append({k: result[k] for k in ("frozen", "category", "difficulty", "sample",
                                              "tags", "qualified", "limits", "reasons")})
    missing = {k: [v for v in ("normal", "hard", "holdout") if v not in found]
               for k, found in samples.items()}
    return dict(missing_samples=missing, unverified=sorted(unverified), trials=trials)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    index = commands.add_parser("inventory")
    index.add_argument("reports", nargs="*", type=local_path)
    index.add_argument("--out", type=local_path)
    for name in ("freeze", "request", "report"):
        cmd = commands.add_parser(name)
        cmd.add_argument("source", type=local_path)
        cmd.add_argument("--out", type=local_path)
        if name == "report":
            cmd.add_argument("ledger", type=local_path)
            for arg in ("--answers", "--key", "--reviews"):
                cmd.add_argument(arg, type=local_path)
        if name == "request":
            cmd.add_argument("--follow", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "inventory":
            return save(args.out, inventory(args.reports))
        source = load(args.source)
        if args.command == "freeze":
            result = prepare(source)
        elif args.command == "report":
            result = report(args, source)
        else:
            rules = verify(source)
            require(prepare(rules)["digest"] == source["digest"], "different frozen plan")
            result = dict(request=rules["conditions"]["follow"] if args.follow else rules["request"])
        save(args.out, result)
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
