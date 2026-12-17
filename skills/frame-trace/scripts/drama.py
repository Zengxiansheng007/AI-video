"""Check annotated scenes against the local frame and listening records."""
import argparse
import json
import sys

from evidence import check_range, load, validate
from media import local_path, verify_sources


def written(record, key):
    return isinstance(record.get(key), str) and bool(record[key].strip())


def check_claims(claims, scenes):
    marked = {key for scene in scenes for key in scene["evidence"]}
    for claim in claims:
        cited = marked.intersection(claim.get("evidence", []))
        if not cited or claim["status"] == "无法确认":
            continue
        if (claim.get("kind") in ("心理", "因果") and claim["status"] == "已确认"
                and not written(claim, "basis")):
            raise ValueError("心理或因果需有独立直接依据，否则只列推断或无法确认")


def motion_sources(run, frames):
    dense = [s["range"] for s in load(run / "coverage.json")["samples"] if s["step"] == 0]
    inherited = set()
    if (run / "reuse.json").exists():
        media, reuse, index = (load(run / (key + ".json")) for key in ("media", "reuse", "index"))
        if any(doc[k] != media[k] for doc in (reuse, index) for k in ("version", "range")):
            raise ValueError("连续帧索引与追问版本或范围不符")
        inherited = set(reuse["frames"].values())
        pts = index["pts"]
    else:
        pts = sorted({f["time"] for f in frames.values()})
    return dense, inherited, {t: i for i, t in enumerate(pts)}


def check_drama(reply, frames, run):
    scenes = [e for e in reply["events"] if "panel" in e]
    if not scenes:
        return
    check_claims(reply["claims"], scenes)
    dense = None
    for event in scenes:
        if (event["panel"] not in ("主画面", "小窗")
                or event.get("kind") not in ("画面", "动作", "持续", "字幕")
                or not written(event, "basis")):
            raise ValueError("需按主画面、小窗分别记录短剧事件类别和依据")
        if event["kind"] == "字幕" and not all(written(event, k) for k in ("text", "position")):
            raise ValueError("每条字幕须独立记录原文、位置和时间")
        if "timing" in event and event["kind"] != "持续":
            raise ValueError("只有持续事件可记录逐帧测量的时间")
        if "motif" in event and not written(event, "motif"):
            raise ValueError("重复动作需使用简短的文字标签")
        if "story" in event and not all(written(event, k) for k in ("story", "story_basis")):
            raise ValueError("故事时间需说明依据，不能只按播放顺序推定")
        times = [frames[k]["time"] for k in event["evidence"] if k in frames]
        if not times:
            raise ValueError("画中人物和动作须引用已读原帧")
        if event.get("kind") in ("动作", "持续"):
            if dense is None:
                dense, inherited, order = motion_sources(run, frames)
            from_prior = bool(inherited.intersection(event["evidence"]))
            full_rate = any(a <= times[0] <= times[-1] < b for a, b in dense)
            if (len(times) < 2 or not (from_prior or full_rate) or any(t not in order for t in times)
                    or any(order[y] != order[x] + 1 for x, y in zip(times, times[1:]))):
                raise ValueError("动作和持续须按时间引用逐帧区间内连续的已读原图")
        if event.get("kind") == "持续":
            if len(times) < 3:
                raise ValueError("持续需引用前帧、状态及改变后帧")
            before, first, last, after = times[0], times[1], times[-2], times[-1]
            event["timing"] = dict(before=before, first=first, last=last, after=after,
                                   seconds=after - first, minimum=last - first, maximum=after - before)


def check(run, answer):
    media = load(run / "media.json")
    if media["local_only"]:
        raise ValueError("仅本地，禁止返回短剧内容")
    check_range(*media["range"], [0, media["duration"]])
    verify_sources(media)
    frames = {f["id"]: f for f in load(run / "coverage.json")["frames"]}
    reply = load(answer)
    validate(reply, frames, run, media["range"])
    scenes = [e for e in reply["events"] if "panel" in e]
    if not scenes:
        raise ValueError("尚未标注短剧画面")
    playback = sorted(scenes, key=lambda e: e["start"])
    groups, spans, overlap = {}, [], []
    for i, event in enumerate(playback, 1):
        if event.get("motif"):
            groups.setdefault(event["motif"], []).append(i)
        if event.get("kind") not in ("动作", "持续"):
            continue
        times = [frames[k]["time"] for k in event["evidence"] if k in frames]
        if event["kind"] == "持续":
            times = times[1:-1]
        for j, start, end in spans:
            a, b = max(start, times[0]), min(end, times[-1])
            if a <= b:
                overlap.append({"pair": [j, i], "range": [a, b]})
        spans.append((i, times[0], times[-1]))
    verify_sources(media)
    return dict(playback=playback, overlap=overlap,
                repeated={k: v for k, v in groups.items() if len(v) >= 2})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check"])
    parser.add_argument("run")
    parser.add_argument("answer")
    args = parser.parse_args()
    try:
        result = check(local_path(args.run), local_path(args.answer))
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError) as exc:
        reason = str(exc) if type(exc) is ValueError else "档案、素材或标注不可用"
        print(json.dumps({"status": "分析受阻", "error": reason}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
