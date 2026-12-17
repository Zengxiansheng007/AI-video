"""Agent-side CLI for bounded local video evidence."""
import argparse
import hashlib
import json
import math
import sys
import shutil
from contextlib import contextmanager
import uuid

from evidence import check_range, finalize, load, save
from media import execute, local_path, probe, sample, sha256


@contextmanager
def staging(parent):
    work = parent / uuid.uuid4().hex
    work.mkdir()
    try:
        yield work
    finally:
        if work.exists():
            shutil.rmtree(work)


def prepare(args):
    path, archive = local_path(args.video), local_path(args.archive)
    info = probe(path)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video or "duration" not in info["format"]:
        raise ValueError("缺少视频轨或有效时长，无法核实画面")
    duration = float(info["format"]["duration"])
    if args.last is not None and (args.start is not None or args.end is not None):
        raise ValueError("范围冲突，末段和起止时间只能选一种")
    start = duration - args.last if args.last is not None else (args.start or 0)
    allowed = check_range(start, duration if args.end is None else args.end, [0, duration])
    version = sha256(path)
    media = {"question": args.question, "source": str(path), "sha256": version, "duration": duration,
             "streams": info["streams"], "format": info["format"], "video_index": video["index"],
             "range": allowed, "subtitle": None,
             "tools": {cmd: execute([cmd, "-version"]).stdout.splitlines()[0]
                       for cmd in ("ffprobe", "ffmpeg")}}
    asset = hashlib.sha256(str(path).encode()).hexdigest()[:16]
    parent = archive / asset / version[:16]
    parent.mkdir(parents=True, exist_ok=True)
    run = parent / uuid.uuid4().hex[:16]
    with staging(parent) as work:
        (work / "frames").mkdir()
        frames = sample(media, work / "frames", *allowed, args.step, 0)
        if sha256(path) != version:
            raise ValueError("原件发生变化，无法确认本次证据")
        save(work / "media.json", media)
        save(work / "coverage.json", {"frames": frames, "sent": [], "read": [], "supported": [],
                                      "samples": [{"range": allowed, "step": args.step}]})
        work.rename(run)
    return {"run": str(run), "range": allowed, "frames": len(frames)}


def extract(args):
    run = local_path(args.run)
    media = load(run / "media.json")
    allowed = check_range(args.start, args.end, media["range"])
    if (run / "report.md").exists():
        raise ValueError("本次任务已归档，补看请新建任务")
    if sha256(media["source"]) != media["sha256"]:
        raise ValueError("原件已变更，请重新建档")
    coverage = load(run / "coverage.json")
    with staging(run) as tmp:
        frames = sample(media, tmp, *allowed, args.step, len(coverage["frames"]))
        if sha256(media["source"]) != media["sha256"]:
            raise ValueError("原件发生变化，无法确认补看证据")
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
    prep.add_argument("--question", default="")
    prep.add_argument("--archive", required=True)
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
        result = {"status": "分析受阻", "error": str(exc)}
        code = 2
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
