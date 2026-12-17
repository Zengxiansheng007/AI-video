"""Read-only local media handling. Timestamps are playback seconds on the original."""
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

# Restrict the demuxer as well as the protocol. No playlists or concat manifests.
LOCAL = ["-protocol_whitelist", "file", "-format_whitelist",
         "mov,matroska,webm,avi,flv,mpeg,mpegts,asf,ogg,wav,mp3,aac,flac"]


def local_path(value):
    raw = str(value)
    if raw.startswith(("//", "\\\\")) or re.match(r"^[a-zA-Z][\w+.-]+:", raw):
        raise ValueError("仅接受本机路径")
    path = Path(value).resolve()
    if str(path).startswith(("//", "\\\\")):
        raise ValueError("不支持网络共享")
    return path


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_sources(media):
    for field, digest in (("source", "sha256"), ("audio", "audio_sha256"),
                          ("subtitle", "subtitle_sha256")):
        if media.get(field) and sha256(local_path(media[field])) != media[digest]:
            raise ValueError("原片、音轨或字幕已变更，请重新建档")


def media_tool(name):
    """Find the requested FFmpeg binary without changing the caller's PATH."""
    executable = shutil.which(name)
    if executable:
        return executable
    if os.name == "nt":
        fallback = Path.home() / ".codex" / "tools" / "frame-trace" / (name + ".exe")
        if fallback.is_file():
            return str(fallback)
    raise ValueError(f"未找到 {name}，请核对本机工具路径")


def execute(args):
    result = subprocess.run([media_tool(args[0]), *args[1:]], capture_output=True,
                            encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError(f"{args[0]} 无法读取或解码指定素材，请核对文件、轨道和本机工具")
    return result


def prefix_size(path):
    if path.suffix.lower() == ".m4s":
        with path.open("rb") as f:
            header = f.read(17)
        if header.startswith(b"000000000") and header[13:17] == b"ftyp":
            return 9
    return 0


def input_args(path):
    """Rebuild FFmpeg options from a local file, including prefixed Bilibili tracks."""
    path = local_path(path)
    if not path.is_file():
        raise ValueError("本机素材不存在或不可读")
    offset = prefix_size(path)
    if offset:
        source = f"subfile,,start,{offset},end,{path.stat().st_size},,:{path}"
        return ["-protocol_whitelist", "file,subfile", "-format_whitelist", "mov", "-i", source]
    return [*LOCAL, "-i", str(path)]


def probe(path):
    fields = ("format=format_name,duration,start_time:stream=index,codec_name,codec_type,"
              "time_base,start_time,duration,width,height,avg_frame_rate,sample_rate,channels:"
              "stream_disposition=attached_pic:stream_tags=language")
    return json.loads(execute(["ffprobe", "-v", "error", "-show_entries", fields,
                               "-of", "json", *input_args(path)]).stdout)


def trim_end(media, end):
    # Input -t can round a fractional seek and duration separately, dropping the last frame.
    stream = next(s for s in media["streams"] if s["index"] == media["video_index"])
    return f"trim=end_pts={math.ceil(Fraction(str(end)) / Fraction(stream['time_base']))}"


def sample(media, folder, start, end, step, offset):
    """Keep actual decoded PTS instead of inferring them from nominal frame rate."""
    prefix = ""
    if "cache" in media or "follow_up_id" in media:
        run_id = media.get("follow_up_id") or media["cache"]["run_id"]
        if not re.fullmatch("[0-9a-f]{16}", run_id):
            raise ValueError("无效的缓存任务编号")
        prefix = run_id + "-"
    choose = f"gte(t,{start})*lt(t,{end})"
    if step:
        choose += f"*(isnan(prev_selected_t)+gte(t-prev_selected_t,{step}))"
    result = execute([
        "ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-xerror", "-copyts", "-start_at_zero",
        "-ss", str(start), *input_args(media["source"]),
        "-map", f"0:{media['video_index']}", "-vf", f"{trim_end(media, end)},select='{choose}',showinfo",
        "-fps_mode", "passthrough", "-start_number", str(offset + 1), folder / (prefix + "f%06d.png")])
    frames = []
    timebase = None
    for line in result.stderr.splitlines():
        if "Parsed_showinfo" not in line:
            continue
        scale = re.search(r"config in time_base: (\d+/\d+)", line)
        if scale:
            timebase = Fraction(scale[1])
        pts = re.search(r"\bn:\s*\d+\s+pts:\s*(-?\d+)", line)
        if pts and timebase:
            time = float(int(pts[1]) * timebase)
            if not start <= time < end:
                raise ValueError("无法核实原片时间，停止保存")
            key = f"{prefix}f{offset + len(frames) + 1:06}"
            image = folder / f"{key}.png"
            frames.append({"id": key, "time": time, "path": "frames/" + image.name,
                           "sha256": sha256(image)})
    if not frames or len(frames) != len(list(folder.glob("*.png"))):
        raise ValueError("区间内未取得可对时的画面，无法核实")
    return frames
