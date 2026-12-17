"""Local listening cuts. Only actual listening notes may support an audio claim."""
import argparse
from fractions import Fraction
import json
import math
import os
import re
import subprocess
import sys
import uuid

from evidence import check_range, load, quoted, save, timestamp
from media import execute, input_args, local_path, media_tool, sha256, verify_sources

KINDS = {"对白", "旁白", "歌词", "配乐", "环境音", "提示音", "静音", "未知"}


def ledger(run, media):
    path = run / "transcript.json"
    if not path.exists():
        exists = media["audio"] or any(s["codec_type"] == "audio" for s in media["streams"])
        return {"version": media["version"], "status": "有轨未听" if exists else "无音轨",
                "clips": {}, "items": []}
    data = load(path)
    if media["local_only"] and (data["clips"] or data["items"]):
        raise ValueError("仅本地任务不能向会话提交音频")
    if data["version"] != media["version"]:
        raise ValueError("音频记录与本片版本不符")
    return data


def extract(run, media, bounds):
    start, end = check_range(*bounds, media["range"])
    data = ledger(run, media)
    streams = media["audio_streams"] if media["audio"] else media["streams"]
    stream = next((s for s in streams if s["codec_type"] == "audio"), None)
    if not stream:
        raise ValueError("无音轨")
    rate = int(stream["sample_rate"])
    first, stop = math.ceil(Fraction(str(start)) * rate), math.floor(Fraction(str(end)) * rate)
    key = "a" + uuid.uuid4().hex
    path = run / f"{key}.wav"
    try:
        result = execute([
            "ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-xerror", "-n", "-copyts",
            "-start_at_zero", "-ss", str(start), "-t", str(end - start),
            *input_args(media["audio"] or media["source"]), "-map", f"0:{int(stream['index'])}",
            "-map_metadata", "-1", "-map_chapters", "-1", "-af",
            f"asettb=1/{rate},atrim=start_pts={first}:end_pts={stop},ashowinfo", "-c:a", "pcm_s16le", path])
        # WAV has no presentation timestamps. Don't hide missing beginnings or internal gaps.
        origin = cursor = None
        for pts, count in re.findall(r"ashowinfo[^\n]*?\bpts:(-?\d+).*?nb_samples:(\d+)", result.stderr):
            pos = int(pts)
            if cursor is None:
                origin = cursor = pos
            if pos != cursor:
                raise ValueError("音频时间戳不连续，请缩小核听范围")
            cursor += int(count)
        if origin is None or not first <= origin < cursor <= stop:
            raise ValueError("未取得可对时的原声")
        verify_sources(media)
        clip = {"range": [origin / rate, cursor / rate], "requested": bounds, "stream": stream["index"],
                "sha256": sha256(path), "pending": True, "sent": False}
        data["clips"][key] = clip
        save(run / "transcript.json", data)
        return {"id": key, "wav": str(path), "range": clip["range"], "sha256": clip["sha256"]}
    except Exception:
        path.unlink(missing_ok=True)
        raise


def pending(run, data, key):
    clip = data["clips"][key]
    path = run / f"{key}.wav"
    if (not re.fullmatch("a[a-f0-9]{32}", key) or not clip["pending"]
            or path.resolve() != path or sha256(path) != clip["sha256"]):
        raise ValueError("原声临时文件已变更或已处理")
    return clip, path


def discard(run, media, key, reason, sent=False):
    data = ledger(run, media)
    clip, path = pending(run, data, key)
    if not reason.strip():
        raise ValueError("请说明未听原因")
    clip.update(pending=False, sent=sent, reason=reason)
    path.unlink()
    save(run / "transcript.json", data)
    return {"status": data["status"]}


def check_note(item, clip, allowed):
    check_range(*clip["requested"], allowed)
    check_range(*clip["range"], clip["requested"])
    check_range(item["start"], item["end"], clip["range"])
    kind, status = item["kind"], item["status"]
    if (kind not in KINDS or status not in ("已核听", "核实无语音", "听不清")
            or not item["heard"].strip()):
        raise ValueError("请说明听辨状态、声音类型和原声内容")
    if kind in ("对白", "旁白", "歌词") and status == "核实无语音":
        raise ValueError("不能把无语音标为对白、旁白或歌词")
    if kind in ("对白", "旁白"):
        if not item["speaker"].strip() or (item["speaker"] != "未知" and not item["basis"].strip()):
            raise ValueError("需记录发声者及判断依据")
    if (status == "听不清" or item.get("speaker") == "未知") and not item.get("reason", "").strip():
        raise ValueError("请说明听不清或发声者未知的原因")
    if "subtitle" in item:
        sub = item["subtitle"]
        check_range(sub["start"], sub["end"], allowed)
        if not sub["source"].strip() or not sub["text"].strip():
            raise ValueError("请分别记录字幕来源、时间与原文")


def check_output(item, sounds, frames):
    """A result needs the actual image or a directly heard output, never a cue alone."""
    if item.get("kind") == "操作结果":
        item["kind"] = "输出"  # Accept the original audio guide's spelling.
    if item.get("kind") != "输出":
        return
    ids = set(item.get("evidence", []))
    if ids & frames:
        return
    heard = (sounds[key] for key in ids & sounds.keys())
    if not any(note["kind"] in {"配乐", "环境音", "歌词", "静音"}
               and note["status"] != "听不清" and isinstance(note.get("output_basis"), str)
               and note["output_basis"].strip()
               for note in heard):
        raise ValueError("输出须引用实际画面或有输出依据的清晰原声，口播或提示音不足")


def check_claim(claim, sounds, frames):
    if claim["status"] == "无法确认":
        return
    check_output(claim, sounds, frames)
    ids, kind = set(claim.get("evidence", [])), claim.get("kind")
    heard = [sounds[key] for key in ids & sounds.keys()]
    if heard and not kind and not ids & frames:
        kind = "声音"
    if kind in KINDS | {"声音", "发声者"}:
        clear = [item for item in heard if item["status"] != "听不清"]
        if kind == "发声者":
            if not any(item["kind"] in ("对白", "旁白") and item["speaker"] != "未知"
                       and item["speaker"] == claim.get("speaker") for item in clear):
                raise ValueError("发声者须与该条原声的核听归属一致")
        if not clear or (kind in KINDS and not any(item["kind"] == kind for item in clear)):
            raise ValueError("缺少对应类型的明确核听证据")


def summary(data):
    lines = []
    for clip in data["clips"].values():
        if "asr" in clip:
            lines.append(f"本地转写 {quoted(clip['asr']['tool'])} {clip['range']} 秒，仅供检索。")
        if "reason" in clip:
            lines.append(f"未核听 {clip['range']} 秒，{quoted(clip['reason'])}")
    for item in sorted(data["items"], key=lambda item: item["start"]):
        source = "沿用核听" if data["clips"][item["clip"]].get("inherited") else "核听"
        parts = [f"{source} {timestamp(item['start'])}–{timestamp(item['end'])}",
                 item["status"], item["kind"], quoted(item["heard"])]
        for key, name in (("speaker", "发声者"), ("picture", "画面"), ("relation", "音画"),
                          ("basis", "依据"), ("output_basis", "输出依据"), ("reason", "未知原因")):
            if item.get(key):
                parts.append(name + " " + quoted(item[key]))
        if "subtitle" in item:
            sub = item["subtitle"]
            parts.append(f"字幕 {timestamp(sub['start'])}–{timestamp(sub['end'])} "
                         f"{quoted(sub['source'])} {quoted(sub['text'])}")
        if item.get("conflict"):
            parts.append("冲突 " + quoted(item["conflict"]))
        lines.append("　".join(parts))
    return lines


def note(run, media, key, doc):
    data = ledger(run, media)
    clip, path = pending(run, data, key)
    if not doc["listener"].strip() or not doc["items"]:
        raise ValueError("请登记实际回听者和听到的内容")
    items = []
    for i, item in enumerate(doc["items"]):
        check_note(item, clip, media["range"])
        items.append(dict(item, id=f"{key}-{i+1}", clip=key))
    data["items"].extend(items)
    data["status"] = "、".join(sorted({item["status"] for item in data["items"]}))
    clip.update(pending=False, sent=True, listener=doc["listener"])
    path.unlink()
    save(run / "transcript.json", data)
    return {"items": items}


def gaps(items, allowed):
    unseen = []
    cursor, end = allowed
    for item in sorted(items, key=lambda item: item["start"]):
        if cursor < item["start"]:
            unseen.append([cursor, item["start"]])
        cursor = max(cursor, item["end"])
    if cursor < end:
        unseen.append([cursor, end])
    return unseen


def delivery(data, supported, inherited):
    clips = {k: c for k, c in data["clips"].items() if c.get("inherited", False) == inherited}
    sent = [k for k, clip in clips.items() if clip["sent"]]
    read = [item["id"] for item in data["items"] if item["clip"] in clips]
    return {"extracted": {k: c["range"] for k, c in clips.items()},
            "sent": sent, "read": read, "supported": sorted(supported.intersection(read)),
            "read_unknown": [k for k in sent if not clips[k].get("listener")]}


def coverage(data, allowed, supported):
    items = data["items"]
    has_track = data["status"] != "无音轨"
    clear = [item for item in items if item["status"] != "听不清"]
    return {"status": data["status"], **delivery(data, supported, inherited=False),
            "inherited": delivery(data, supported, inherited=True),
            "unheard": gaps(items, allowed) if has_track else [],
            "unverified": gaps(clear, allowed) if has_track else []}


def transcribe(run, media, key, folder, language):
    data = ledger(run, media)
    clip, path = pending(run, data, key)
    start, end = check_range(*clip["range"], media["range"])
    if "asr" in clip:
        raise ValueError("已有转写，请回听原声")
    model_files = ("config.json", "model.bin", "tokenizer.json")
    if not all((folder / name).is_file() for name in model_files):
        raise ValueError("需已有的本地模型及分词器，不自动下载")
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        import faster_whisper
        model = faster_whisper.WhisperModel(str(folder), device="cpu", compute_type="int8",
                                            cpu_threads=4, local_files_only=True)
        import numpy as np
        # Decode the bounded PCM cut locally. PyAV's API varies between Whisper installations.
        samples = subprocess.check_output([media_tool("ffmpeg"), "-v", "error", "-nostdin", *input_args(path),
                                           "-ar", "16000", "-ac", "1", "-f", "f32le", "-"])
        segments, info = model.transcribe(np.frombuffer(samples, dtype="<f4").copy(),
                                           language=language, condition_on_previous_text=False)
        rows = []
        for segment in segments:
            left, right = max(start, start + segment.start), min(end, start + segment.end)
            if left < right:
                rows.append({"start": left, "end": right, "text": segment.text})
    except (ImportError, ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("本地转写不可用，请检查离线依赖与模型，或直接回听") from exc
    verify_sources(media)
    pending(run, data, key)
    clip["asr"] = {"purpose": "仅检索", "tool": "faster-whisper " + faster_whisper.__version__,
                   "model_sha256": sha256(folder / "model.bin"), "language": info.language,
                   "segments": rows}
    save(run / "transcript.json", data)
    return clip["asr"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    cut = commands.add_parser("extract")
    cut.add_argument("run")
    cut.add_argument("--start", type=float, required=True)
    cut.add_argument("--end", type=float, required=True)
    asr = commands.add_parser("transcribe")
    asr.add_argument("run")
    asr.add_argument("id")
    asr.add_argument("--model", required=True)
    asr.add_argument("--language")
    annotate = commands.add_parser("note")
    annotate.add_argument("run")
    annotate.add_argument("id")
    annotate.add_argument("doc")
    drop = commands.add_parser("discard")
    drop.add_argument("run")
    drop.add_argument("id")
    drop.add_argument("--reason", required=True)
    drop.add_argument("--sent", action="store_true")
    args = parser.parse_args()
    run = local_path(args.run)
    media = load(run / "media.json")
    if media["local_only"] or (run / "report.md").exists():
        raise ValueError("仅本地或已归档，无法回听")
    if args.action == "discard":
        return discard(run, media, args.id, args.reason, args.sent)
    verify_sources(media)
    check_range(*media["range"], [0, media["duration"]])
    if args.action == "transcribe":
        return transcribe(run, media, args.id, local_path(args.model), args.language)
    if args.action == "note":
        return note(run, media, args.id, load(local_path(args.doc)))
    return extract(run, media, [args.start, args.end])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError) as exc:
        message = str(exc) if type(exc) is ValueError else "原声记录、素材或工具不可用"
        print(json.dumps({"status": "分析受阻", "error": message}, ensure_ascii=False))
        sys.exit(2)
