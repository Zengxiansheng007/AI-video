"""Visible tokens only. Pair before computing descriptive statistics."""
from collections import defaultdict
from statistics import median


FIELDS = ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens",
          "cache_write_input_tokens")
SIDE_TASKS = ("clip", "version", "reuse")


def complete_sum(values):
    values = list(values)
    return sum(values) if values and None not in values else None


def aggregate(rows):
    metrics = {key: complete_sum(r["usage"].get(key) for r in rows) for key in FIELDS}
    known = [r["total"] for r in rows if r["total"] is not None]
    return dict(metrics, n=len(rows), failed=sum(r["status"] == "failed" for r in rows),
                total=complete_sum(r["total"] for r in rows),
                known_total=sum(known) if known else None)


def normalize(row):
    uid = row["id"]
    if not all(isinstance(row[k], str) and row[k].strip() for k in ("id", "case", "route", "stage")):
        raise ValueError(f"{uid}: empty identifier")
    if type(row["trial"]) is not int or row["trial"] < 1 or row["status"] not in {"ok", "failed"}:
        raise ValueError(f"{uid}: invalid trial/status")
    u = {} if row.get("usage") is None else row["usage"]
    for field in FIELDS:
        n = u.get(field)
        if n is not None and (type(n) is not int or n < 0):
            raise ValueError(f"{uid}: invalid {field}")
    for part, whole in (("cached_input_tokens", "input_tokens"),
                        ("reasoning_output_tokens", "output_tokens")):
        if u.get(part) is not None and u.get(whole) is not None and u[part] > u[whole]:
            raise ValueError(f"{uid}: invalid {part}")
    total = complete_sum([u.get("input_tokens"), u.get("output_tokens")])
    return dict(row, usage=dict(u), total=total)


def cycle_key(row):
    return row["case"], row["route"], row["trial"]


def linked(row, field, by_id):
    parent = by_id.get(row[field])
    if (not parent or "included_in" in parent or cycle_key(parent) != cycle_key(row)):
        raise ValueError(f"{row['id']}: invalid {field}")
    return parent


def summarize(rows, *, unmeasured=()):
    if not rows:
        raise ValueError("missing attempts")
    rows = [normalize(row) for row in rows]
    by_id = {}
    for row in rows:
        if row["id"] in by_id:
            raise ValueError(f"duplicate attempt {row['id']}")
        by_id[row["id"]] = row

    counted, stages, pairs = [], defaultdict(list), defaultdict(list)
    side = defaultdict(list)
    for row in rows:
        if "included_in" in row:
            linked(row, "included_in", by_id)
            if "charge_to" in row:
                raise ValueError(f"{row['id']}: ambiguous accounting")
            continue
        if row["id"] in unmeasured or row.get("basis", "increment") != "increment":
            # Keep the source reading on the attempt. No part of it is an additive delta.
            row["total"] = None
            row = dict(row, usage={})
        counted.append(row)
        stages[row["stage"]].append(row)
        parent = row
        if "charge_to" in row:
            parent = linked(row, "charge_to", by_id)
            if (parent["stage"] not in ("full", "follow", *SIDE_TASKS)
                    or row["stage"] in ("full", "follow", *SIDE_TASKS)):
                raise ValueError(f"{row['id']}: invalid charge_to")
        if parent["stage"] in SIDE_TASKS:
            side[parent["stage"]].append(row)
        elif parent["stage"] in {"full", "follow"}:
            pairs[cycle_key(row)].append(row)

    cycles, groups, unpaired = [], [], []
    values = defaultdict(list)
    for (case, route, trial), attempts in sorted(pairs.items()):
        successful = [r for r in attempts if r["status"] == "ok" and "charge_to" not in r]
        matched = {r["stage"]: r["id"] for r in successful}
        if len(matched) != len(successful):
            raise ValueError(f"ambiguous pair {case}, {route}, {trial}")
        if len(matched) < 2:
            unpaired.extend(r["id"] for r in attempts)
            continue
        costs = defaultdict(list)
        for r in attempts:
            parent = by_id[r.get("charge_to", r["id"])]
            costs[parent["stage"]].append(r["total"])
        first, follow = complete_sum(costs["full"]), complete_sum(costs["follow"])
        total = complete_sum([first, follow])
        values[case, route].append(total)
        cycles.append(dict(case=case, route=route, trial=trial, first=first, follow=follow,
                           total=total,
                           first_id=matched["full"], follow_id=matched["follow"],
                           attempt_ids=[r["id"] for r in attempts]))
    for (case, route), totals in values.items():
        stats = {k: f(totals) if None not in totals else None
                 for k, f in (("median", median), ("minimum", min), ("maximum", max))}
        groups.append(dict(case=case, route=route, n=len(totals), **stats))
    side_tasks = {k: dict(aggregate(v), attempt_ids=[r["id"] for r in v]) for k, v in side.items()}
    return dict(usage=aggregate(counted), cycles=cycles, groups=groups, attempts=rows,
                side_tasks=side_tasks,
                stages={k: aggregate(v) for k, v in stages.items()}, unpaired=unpaired,
                unknown_ids=[r["id"] for r in counted if r["total"] is None])
