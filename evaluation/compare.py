"""Offline A-H comparison. Read only authorized local artifacts, never invoke a provider."""
import argparse
from bisect import bisect_left
from itertools import combinations
from math import floor
from pathlib import Path
import sys

from blind import digest, seconds
from evaluate import load, save
from usage import normalize

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/video-analysis/scripts"))
from media import local_path, sha256, verify_sources

ROUTES = "ABCDEFGH"
SCOPES = ("clip", "full")
SETTINGS = ("model", "reasoning", "device", "output")


def require(test, message):
    if not test:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def setting_differences(settings, policy):
    return sorted(key for key in set(SETTINGS) | settings.keys()
                  if key not in policy or key not in settings or settings[key] != policy[key])


def interval(pair, bounds):
    start, end = map(seconds, pair)
    require(bounds[0] <= start < end <= bounds[1], "range outside authorized interval")
    return [start, end]


def freeze(args):
    policy = load(args.policy)
    clip, full = (load(folder / "media.json") for folder in (args.clip, args.full))
    for media in (clip, full):
        require(media["local_only"] is False, "local-only: no comparison export")
        verify_sources(media)
    fixed = ("version", "sha256", "audio_sha256", "subtitle_sha256", "video_index",
             "streams", "audio_streams", "duration", "question", "tools")
    plan = {k: full[k] for k in fixed}
    require(text(plan["question"]) and all(clip[k] == plan[k] for k in fixed),
            "different request, source, tracks or tools")
    ranges = dict(full=[0, seconds(plan["duration"])], clip=clip["range"])
    require(ranges["full"] == full["range"] and
            interval(clip["range"], full["range"]) != full["range"], "expected clip and full")
    for key in (*SETTINGS, "order", "review"):
        require(text(policy[key]), f"missing {key}")
    require(type(policy["trial"]) is int and policy["trial"] > 0, "invalid trial")
    require(type(policy["allow_clip"]) is bool, "missing permission")
    require(all(text(policy["strategies"][key]) for key in ROUTES), "missing route strategy")
    for scope in SCOPES:
        require(policy["windows"][scope], "missing reference windows")
        for bounds in policy["windows"][scope]:
            interval(bounds, ranges[scope])
    plan.update(policy=policy, ranges=ranges, extra_cost_limit=0)
    return dict(plan=plan, digest=digest(plan))


def select(args):
    """Rebuild a route from its own detector signals and the decoded time axis."""
    media = load(args.run / "media.json")
    require(media["local_only"] is False, "local-only: no export")
    verify_sources(media)
    index = load(args.run / "index.json")
    signals = load(args.signals)
    bounds = interval(media["range"], [0, media["duration"]])
    for record in (index, signals):
        require(record["version"] == media["version"] and record["range"] == bounds,
                "different version or range")
    pts = index["pts"]
    require(pts and all(bounds[0] <= seconds(t) < bounds[1] for t in pts)
            and all(a < b for a, b in zip(pts, pts[1:])), "invalid decoded time axis")

    def locate(t):
        require(bounds[0] <= seconds(t) < bounds[1], "point outside range")
        # Allow half a microsecond of rounding in timestamps exported by FFprobe.
        i = bisect_left(pts, t - 0.0000005)
        require(i < len(pts), "no frame at or after signal")
        return i

    chosen = {0, len(pts) - 1}
    chosen.update(locate(t) for t in signals["base"])
    for t in signals["cuts"]:
        i = locate(t)
        chosen.update((max(0, i - 1), i))
    gaps, additions = [], []
    ordered = sorted(chosen)
    for left, right in zip(ordered, ordered[1:]):
        a, b = pts[left], pts[right]
        if b - a > 2:
            gaps.append([a, b])
            # Seek the first decoded frame at each whole second relative to scope.
            start = bounds[0] + floor(a - bounds[0]) + 1
            while start < b:
                i = bisect_left(pts, start)
                if left < i < right and i not in chosen:
                    chosen.add(i)
                    additions.append(pts[i])
                start = max(start + 1, bounds[0] + floor(pts[i] - bounds[0]) + 1)
    return dict(version=media["version"], range=bounds, times=[pts[i] for i in sorted(chosen)],
                gaps=gaps, additions=additions)


def packet(folder, question, bounds):
    require((folder / "index.json").resolve().parent == folder and
            (folder / "index.json").is_file(), "missing packet for range and route")
    index = load(folder / "index.json")
    require(index["range"] == bounds and index["question"] == question, "wrong packet question or range")
    frames = {}
    for f in index["frames"]:
        require(Path(f["file"]).name == f["file"], "image outside route")
        path = (folder / f["file"]).resolve()
        require(path.parent == folder and path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"),
                "image outside route")
        require(text(f["id"]) and f["id"] not in frames, "invalid frame id")
        t = seconds(f["time"])
        require(bounds[0] <= t < bounds[1] and abs(bounds[0] + seconds(f["t"]) - t) < 1e-6,
                "frame outside range or wrong original offset")
        require(sha256(path) == f["sha256"], "changed image")
        frames[f["id"]] = f
    return frames


def ids(items):
    require(isinstance(items, list) and len(items) == len(set(items)) and all(map(text, items)),
            "expected unique ids")
    return set(items)


def coverage(row, frames, windows):
    sent, read = ids(row["sent"]), ids(row["read"])
    require(sent <= frames.keys(), "unknown frame")
    require(read <= sent, "read frame not sent")
    cited = set()
    for event in row["events"]:
        refs = ids(event["evidence"])
        require(text(event["text"]) and refs and refs <= read, "unread or missing evidence")
        cited.update(refs)
    supported = None
    review = row.get("review")
    if review is not None:
        require(review["by"] in ("ai", "human") and text(review["note"])
                and isinstance(review["missing"], list), "missing review details")
        supported = ids(review["supported"])
        require(supported <= cited, "unread or uncited support")
    checks = []
    for a, b in windows:
        packed = {key for key, f in frames.items() if a <= f["time"] < b}
        checks.append(dict(range=[a, b], packed=sorted(packed), sent=sorted(packed & sent),
                           approximate=sorted(k for k in packed if frames[k].get("approx")),
                           read=sorted(packed & read), cited=sorted(packed & cited),
                           supported=None if supported is None else sorted(packed & supported)))
    return dict(windows=checks, read_unknown=sorted(sent - read), unsent=sorted(frames.keys() - sent))


def empty_matrix():
    return {scope: {route: None if (route, scope) == ("A", "full") else
                    dict(status="missing", candidates=None, read=None, visible_total=None, review=None)
                    for route in ROUTES} for scope in SCOPES}


def shared_inputs(mode, scope, rows):
    recorded = [v for v in rows.values() if v and v["status"] == "recorded"]
    for a, b in combinations(recorded, 2):
        same_engine = a["engine"] == b["engine"]
        times = {f["time"] for f in a["frames"]} & {f["time"] for f in b["frames"]}
        hashes = {f["sha256"] for f in b["frames"]}
        matched = [f["time"] for f in a["frames"] if f["sha256"] in hashes]
        if same_engine or times or matched:
            yield dict(mode=mode, scope=scope, routes=[a["route"], b["route"]],
                       same_engine=same_engine, common_times=sorted(times),
                       same_bytes_at=matched, independent_review=False)


def check_audio(row, plan, bounds):
    audio = row.get("audio")
    if row["mode"] == "visual":
        require(audio is None, "visual-only with audio")
        return
    streams = plan["audio_streams"] or plan["streams"]
    require(any(s["codec_type"] == "audio" for s in streams), "no audio track")
    require(audio and audio["sent"] and audio["heard"] and text(audio["note"]),
            "audio listening record required")
    sent = [interval(pair, bounds) for pair in audio["sent"]]
    for heard in audio["heard"]:
        start, end = interval(heard, bounds)
        require(any(a <= start < end <= b for a, b in sent), "audio not sent")


def observation(row, plan, packs, *, group=None):
    route, scope = row["route"], row["scope"]
    require(row["version"] == plan["version"], "wrong media version")
    bounds = plan["ranges"][scope]
    require(route != "A" or scope == "clip", "plugin whole video forbidden")
    calls = row.get("plugin", [])
    if calls:
        require(isinstance(calls, list), "invalid plugin log")
        require(route in ("A", "G") and plan["policy"]["allow_clip"], "plugin denied")
        for call in calls:
            require(call["kind"] in ("metadata", "analysis") and
                    interval(call["range"], bounds) != plan["ranges"]["full"], "plugin range denied")
    for attempt in row["attempts"]:
        require(text(attempt["step"]) and attempt["status"] in ("ok", "failed", "skipped"),
                "invalid attempt")
        if attempt["status"] != "ok":
            require(text(attempt["reason"]), "missing attempt reason")
    if row.get("status") == "blocked":
        require(text(row["reason"]) and not any(row.get(k) for k in ("read", "events", "review")),
                "blocked: reason required, no answer")
        return dict(row, read=None, review=None)
    require(route != "A" or any(c["kind"] == "analysis" for c in calls), "no plugin analysis")
    require(text(row["engine"]) and row["attempts"], "missing engine or attempts")
    require(isinstance(row["gaps"], list) and all(map(text, row["gaps"])), "missing gaps")
    check_audio(row, plan, bounds)
    folder = packs / scope / (group or route)
    frames = packet(folder, plan["question"], bounds)
    require(sha256(folder / "index.json") == row["packet_index_sha256"], "wrong packet digest")
    n = row["candidates"]
    require(n is None or type(n) is int and n >= len(frames), "inconsistent candidate count")
    observed = coverage(row, frames, plan["policy"]["windows"][scope])
    return dict(row, **observed, status="recorded", frames=list(frames.values()),
                review=row.get("review"))


def report(args):
    frozen, data = load(args.frozen), load(args.observations)
    plan = frozen["plan"]
    require(frozen["digest"] == data["frozen"] == digest(plan), "different frozen plan")
    policy = plan["policy"]
    result = dict(frozen=frozen["digest"], visual=empty_matrix(), audio=empty_matrix(),
                  incompatible=[], shared=[])
    runs = set()
    for row in data["rows"]:
        route, scope, mode = row["route"], row["scope"], row["mode"]
        require(route in tuple(ROUTES) and scope in SCOPES and mode in ("visual", "audio"),
                "unknown route, scope or mode")
        require(row["run"] not in runs, "duplicate run")
        runs.add(row["run"])
        record = observation(row, plan, args.packs)
        use = normalize(dict(id=row["run"], case=frozen["digest"], route=route,
                             trial=policy["trial"], stage=scope, status="ok", usage=row.get("usage")))
        record["visible_total"] = use["total"]
        different = setting_differences(row["settings"], policy)
        if different:
            result["incompatible"].append(dict(record, different=different))
        else:
            slot = result[mode][scope]
            require(slot[route]["status"] == "missing", "duplicate route")
            slot[route] = record
    for mode in ("visual", "audio"):
        for scope in SCOPES:
            result["shared"].extend(shared_inputs(mode, scope, result[mode][scope]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    prep = commands.add_parser("freeze")
    for arg in ("clip", "full", "policy"):
        prep.add_argument(arg, type=local_path)
    prep.add_argument("--out", type=local_path)
    prep.set_defaults(func=freeze)
    pick = commands.add_parser("select")
    pick.add_argument("run", type=local_path)
    pick.add_argument("signals", type=local_path)
    pick.add_argument("--out", type=local_path)
    pick.set_defaults(func=select)
    check = commands.add_parser("report")
    for arg in ("frozen", "packs", "observations"):
        check.add_argument(arg, type=local_path)
    check.add_argument("--out", type=local_path)
    check.set_defaults(func=report)
    args = parser.parse_args()
    try:
        save(args.out, args.func(args))
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
