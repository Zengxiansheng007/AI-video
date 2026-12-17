"""Resolve selected Bilibili Windows cache rows without opening playback data."""
import argparse
import json
import math
import sys

from evidence import load
from media import execute, input_args, local_path, prefix_size, probe
from video import prepare, requested_range


def metadata(folder):
    path = folder / "videoInfo.json"
    if folder.resolve() != folder or path.resolve() != path or not path.is_file():
        return None
    raw = load(path)
    fields = {"title": "title", "group": "groupTitle", "author": "uname", "duration": "duration",
              "bv": "bvid", "p": "p"}
    row = {key: raw.get(field) for key, field in fields.items()}
    if all(isinstance(v, (str, int, float, type(None))) for v in row.values()):
        return row


def candidates(args):
    root, archive = local_path(args.root), local_path(args.archive)
    if root.is_relative_to(archive) or archive.is_relative_to(root):
        raise ValueError("档案库须与缓存目录独立")
    folders = [root] if (root / "videoInfo.json").is_file() else sorted(root.iterdir())
    for folder in folders:
        try:
            if folder.is_dir() and (row := metadata(folder)):
                yield folder, row
        except (ValueError, OSError, AttributeError):
            continue


def selector(attrs):
    query = {}
    for attr in attrs:
        key, _, value = attr.partition("=")
        value = value.strip()
        if (key not in {"title", "prefix", "author", "duration", "bv", "p"}
                or key in query or not value):
            raise ValueError("选片条件无效")
        query[key] = value
    if not {"title", "prefix", "bv"}.intersection(query):
        raise ValueError("请提供标题、可见标题开头或 BV 号")
    return query


def matches(row, query):
    titles = [str(row[k]).strip() for k in ("title", "group") if row[k]]
    for key, value in query.items():
        if key == "title":
            if value not in titles:
                return False
        elif key == "prefix":
            if not any(t.startswith(value) for t in titles):
                return False
        elif row[key] is None or str(row[key]).strip() != value:
            return False
    return True


def subtitle(folder):
    subs = [p for p in folder.iterdir() if p.suffix.lower() in {".srt", ".vtt", ".ass"}]
    if not subs:
        return None, "未发现外置字幕"
    if len(subs) != 1:
        return None, "多条外置字幕，需确定版本后核验"
    path = subs[0]
    if path.resolve() == path and path.is_file():
        try:
            if execute(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                        "-format_whitelist", "srt,ass,webvtt", "-select_streams", "s",
                        "-show_entries", "stream=codec_name", "-of", "csv=p=0", "-i", path]).stdout.strip():
                return path, "已绑定外置字幕，内容和时间偏移未核验"
        except ValueError:
            pass
    return None, "外置字幕无法读取，不可据此核实原文"


def check_duration(args, nominal, actual, status):
    delta = float(nominal or 0) - actual
    if nominal and abs(delta) <= 1:
        return delta, False
    if type(nominal) is int and 1 < delta <= 2 and status == "completed":
        if args.reviewed_duration and len(args.pick) == 1:
            return delta, True
        raise ValueError(f"时长不符（标称 {nominal} 秒，实长 {actual:.3f} 秒），"
                         "请单独复核该片版本与完整性后再决定是否按实长取证")
    raise ValueError("画面时长与缓存记录不符，无法确认版本")


def inspect_tracks(args, folder, row):
    if metadata(folder) != row:
        raise ValueError("选中条目已更改，请重新核对")
    info = load(folder / "videoInfo.json")
    if (info.get("progress") != 100 or info.get("status", "completed") != "completed"
            or not info.get("totalSize") or info.get("loadedSize") != info["totalSize"]):
        raise ValueError("下载未完成或进度未知，无法核实该片")
    tracks = {}
    streams = {}
    size = 0
    payload = 0
    for path in folder.glob("*.m4s"):
        if path.resolve() != path or not path.is_file():
            raise ValueError("缓存轨道不可用")
        details = probe(path)
        if len(details["streams"]) != 1:
            raise ValueError("无法识别分离音视频轨")
        stream = details["streams"][0]
        kind = stream["codec_type"]
        if kind in tracks:
            raise ValueError("存在多条同类轨道，无法确定版本")
        if kind not in {"audio", "video"}:
            raise ValueError("存在未识别的分离轨道，无法确定版本")
        if kind == "video":
            duration = float(details["format"]["duration"])
        streams[kind] = stream
        tracks[kind] = path
        size += path.stat().st_size
        payload += path.stat().st_size - prefix_size(path)
    if "video" not in tracks:
        raise ValueError("缺少视频轨，无法核实画面")
    if "audio" not in tracks:
        raise ValueError("缺少音轨，不能确认内容完整或核实声音")
    if info["totalSize"] not in (size, payload):
        raise ValueError("缓存实际大小与下载记录不符，无法核实完整性")
    delta, reviewed = check_duration(args, row["duration"], duration, info.get("status"))
    audio, video = streams["audio"], streams["video"]
    offset = float(audio["start_time"]) - float(video["start_time"])
    tail = offset + float(audio["duration"]) - float(video["duration"])
    if abs(offset) > 0.08 or abs(tail) > 0.25:
        raise ValueError(f"音画时间不齐（起点差 {offset:.3f} 秒，终点差 {tail:.3f} 秒），不能据此对时")
    start, end = requested_range(args, duration)
    execute(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-abort_on", "empty_output",
             "-ss", str(start), "-t", str(end - start), *input_args(tracks["audio"]),
             "-map", "0:a:0", "-f", "null", "-"])
    tracks["subtitle"], sub = subtitle(folder)
    checks = dict(row, complete_bytes=payload, start_delta=offset, end_delta=tail,
                  duration_delta=delta, duration_reviewed=reviewed,
                  audio_decoded=[start, end], subtitle_status=sub)
    return tracks, checks


def choose(args, catalog, attrs):
    query = selector(attrs)
    found = [(folder, row) for folder, row in catalog if matches(row, query)]
    if not found:
        raise ValueError("本机缓存无匹配，请核对选片条件或缓存完整性")
    if len(found) > 1:
        return {"status": "待选择", "candidates": [row for _, row in found]}
    folder, row = found[0]
    tracks, checks = inspect_tracks(args, folder, row)
    selected = argparse.Namespace(**vars(args), **tracks)
    result = prepare(selected, cache=checks)
    if checks["duration_reviewed"]:
        result["duration_delta"] = checks["duration_delta"]
    return dict(result, status="待核验", selected=row, subtitle_status=checks["subtitle_status"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", required=True)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--pick", nargs="+", action="append", required=True)
    parser.add_argument("--reviewed-duration", action="store_true",
                        help="已独立复核该条缓存版本与完整性，允许整数标称时长多出 1 秒以上、至多 2 秒")
    parser.add_argument("--question", default="")
    parser.add_argument("--start", type=float)
    parser.add_argument("--end", type=float)
    parser.add_argument("--last", type=float)
    parser.add_argument("--step", type=float, default=1)
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args()
    if not math.isfinite(args.step) or args.step < 0:
        parser.error("采样间隔应为非负秒数")
    try:
        catalog = list(candidates(args))
    except (OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "本机缓存目录不可用"
        catalog = None
    items = []
    for attrs in args.pick:
        try:
            if catalog is None:
                raise ValueError(reason)
            items.append(choose(args, catalog, attrs))
        except ValueError as exc:
            items.append({"status": "分析受阻", "reason": str(exc)})
        except (OSError, TypeError, KeyError, AttributeError):
            items.append({"status": "分析受阻", "reason": "无法读取该缓存或本机工具，未核验"})
    if args.local_only:
        items = [{"status": "分析受阻", "reason": "仅本地，候选和取证结果均不提交会话"} for _ in items]
    print(json.dumps({"items": items}, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
