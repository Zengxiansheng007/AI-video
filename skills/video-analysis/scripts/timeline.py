"""Local change index and evidence-backed timeline lookup, in original playback seconds."""
import argparse
from bisect import bisect_left
from fractions import Fraction
import json
import math
import re
import subprocess
import sys
import tempfile

from evidence import check_range, load, validate
from media import local_path, verify_sources

try:
    from media import input_args
except ImportError:  # Plain-video installations before the cache adapter
    from media import LOCAL

    def input_args(path):
        return [*LOCAL, "-i", local_path(path)]


def decode(run, media):
    """One decode. Compare local RGB differences, hash original pixels for exact repeats."""
    start, end = media["range"]
    filters = (f"select='gte(t,{start})*lt(t,{end})',split[raw][preview];"
               "[preview]scale='min(384,iw)':-2:flags=area,format=gbrp,"
               "tblend=all_mode=difference,format=yuv444p,signalstats,"
               "metadata=mode=print:key=lavfi.signalstats.YMAX,nullsink;[raw]null")
    command = [
        "ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-xerror", "-copyts", "-start_at_zero",
        "-ss", str(start), "-t", str(end - start), *input_args(media["source"]),
        "-map", f"0:{media['video_index']}", "-vf", filters, "-enc_time_base:v", "filter",
        "-fps_mode", "passthrough", "-f", "framehash", "-hash", "sha256", "-"]
    pts, intervals, scores = [], [], [0]
    with tempfile.TemporaryFile(dir=run) as hashes:
        with subprocess.Popen(command, stdout=hashes, stderr=subprocess.PIPE) as proc:
            for line in proc.stderr:
                match = re.match(rb"\[Parsed_metadata_\d+ @ \w+\] lavfi.signalstats.YMAX=(\d+)", line)
                if match:
                    scores.append(max(0, int(match[1]) - 16))
        if proc.returncode:
            raise ValueError("无法完成区间扫描，请核对素材和 FFmpeg 版本")
        hashes.seek(0)
        unit = previous = None
        for line in hashes:
            if line.startswith(b"#tb 0:"):
                unit = Fraction(line.split()[2].decode("ascii"))
            if line.startswith(b"#"):
                continue
            _, _, stamp, duration, _, digest = line.split(b",")
            t = float(int(stamp) * unit)
            if not start <= t < end or (pts and t <= pts[-1]):
                raise ValueError("原片时间戳越界或不递增")
            pts.append(t)
            until = min(end, float((int(stamp) + int(duration)) * unit))
            if previous == digest and intervals[-1][1] >= t:
                intervals[-1][1] = until
            else:
                intervals.append([t, until])
            previous = digest
    if len(pts) != len(scores):
        raise ValueError("变化检测与原片帧数不一致，未建立索引")
    return pts, intervals, scores


def candidates(pts, scores, start, segment):
    """Navigation only. Keep both sides of abrupt changes and segment boundaries."""
    for i, t in enumerate(pts):
        before = pts[i - 1] if i else None
        after = pts[i + 1] if i + 1 < len(pts) else None
        reasons = []
        if before is None:
            reasons.append("首帧")
        if after is None:
            reasons.append("末帧")
        if before is not None and (before - start) // segment != (t - start) // segment:
            reasons.append("分段")
        if scores[i] >= 12 and (scores[i - 1] < 12 or scores[i] >= max(scores[i - 1:i + 2])):
            reasons.append("局部变化")
        if reasons:
            yield {"time": t, "before": before, "after": after, "reasons": reasons}


def scan(run, media, args):
    if not math.isfinite(args.segment) or args.segment <= 0:
        raise ValueError("分段秒数应大于零")
    if (run / "report.md").exists() or (run / "index.json").exists():
        raise ValueError("不覆盖既有索引或已归档任务")
    start, end = media["range"]
    focus = check_range(*(args.focus or media["range"]), media["range"])
    context = [[a, b] for a, b in [(start, focus[0]), (focus[1], end)] if a < b]
    pts, intervals, scores = decode(run, media)
    choices = list(candidates(pts, scores, media["range"][0], args.segment))
    verify_sources(media)
    index = {"version": media["version"], "range": media["range"], "segment": args.segment,
             "focus": focus, "context": context, "pts": pts, "states": intervals,
             "scores": scores, "candidates": choices}
    with (run / "index.json").open("x", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, separators=(",", ":"))
    return {"range": media["range"], "focus": focus, "context": context,
            "frames": len(pts), "candidates": len(choices)}


def coverage_summary(index, ledger, frames):
    def times(keys):
        return sorted({frames[k]["time"] for k in keys if k in frames})

    summary = {name: times(ledger[name]) for name in ("sent", "read", "supported", "read_unknown")}
    summary.update(extracted=times(frames), text=ledger["text"], audio=ledger["audio"],
                   gaps=ledger["gaps"], search_only=[])
    read = summary["read"]
    cursor, end = index["range"]
    summary["unscanned"] = []
    summary["identical_states"] = []
    for a, b in index["states"]:
        if a - cursor > 1e-6:
            summary["unscanned"].append([cursor, a])
        cursor = b
        at = bisect_left(read, a)
        if at < len(read) and read[at] < b:
            if bisect_left(index["pts"], b) - bisect_left(index["pts"], a) > 1:
                summary["identical_states"].append([a, b])
        else:
            if summary["search_only"] and summary["search_only"][-1][1] == a:
                summary["search_only"][-1][1] = b
            else:
                summary["search_only"].append([a, b])
    if end - cursor > 1e-6:
        summary["unscanned"].append([cursor, end])
    return summary


def decision(media, summary, matches, checked):
    """Only the agent can attest that a visual event was looked for and disambiguated."""
    unknown = "无法确认"
    full = (checked and media["range"] == [0, media["duration"]] and
            not any(summary[k] for k in ("gaps", "search_only", "unscanned", "read_unknown")))
    hits = [min(f["time"] for f in e["frames"]) for e in matches if e["frames"]]
    if len(hits) != len(matches) or any(a["end"] > b["start"] for a, b in zip(matches, matches[1:])):
        full = False
    earliest = min(hits, default=None)
    return {"scope": "全片画面" if full else "已核实画面", "earliest_evidence": earliest,
            "first": (earliest if hits else "未出现") if full else unknown,
            "unique": ("是" if len(hits) == 1 else "否") if full else unknown,
            "never": "否" if hits else ("是" if full else unknown)}


def find(run, media, args):
    index, ledger = load(run / "index.json"), load(run / "coverage.json")
    if (index["version"], index["range"]) != (media["version"], media["range"]):
        raise ValueError("索引与本次原片版本或范围不一致")
    events = sorted(load(run / "timeline.json"), key=lambda e: e["start"])
    frames = {f["id"]: f for f in ledger["frames"]}
    pts = set(index["pts"])
    for key, frame in frames.items():
        if not (re.fullmatch(r"[\w-]+", key) and frame["time"] in pts
                and (run / f"frames/{key}.png").resolve().is_relative_to(run)):
            raise ValueError("证据编号或原片时间与本次索引不符")
    validate(ledger | {"events": events}, frames, run, media["range"])
    summary = coverage_summary(index, ledger, frames)
    matches = []
    for event in events:
        if args.text and args.text.casefold() not in json.dumps(event, ensure_ascii=False).casefold():
            continue
        tags = event.get("tags", [])
        if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
            raise ValueError("事件标签必须是非空字符串的列表")
        if args.event and args.event not in tags:
            continue
        matches.append(event | {"frames": [frames[key] for key in event["evidence"] if key in frames]})
    result = {"range": index["range"], "focus": index["focus"], "context": index["context"],
              "events": matches, "coverage": summary}
    if args.event:
        result["decision"] = decision(media, summary, matches, args.checked)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    build = commands.add_parser("scan")
    build.add_argument("run")
    build.add_argument("--segment", type=float, default=60)
    build.add_argument("--focus", type=float, nargs=2, metavar=("START", "END"))
    build.set_defaults(func=scan)
    lookup = commands.add_parser("find")
    lookup.add_argument("run")
    query = lookup.add_mutually_exclusive_group()
    query.add_argument("--text")
    query.add_argument("--event")
    lookup.add_argument("--checked", action="store_true")
    lookup.set_defaults(func=find)
    args = parser.parse_args()
    try:
        run = local_path(args.run)
        media = load(run / "media.json")
        if media["local_only"]:
            raise ValueError("仅本地，禁止向会话返回索引或内容")
        check_range(*media["range"], [0, media["duration"]])
        verify_sources(media)
        result = args.func(run, media, args)
    except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError) as exc:
        message = str(exc) if type(exc) is ValueError else "档案、素材或工具不可用"
        print(json.dumps({"status": "分析受阻", "error": message}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
