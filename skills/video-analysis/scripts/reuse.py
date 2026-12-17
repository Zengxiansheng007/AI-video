"""Prepare a scoped follow-up in a new request directory. Never reuse a prior answer."""
import argparse
from bisect import bisect_left
import json
import re
import shutil
import sys

from audio import check_note, coverage as audio_coverage, ledger as audio_ledger
from evidence import fingerprint, load, save
from media import execute, local_path, sample, sha256
from timeline import scan
from video import prepare, staging


def add_samples(work, media, frames, a, b, step):
    with staging(work) as tmp:
        taken = sample(media, tmp, a, b, step, len(frames))
        for frame in taken:
            (tmp / (frame["id"] + ".png")).rename(work / frame["path"])
    frames.extend(taken)
    return taken


def fill_points(work, media, index, frames, damaged):
    pts = index["pts"]
    if not pts:
        raise ValueError("未取得允许区间的首末画面")
    first, last = media["range"]
    targets = {pts[0]: "缺首帧", pts[-1]: "缺末帧"}
    targets.update({stamp: "原帧失效" for stamp in damaged})
    missing = []
    for stamp, reason in sorted(targets.items()):
        if any(f["time"] == stamp for f in frames):
            continue
        i = bisect_left(pts, stamp)
        a = first if i == 0 else (pts[i-1] + stamp) / 2
        b = last if i + 1 == len(pts) else (stamp + pts[i+1]) / 2
        frame, = add_samples(work, media, frames, a, b, 0)
        if frame["time"] != stamp:
            raise ValueError("原帧对时失败")
        missing.append(dict(reason=reason, time=stamp, id=frame["id"], range=[a, b], step=0))
    return missing


def cues(media):
    """Only return complete candidate cues within this request, in source seconds."""
    if not media["subtitle"]:
        return [], "未绑定外置字幕"
    try:
        output = execute(["ffmpeg", "-v", "error", "-nostdin", "-copyts", "-protocol_whitelist",
                          "file", "-format_whitelist", "srt,ass,webvtt", "-i", media["subtitle"],
                          "-map", "0:s:0", "-f", "srt", "-"]).stdout
    except ValueError:
        return [], "外置字幕不可读"

    def seconds(stamp):
        h, m, s, ms = map(int, re.split("[:,]", stamp))
        return h * 3600 + m * 60 + s + ms / 1000

    rows = []
    for cue in output.strip().split("\n\n"):
        lines = cue.split("\n")
        if len(lines) < 3 or not re.fullmatch(r"\d+:\d\d:\d\d,\d{3} --> \d+:\d\d:\d\d,\d{3}", lines[1]):
            return rows, "部分字幕格式无法核对"
        a, b = map(seconds, lines[1].split(" --> "))
        if media["range"][0] <= a < b <= media["range"][1]:
            rows.append(dict(start=a, end=b, text="\n".join(lines[2:])))
    return rows, "仅区间内完整的外置字幕候选，未核对同步"


def listening(work, media, previous):
    data = audio_ledger(work, media)
    if previous:
        history = audio_ledger(previous, media)
        for item in history["items"]:
            clip = history["clips"][item["clip"]]
            if item["status"] == "听不清" or not clip.get("listener") or clip["pending"]:
                continue
            check_note(item, clip, media["range"])
            data["items"].append(item)
            saved = data["clips"][item["clip"]] = {k: v for k, v in clip.items() if k != "asr"}
            saved["inherited"] = True
    if data["items"]:
        data["status"] = "、".join(sorted({item["status"] for item in data["items"]}))
        save(work / "transcript.json", data)
    return data["items"], audio_coverage(data, media["range"], set())["unheard"]


def previous_request(media, args):
    previous = local_path(args.previous)
    if (not previous.is_relative_to(local_path(args.archive))
            or not re.fullmatch("[0-9a-f]{16}", previous.name)
            or not (previous / "report.md").is_file()):
        raise ValueError("请选择分析库内已归档的任务")
    for name in ("media", "index", "coverage", "timeline", "transcript", "fingerprint"):
        path = previous / (name + ".json")
        if path.resolve() != path:
            raise ValueError("档案文件不可重定向")
    old = load(previous / "media.json")
    if old["local_only"] or old["source"] != media["source"]:
        raise ValueError("旧档案仅本地可读或素材不符")
    bounded = any(v is not None for v in (args.start, args.end, args.last))
    if args.full and bounded:
        raise ValueError("整片与限定范围冲突")
    if not bounded and not args.full and old["range"] != [0, old["duration"]]:
        raise ValueError("旧授权仅局部，请明确本次范围或授权整片")
    changed = [label for label, key in (("原片", "sha256"), ("外置音轨", "audio_sha256"),
                                        ("外置字幕", "subtitle_sha256"))
               if old[key] != media[key]]
    if not changed and any(old[k] != media[k] for k in (
            "version", "video_index", "duration", "streams", "format", "audio_streams")):
        changed.append("轨道或时间基准")
    if not changed and (not (previous / "fingerprint.json").is_file()
                        or load(previous / "fingerprint.json") != fingerprint(previous)):
        changed.append("缺少可信档案")
    return previous, old, changed


def recover(work, media, previous, pts):
    start, end = media["range"]
    ledger = load(previous / "coverage.json")
    read = set(ledger["read"])
    frames, remap, damaged = [], {}, set()
    for frame in ledger["frames"]:
        key = frame["id"]
        if not start <= frame["time"] < end or frame["time"] not in pts:
            continue
        if key not in read or not re.fullmatch(r"(?:[a-f0-9]{16}-)?f\d+", key):
            continue
        src = previous / "frames" / (key + ".png")
        if src.resolve() != src or not src.is_file() or sha256(src) != frame["sha256"]:
            damaged.add(frame["time"])
            continue
        new = f"{media['follow_up_id']}-f{len(frames)+1:06}"
        remap[key] = new
        path = f"frames/{new}.png"
        shutil.copyfile(src, work / path)
        frames.append(dict(frame, id=new, path=path))
    return frames, remap, damaged


def collect(work, media, args):
    previous, old, changed = previous_request(media, args)
    reuse_index = not changed and media["range"] == old["range"] and (previous / "index.json").is_file()
    if reuse_index:
        shutil.copyfile(previous / "index.json", work / "index.json")
    else:
        scan(work, media, argparse.Namespace(segment=60, focus=None))
    index = load(work / "index.json")
    if index["range"] != media["range"] or index["version"] != media["version"]:
        raise ValueError("索引与授权版本或范围不符")
    pts = set(index["pts"])
    start, end = media["range"]
    frames, remap, damaged = ([], {}, set()) if changed else recover(work, media, previous, pts)
    left, right = old["range"]
    # A note's prose can mention events outside its timestamps. On a narrower request
    # only copy allowed pixels, never free text from the wider task.
    history = previous if not changed and start <= left and end >= right else None
    audio, listen = listening(work, media, history) if args.listen else ([], [])
    keys = remap | {item["id"]: item["id"] for item in audio}
    events = [dict(event, evidence=[keys[k] for k in event["evidence"]])
              for event in (load(previous / "timeline.json") if history else [])
              if start <= event["start"] < event["end"] <= end
              and all(k in keys for k in event["evidence"])]
    missing = []
    expansion = [[a, b] for a, b in ((start, min(end, left)), (max(start, right), end)) if a < b]
    for a, b in ([media["range"]] if changed else expansion):
        if not any(a <= stamp < b for stamp in pts):
            continue
        add_samples(work, media, frames, a, b, 1)
        reason = "、".join(changed) + "，重新取证" if changed else "新增范围"
        missing.append(dict(reason=reason, range=[a, b], step=1))
    missing.extend(fill_points(work, media, index, frames, damaged))
    lines, status = cues(media)
    save(work / "reuse.json", dict(session=args.session, previous=previous.name,
                                   cues=lines, subtitle_status=status,
                                   range=media["range"], version=media["version"], reuse_index=reuse_index,
                                   changed=changed, expansion=expansion, audio=audio, listen=listen,
                                   frames=remap, events=events, recheck=missing))
    return frames, missing


def summary(run, media, coverage):
    data = load(run / "reuse.json")
    if data["range"] != media["range"] or data["version"] != media["version"]:
        raise ValueError("追问范围或版本已变更")
    prior = set(data["frames"].values())
    read = set(coverage["read"])
    audio = coverage["audio"]
    history = audio["inherited"]
    inherited = history["read"]
    newly_heard = audio["read"]
    if data["listen"] and not newly_heard and coverage["status"] == "完整通过":
        raise ValueError("追加原声问题尚未核听，不可沿用旧答案")
    if coverage["status"] == "完整通过":
        for a, b in data["expansion"]:
            if (data["listen"] or audio["supported"]) and any(
                    a < end and start < b for start, end in audio["unverified"]):
                raise ValueError("新增范围原声未听完或听不清，须补听或保留未知")
            if read and not any(a <= f["time"] < b and f["id"] in read for f in coverage["frames"]):
                raise ValueError("新增范围没有已读原帧，不可沿用局部结论")
    coverage["reuse"] = dict(session=data["session"], reread=sorted(read & prior),
                             prior_audio=sorted(inherited), newly_heard=sorted(newly_heard),
                             newly_read=sorted(read - prior), usage_delta=coverage["usage"])
    label = "连续追问" if data["session"] == "continued" else "新会话"
    return [f"[{label}](reuse.json)　复用已读原帧 {len(prior)} 张，本次重读 {len(prior & read)} 张。"
            f"新提取 {len(coverage['frames']) - len(prior)} 张，新读 {len(read - prior)} 张。"
            f"新增范围 {data['expansion']}。历史原声提取 {len(history['extracted'])} 段，"
            f"提交 {len(history['sent'])} 段，沿用核听 {len(inherited)} 条。"
            f"本次原声提取 {len(audio['extracted'])} 段，提交 {len(audio['sent'])} 段，"
            f"新核听 {len(newly_heard)} 条，读取未知 {len(audio['read_unknown'])} 段。"
            "本次可见用量单列，未累加历史用量。"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous")
    parser.add_argument("video")
    parser.add_argument("--archive", required=True)
    parser.add_argument("--question", required=True)
    parser.add_argument("--session", choices=("continued", "fresh"), required=True)
    parser.add_argument("--audio")
    parser.add_argument("--subtitle")
    parser.add_argument("--start", type=float)
    parser.add_argument("--end", type=float)
    parser.add_argument("--last", type=float)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--local-only", action="store_true")
    parser.add_argument("--listen", action="store_true")
    args = parser.parse_args()
    if args.local_only:
        raise ValueError("仅本地，禁止向会话提交档案或原片")
    return prepare(args, collect=lambda work, media: collect(work, media, args))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError) as exc:
        reason = str(exc) if type(exc) is ValueError else "原件、档案或本机工具不可用"
        print(json.dumps({"status": "分析受阻", "error": reason}, ensure_ascii=False))
        sys.exit(2)
