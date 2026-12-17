"""One bounded recheck at a time. Semantic judgments come from the reviewing agent."""
import argparse
import json
import re
import sys
import uuid

import audio
from evidence import check_range, load, quoted, save
from media import execute, input_args, local_path, probe, sha256, verify_sources


def frame_in(run, key, allowed):
    frame = next((f for f in load(run / "coverage.json")["frames"] if f["id"] == key), None)
    if not frame or not allowed[0] <= frame["time"] < allowed[1]:
        raise ValueError("原帧不在本问题范围内")
    path = run / "frames" / f"{key}.png"
    if (not re.fullmatch(r"[a-zA-Z0-9_-]+", key) or path.resolve() != path
            or frame["path"] != f"frames/{key}.png" or sha256(path) != frame["sha256"]):
        raise ValueError("原帧版本或路径有变")
    return frame, path


def reserve(gap, **attempt):
    if any(all(item.get(k) == v for k, v in attempt.items()) for item in gap["attempts"]):
        raise ValueError("本问题已做过相同尝试")
    attempt["extra_cost_cny"] = 0
    gap.update(status="补看中", pending=attempt)
    return attempt


def start(run, args, gap, media):
    if args.method in ("burst", "listen", "transcribe"):
        if args.frame or args.box:
            raise ValueError("按时间补看不接收帧号和像素框")
        bounds = check_range(args.start, args.end, gap["range"])
        attempt = reserve(gap, method=args.method, range=bounds)
        if args.method == "burst":
            from video import extract
            args.step = 0
            result = extract(args)
            attempt["frames"] = result["frames"]
            return result
        result = audio.extract(run, media, bounds)
        attempt["audio_id"] = result["id"]
        return result
    if args.start is not None or args.end is not None or (args.box and args.method != "crop"):
        raise ValueError("按帧号取图，仅裁剪接收像素框")
    frame, path = frame_in(run, args.frame, gap["range"])
    if args.method == "crop":
        if not args.box or min(args.box) < 0 or min(args.box[2:]) < 1:
            raise ValueError("需要图内的像素框 x y w h")
        x, y, w, h = args.box
        # FFmpeg would silently shift an out-of-bounds rectangle.
        with path.open("rb") as file:
            header = file.read(24)
        if x + w > int.from_bytes(header[16:20], "big") or y + h > int.from_bytes(header[20:24], "big"):
            raise ValueError("裁剪范围超出原图")
    attempt = reserve(gap, method=args.method, time=frame["time"], box=args.box)
    attempt.update(frame=frame["id"], range=gap["range"])
    result = {}
    if args.method == "crop":
        crop = run / f"crop-{uuid.uuid4().hex}.png"
        execute(["ffmpeg", "-v", "error", "-nostdin", "-n", "-protocol_whitelist", "file",
                 "-f", "png_pipe", "-i", path, "-vf", f"crop={w}:{h}:{x}:{y},scale=iw*2:ih*2", crop])
        attempt.update(box=args.box, crop=crop.name)
        result["crop"] = str(crop)
    else:
        result["frame"] = str(path)
    return result


def cut(run, args, gap, media):
    start, end = check_range(args.start, args.end, gap["range"])
    if not args.allow_video or end - start >= media["duration"]:
        raise ValueError("需单独获准的必要裁片，不可外发整片")
    attempt = reserve(gap, method="video", range=[start, end], audio=args.with_audio)
    clip = run / f"clip-{uuid.uuid4().hex}.mp4"
    seek = ["-ss", str(start), "-t", str(end - start)]
    inputs = [*seek, *input_args(media["source"])]
    audio = ["-an"]
    if args.with_audio:
        if media.get("audio"):
            inputs.extend([*seek, *input_args(media["audio"])])
        audio = ["-map", "1:a:0" if media.get("audio") else "0:a:0", "-af",
                 f"atrim=start={start}:end={end}", "-c:a", "aac"]
    try:
        execute(["ffmpeg", "-v", "error", "-nostdin", "-n", "-xerror", "-copyts", "-start_at_zero",
                 *inputs, "-map", f"0:{int(media['video_index'])}", "-map_chapters", "-1",
                 "-map_metadata", "-1", "-map_metadata:s", "-1", "-vf",
                 f"select='gte(t,{start})*lt(t,{end})',pad=ceil(iw/2)*2:ceil(ih/2)*2",
                 "-ss", str(start), "-enc_time_base:v", "1:1000000",
                 "-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p", *audio, clip])
        info = probe(clip)
        kinds = [s["codec_type"] for s in info["streams"]]
        if kinds != (["video", "audio"] if args.with_audio else ["video"]):
            raise ValueError("未取得指定范围的有效裁片")
        verify_sources(media)
        attempt.update(clip=clip.name, sha256=sha256(clip), offset_seconds=start)
        return {"clip": str(clip), "offset_seconds": start}
    except Exception:
        clip.unlink(missing_ok=True)
        raise


def cleanup(run, attempt):
    name = attempt["clip"]
    if not re.fullmatch(r"clip-[a-f0-9]{32}\.mp4", name):
        raise ValueError("临时文件名异常")
    clip = run / name
    if clip.exists():
        if clip.resolve() != clip or sha256(clip) != attempt["sha256"]:
            raise ValueError("临时裁片已变更，停止处理")
        clip.unlink()


def close_sound(run, attempt, reason, gain=False, solved=False):
    media = load(run / "media.json")
    data = audio.ledger(run, media)
    key = attempt["audio_id"]
    clip = data["clips"][key]
    notes = [item for item in data["items"] if item["clip"] == key]
    if gain and not notes and (attempt["method"] == "listen" or not clip.get("asr") or solved):
        raise ValueError("缺少本次核听依据，转写仅可辅助定位")
    attempt["heard"] = [item["id"] for item in notes]
    if clip["pending"]:
        audio.discard(run, media, key, reason)


def finish(run, args, gap):
    if gap["status"] != "补看中":
        raise ValueError("没有进行中的补看")
    attempt = gap.pop("pending")
    if bool(args.gain) != bool(args.new) or (args.solved and not args.gain):
        raise ValueError("有进展需同时说明类型和新证据，解决需有进展")
    if args.new and any(a["new"] == args.new for a in gap["attempts"]):
        raise ValueError("相同证据不算新增")
    if not args.impact.strip():
        raise ValueError("请说明影响")
    if "audio_id" in attempt:
        close_sound(run, attempt, args.impact, args.gain, args.solved)
    if args.solved and gap["high_impact"]:
        if not args.original or not args.check:
            raise ValueError("高影响判断需独立回看原帧或回听原声并记录复核依据")
        if args.original not in attempt.get("heard", []):
            frame_in(run, args.original, gap["range"])
        attempt.update(original=args.original, check=args.check)
    if attempt["method"] == "video":
        if not args.calls:
            raise ValueError("请登记实际插件调用")
        attempt.update(calls=args.calls)
        cleanup(run, attempt)
    record_attempt(gap, attempt, args.impact, args.gain, args.new, args.solved)
    return {}


def record_attempt(gap, attempt, impact, gain=None, new=None, solved=False):
    attempt.update(gain=gain, new=new, impact=impact)
    gap["attempts"].append(attempt)
    gap["misses"] = 0 if gain else gap.get("misses", 0) + 1
    if solved:
        gap.update(status="已解决", reason="证据已足")
    elif gap["misses"] >= 2:
        gap.update(status="已停止", reason="连续两次无有效新证据")
    else:
        gap["status"] = "待补看"


def pause(run, gap, reason, impact, bounds=None):
    if gap["status"] not in ("待补看", "补看中") or not reason.strip() or not impact.strip():
        raise ValueError("只能暂停未解决的问题，需说明原因和影响")
    attempt = gap.pop("pending", None)
    if attempt and attempt["method"] == "video":
        cleanup(run, attempt)
        attempt["calls"] = "none"
    elif attempt and "audio_id" in attempt:
        close_sound(run, attempt, reason)
    elif not attempt:
        attempt = {"range": bounds or gap["range"], "method": "video" if bounds else "pause",
                   "calls": "none", "extra_cost_cny": 0}
    attempt.update(gain=None, new=None, impact=impact)
    gap["attempts"].append(attempt)
    gap.update(status="暂停", reason=reason)


def review(args):
    run = local_path(args.run)
    media = load(run / "media.json")
    if media["local_only"] or (run / "report.md").exists():
        raise ValueError("仅本地或已归档，无法补看")
    path = run / "review.json"
    state = load(path) if path.exists() else {"version": media["version"], "gaps": {}}
    if state["version"] != media["version"]:
        raise ValueError("版本有变，重新核对")
    gaps = state["gaps"]
    result = {}
    if args.action == "clip" and (args.deny_video or state.get("video_denied")):
        state["video_denied"] = True
        for key, gap in gaps.items():
            if gap.get("pending", {}).get("method") == "video" or (
                    key == args.id and gap["status"] == "待补看"):
                bounds = [args.start, args.end] if gap["range"][0] <= args.start < args.end <= gap["range"][1] else gap["range"]
                pause(run, gap, "禁止外发", "未调用插件，仍缺依据", bounds)
        save(path, state)
        return {"status": "暂停"}
    if args.action != "pause":
        verify_sources(media)
    if args.action == "open":
        if args.id in gaps or not args.checked.strip() or not args.question.strip():
            raise ValueError("请逐个登记新问题并先核对已有证据")
        gaps[args.id] = {"range": check_range(args.start, args.end, media["range"]),
                         "question": args.question, "checked": args.checked,
                         "core": args.core, "high_impact": args.high_impact,
                         "status": "待补看", "attempts": []}
    else:
        gap = gaps[args.id]
        check_range(*gap["range"], media["range"])
        if args.action == "finish":
            result = finish(run, args, gap)
        elif args.action == "pause":
            pause(run, gap, args.reason, args.impact)
        elif gap["status"] != "待补看":
            raise ValueError("该问题已解决、停止、暂停或正在补看")
        else:
            extract = cut if args.action == "clip" else start
            try:
                result = extract(run, args, gap, media)
            except (ValueError, OSError) as exc:
                # Only reserve after argument, scope and permission checks.
                attempt = gap.pop("pending", None)
                if attempt is None or isinstance(exc, PermissionError):
                    raise
                if attempt["method"] == "video":
                    attempt["calls"] = "none"
                reason = str(exc) if isinstance(exc, ValueError) else "本机文件或工具不可用"
                record_attempt(gap, attempt, f"提取失败，未取得新证据。{reason}")
                save(path, state)
                raise ValueError(f"{reason}。本题{gap['status']}") from exc
    try:
        save(path, state)
    except OSError:
        if "wav" in result:
            audio.discard(run, media, result["id"], "补看记录保存失败")
        if "clip" in result:
            cleanup(run, gaps[args.id]["pending"])
        raise
    return {"status": gaps[args.id]["status"], **result}


def supplement(run, media, reply):
    if next(run.glob("clip-*.mp4"), None):
        raise ValueError("临时裁片尚未清理")
    path = run / "review.json"
    if not path.exists():
        return []
    state = load(path)
    if state["version"] != media["version"]:
        raise ValueError("补看记录与本片版本不符")
    confirmed = {key for c in reply["claims"] if c["status"] == "已确认"
                 for key in c.get("evidence", [])}
    lines = ["## 补看与复核", "[逐次证据和费用](review.json)"]
    for gap in state["gaps"].values():
        if gap["status"] in ("待补看", "补看中"):
            raise ValueError("请先完成补看或说明暂停原因")
        if gap["status"] != "已解决":
            if gap["core"] and reply["status"] != "分析受阻":
                raise ValueError("核心证据缺失，应标为分析受阻")
            if reply["status"] == "完整通过":
                raise ValueError("仍有未解决的问题，不可报完整通过")
        elif gap["high_impact"] and gap["attempts"][-1]["original"] not in confirmed:
            raise ValueError("高影响判断需在答复中引用实际复核的原帧或原声")
        lines.append(f"**{gap['status']}** {quoted(gap['question'])}　{quoted(gap['reason'])}")
        for item in gap["attempts"]:
            when = item.get("time", item["range"])
            lines.append(f"- {quoted(when)} 秒　{quoted(item['method'])}　"
                         f"{quoted(item['new'] or '无新增')}　{quoted(item['impact'])}")
            if item.get("check"):
                lines.append("原始证据复核　" + quoted(item["check"]))
    return lines


def parse():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    opened, local, done = [commands.add_parser(name) for name in ("open", "start", "finish")]
    clip = commands.add_parser("clip")
    paused = commands.add_parser("pause")
    for cmd in opened, local, done, clip, paused:
        cmd.add_argument("run")
        cmd.add_argument("id")
    for cmd in opened, clip:
        cmd.add_argument("--start", type=float, required=True)
        cmd.add_argument("--end", type=float, required=True)
    consent = clip.add_mutually_exclusive_group(required=True)
    consent.add_argument("--allow-video", action="store_true")
    consent.add_argument("--deny-video", action="store_true")
    paused.add_argument("--reason", required=True)
    paused.add_argument("--impact", required=True)
    clip.add_argument("--with-audio", action="store_true")
    opened.add_argument("--question", required=True)
    opened.add_argument("--checked", required=True)
    opened.add_argument("--core", action="store_true")
    opened.add_argument("--high-impact", action="store_true")
    local.add_argument("method", choices=["frame", "crop", "ocr", "burst", "listen", "transcribe"])
    local.add_argument("--frame")
    local.add_argument("--start", type=float)
    local.add_argument("--end", type=float)
    local.add_argument("--box", type=int, nargs=4)
    done.add_argument("--gain", choices=["fact", "time", "attribution", "change"])
    done.add_argument("--new", type=str.strip)
    done.add_argument("--impact", required=True)
    done.add_argument("--original")
    done.add_argument("--check", type=str.strip)
    done.add_argument("--solved", action="store_true")
    done.add_argument("--calls", choices=["none", "metadata", "analysis", "both"])
    return parser.parse_args()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(review(parse()), ensure_ascii=False))
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        sys.exit(2)
