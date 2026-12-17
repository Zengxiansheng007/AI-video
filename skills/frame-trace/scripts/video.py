"""Agent-side CLI for bounded local video evidence."""
import argparse
import hashlib
import json
import math
import shutil
import sys
import uuid
from contextlib import contextmanager

from evidence import check_range, finalize, load, record, save
from media import execute, local_path, probe, sample, sha256, verify_sources


@contextmanager
def staging(parent):
    work = parent / uuid.uuid4().hex
    work.mkdir()
    try:
        yield work
    finally:
        if work.exists():
            shutil.rmtree(work)


def requested_range(args, duration):
    if args.last is not None and (args.start is not None or args.end is not None):
        raise ValueError("范围冲突，末段和起止时间只能选一种")
    start = duration - args.last if args.last is not None else (args.start or 0)
    return check_range(start, duration if args.end is None else args.end, [0, duration])


def prepare(args, *, cache=None, collect=None):
    path, archive = local_path(args.video), local_path(args.archive)
    audio = local_path(args.audio) if args.audio else None
    subtitle = local_path(args.subtitle) if args.subtitle else None
    for src in (path, audio, subtitle):
        if src and (src.is_relative_to(archive) or archive.is_relative_to(src.parent)):
            raise ValueError("档案库须与素材目录独立")
    info = probe(path)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video or "duration" not in info["format"]:
        raise ValueError("缺少视频轨或有效时长，无法核实画面")
    duration = float(info["format"]["duration"])
    allowed = requested_range(args, duration)
    audio_streams = probe(audio)["streams"] if audio else []
    if audio and not any(s["codec_type"] == "audio" for s in audio_streams):
        raise ValueError("外置音轨不可用")
    if subtitle and (not subtitle.is_file() or not subtitle.stat().st_size):
        raise ValueError("外置字幕不可用")
    version = sha256(path)
    media = {"question": args.question, "source": str(path), "sha256": version, "duration": duration,
             "streams": info["streams"], "format": info["format"], "video_index": video["index"],
             "range": allowed, "local_only": args.local_only,
             "audio": str(audio) if audio else None, "audio_streams": audio_streams,
             "audio_sha256": sha256(audio) if audio else None,
             "subtitle": str(subtitle) if subtitle else None,
             "subtitle_sha256": sha256(subtitle) if subtitle else None,
             "sync": "时间基准见轨道，内容同步未核验",
             "tools": {cmd: execute([cmd, "-version"]).stdout.splitlines()[0]
                       for cmd in ("ffprobe", "ffmpeg")}}
    asset = hashlib.sha256(str(path).encode()).hexdigest()[:16]
    identity = [version, media["audio_sha256"], media["subtitle_sha256"]]
    media["version"] = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    parent = archive / asset / media["version"][:16]
    parent.mkdir(parents=True, exist_ok=True)
    run = parent / uuid.uuid4().hex[:16]
    if cache is not None:
        media["cache"] = dict(cache, run_id=run.name)
    with staging(parent) as work:
        (work / "frames").mkdir()
        if collect:
            media["follow_up_id"] = run.name
            frames, samples = collect(work, media)
        else:
            frames = sample(media, work / "frames", *allowed, args.step, 0)
            samples = [{"range": allowed, "step": args.step}]
        verify_sources(media)
        save(work / "media.json", media)
        save(work / "coverage.json", {"frames": frames, "sent": [], "read": [], "supported": [],
                                      "samples": samples})
        if args.local_only:
            reason = "仅本地，素材及衍生内容未提交会话，无法进行模型判读"
            record(work, {"sent": [], "read": [], "events": [], "status": "分析受阻",
                          "claims": [{"status": "无法确认", "answer": "未核实", "reason": reason}],
                          "gaps": [reason]})
        work.rename(run)
    if args.local_only:
        return {"status": "分析受阻", "reason": reason}
    return {"run": str(run), "range": allowed, "frames": len(frames)}


def extract(args):
    run = local_path(args.run)
    media = load(run / "media.json")
    allowed = check_range(args.start, args.end, media["range"])
    if (run / "report.md").exists():
        raise ValueError("本次任务已归档，补看请新建任务")
    verify_sources(media)
    coverage = load(run / "coverage.json")
    with staging(run) as tmp:
        frames = sample(media, tmp, *allowed, args.step, len(coverage["frames"]))
        verify_sources(media)
        for frame in frames:
            dest = run / frame["path"]
            if dest.exists():
                raise ValueError("已有同名证据，停止补看")
            (tmp / dest.name).rename(dest)
    coverage["frames"].extend(frames)
    coverage["samples"].append({"range": allowed, "step": args.step})
    save(run / "coverage.json", coverage)
    return {"run": str(run), "range": allowed, "frames": len(frames)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("video")
    prep.add_argument("--local-only", action="store_true")
    prep.add_argument("--question", default="")
    prep.add_argument("--archive", required=True)
    prep.add_argument("--audio")
    prep.add_argument("--subtitle")
    prep.add_argument("--last", type=float)
    prep.set_defaults(func=prepare)
    extra = commands.add_parser("extract")
    extra.add_argument("run")
    extra.set_defaults(func=extract)
    for cmd in [prep, extra]:
        cmd.add_argument("--start", type=float, required=cmd == extra)
        cmd.add_argument("--end", type=float, required=cmd == extra)
        cmd.add_argument("--step", type=float, default=1)
    final = commands.add_parser("finalize")
    final.add_argument("run")
    final.add_argument("answer")
    final.set_defaults(func=finalize, step=1)
    args = parser.parse_args()
    try:
        if not math.isfinite(args.step) or args.step < 0:
            raise ValueError("采样间隔应为非负秒数")
        result = args.func(args)
        code = 0
    except (ValueError, OSError, TypeError, KeyError) as exc:
        error = "本地取证失败，请在本机检查文件、范围及工具" if getattr(args, "local_only", False) else str(exc)
        result = {"status": "分析受阻", "error": error}
        code = 2
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
