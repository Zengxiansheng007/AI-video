"""Inspect local tutorial evidence in original display order."""
import argparse
from fractions import Fraction
import json
import re
import subprocess
import sys
import tempfile

from evidence import check_range, load, validate
from media import input_args, local_path, media_tool, verify_sources


def change(current, previous, x, y, w, h):
    """Weighted centre of changed pixels, not a tracked object."""
    if previous is None:
        return None, None, None
    diff = [abs(a - b) for a, b in zip(current, previous)]
    peak = max(diff)
    if peak < 12:
        return peak, None, None
    mass = dx = dy = 0
    for i, d in enumerate(diff):
        if d >= 12:
            mass += d
            dx += (i % 80 + 0.5) * d
            dy += (i // 80 + 0.5) * d
    return peak, round(x + dx * w / (mass * 80), 1), round(y + dy * h / (mass * 48), 1)


def decode(run, media, start, end, box):
    """Measure the requested region and its masked complement on the same frames."""
    x, y, w, h = box
    if min(x, y) < 0 or min(w, h) <= 0:
        raise ValueError("区域坐标或大小无效")
    filters = (f"select='gte(t,{start})*lt(t,{end})',showinfo=checksum=0,format=gray,split[a][b];"
               f"[a]crop={w}:{h}:{x}:{y},scale=80:48:flags=area,setsar=1[inside];"
               f"[b]drawbox={x}:{y}:{w}:{h}:black:t=fill,scale=80:48:flags=area,setsar=1[outside];"
               "[inside][outside]vstack")
    cmd = [media_tool("ffmpeg"), "-hide_banner", "-nostdin", "-nostats", "-xerror", "-copyts", "-start_at_zero",
           "-ss", str(start), "-t", str(end - start), *input_args(media["source"]),
           "-map", f"0:{media['video_index']}", "-vf", filters, "-fps_mode", "passthrough",
           "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    stats, pts = [], []
    previous = unit = None
    size = 80 * 48
    with tempfile.TemporaryFile(dir=run) as log:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log) as proc:
            while block := proc.stdout.read(2 * size):
                if len(block) != 2 * size:
                    raise ValueError("区域解码不完整")
                inside = block[:size]
                stats.append((max(inside) <= 24, max(block[size:]) > 48, *change(inside, previous, *box)))
                previous = inside
        if proc.returncode:
            raise ValueError("无法解码指定画面区域")
        log.seek(0)
        for line in log:
            if not line.startswith(b"[Parsed_showinfo_"):
                continue
            rate = re.search(rb"config in time_base: (\d+/\d+)", line)
            if rate:
                unit = Fraction(rate[1].decode("ascii"))
            row = re.search(rb"\bn:\s*\d+\s+pts:\s*(-?\d+).*?\bs:(\d+)x(\d+)", line)
            if row:
                if not unit:
                    raise ValueError("缺少原片时间基准")
                if x + w > int(row[2]) or y + h > int(row[3]):
                    raise ValueError("区域超出原帧")
                t = float(int(row[1]) * unit)
                if not start <= t < end or (pts and t <= pts[-1]):
                    raise ValueError("区域原帧时间越界或不递增")
                pts.append(t)
    if not pts or len(pts) != len(stats):
        raise ValueError("无法核实区域与原片时间的对应关系")
    return pts, stats


def scan(run, media, args):
    start, end = check_range(args.start, args.end, media["range"])
    pts, stats = decode(run, media, start, end, args.box)
    dark, changes = [], []
    for i, (black, lit, peak, x, y) in enumerate(stats):
        before = pts[i - 1] if i else None
        after = pts[i + 1] if i + 1 < len(pts) else None
        if before is None or after is None or peak >= 12:
            changes.append(dict(before=before, time=pts[i], after=after, peak=peak, x=x, y=y))
        if not black:
            continue
        if not i or not stats[i - 1][0]:
            dark.append(dict(before=before, first=pts[i], outside_lit=True))
        span = dark[-1]
        span.update(last=pts[i], outside_lit=span["outside_lit"] and lit)
        if i + 1 == len(pts) or not stats[i + 1][0]:
            duration = after - span["first"] if after and span["before"] is not None else None
            span.update(after=after, duration=duration)
    return dict(range=[start, end], box=args.box, frames=len(pts), dark=dark, changes=changes)


KINDS = {"初始", "目标", "提示音", "悬停", "点击", "跳切", "输入", "选中", "提交",
         "取消", "报错", "恢复", "预览", "输出"}


def check_steps(reply, frames):
    """Bind confirmed tutorial claims to direct evidence of the same step and kind."""
    events = [e for e in reply["events"] if "step" in e]
    if not events and not any("step" in c for c in reply["claims"]):
        return []
    anchors = set()
    groups = {}
    for event in sorted(events, key=lambda e: e["start"]):
        kind = event.get("kind")
        if kind not in KINDS or not all(isinstance(event.get(k), str) and event[k].strip()
                                        for k in ("step", "position", "basis")):
            raise ValueError("需要明确的步骤、类别、位置及依据")
        if kind in ("输入", "选中", "报错") and not (
                isinstance(event.get("text"), str) and event["text"].strip()):
            raise ValueError("输入、选中和报错须保留逐字原文")
        visual = [frames[i] for i in event["evidence"] if i in frames]
        # validate() has already checked the original image or audio for 输出.
        if not visual and kind not in ("目标", "提示音", "输出"):
            raise ValueError("界面操作须有直接原帧")
        if kind == "点击" and (len({f["sha256"] for f in visual}) < 2 or
                             any(a["time"] >= b["time"] for a, b in zip(visual, visual[1:]))):
            raise ValueError("点击须按时间引用实际按下前后不同的原帧")
        anchors.update(event["evidence"])
        step, subject, position = event["step"], event["subject"], event["position"]
        group = groups.setdefault((step, subject, position), dict(
            step=step, subject=subject, position=position, events=[],
            inputs=[], selected=[], submission=[], output=[]))
        group["events"].append(event)
        if event.get("uncertainty"):
            continue
        if kind == "输入":
            group["inputs"].append(event["text"])
        elif kind == "选中":
            group["selected"].append(event["text"])
        elif kind in ("提交", "取消"):
            group["submission"].append(kind)
        elif kind == "输出":
            group["output"].append(event["change"])
    for claim in reply["claims"]:
        ids = set(claim.get("evidence", []))
        if claim["status"] != "已确认" or ("step" not in claim and not ids & anchors):
            continue
        if not any(not e.get("uncertainty") and e["step"] == claim.get("step") and e["kind"] == claim.get("kind")
                   and set(e["evidence"]) <= ids for e in events):
            raise ValueError("已确认的操作结论须引用同一步骤、同一类别的直接证据")
    return list(groups.values())


def steps(run, media, args):
    """Separate what was seen at each control. An empty list means unknown."""
    reply = load(local_path(args.answer))
    frames = {f["id"]: f for f in load(run / "coverage.json")["frames"]}
    _, _, result = validate(reply, frames, run, media["range"])
    if not result:
        raise ValueError("尚未标注教程步骤")
    return {"steps": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    region = commands.add_parser("scan")
    region.add_argument("run")
    region.add_argument("--box", type=int, nargs=4, required=True)
    region.add_argument("--start", type=float, required=True)
    region.add_argument("--end", type=float, required=True)
    region.set_defaults(func=scan)
    inspect = commands.add_parser("steps")
    inspect.add_argument("run")
    inspect.add_argument("answer")
    inspect.set_defaults(func=steps)
    args = parser.parse_args()
    try:
        run = local_path(args.run)
        media = load(run / "media.json")
        if media["local_only"]:
            raise ValueError("仅本地，禁止返回教程内容")
        check_range(*media["range"], [0, media["duration"]])
        verify_sources(media)
        result = args.func(run, media, args)
        verify_sources(media)
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError) as exc:
        reason = str(exc) if type(exc) is ValueError else "档案、素材或工具不可用"
        print(json.dumps({"status": "分析受阻", "error": reason}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
