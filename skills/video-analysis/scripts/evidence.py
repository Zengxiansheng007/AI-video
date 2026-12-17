"""On-disk evidence and coverage for one request."""
import json
import math
from pathlib import Path

from media import local_path, sha256, verify_sources


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def check_range(start, end, allowed):
    if not (math.isfinite(start) and math.isfinite(end) and allowed[0] <= start < end <= allowed[1]):
        raise ValueError(f"范围无效，应在原片 {allowed} 秒内")
    return [start, end]


def quoted(text):
    """Treat quoted content as data, including links or Markdown in the source."""
    value = " ".join(str(text).splitlines())
    fence = chr(96)
    while fence in value:
        fence += chr(96)
    return f"{fence} {value} {fence}"


def timestamp(seconds):
    minutes, elapsed = divmod(round(seconds * 1000), 60000)
    hours, minutes = divmod(minutes, 60)
    prefix = f"{hours:02}:" if hours else ""
    return f"{prefix}{minutes:02}:{elapsed // 1000:02}.{elapsed % 1000:03}"


def links(ids, frames):
    return " · ".join(
        f"[{timestamp(frame['time'])}]({frame['path']})"
        for frame in sorted((frames[k] for k in ids), key=lambda f: f["time"])
    )


def chronology(events, frames, allowed):
    start, end = map(timestamp, allowed)
    parts = ["# 时间线", f"原片 {start}–{end}。点击时间查看原帧。未列出的时段不代表没有变化。"]
    if not events:
        parts.append("本次没有可引用的事件。请查阅[报告中的缺口](report.md)。")
    for event in events:
        parts.append(f"## {timestamp(event['start'])}–{timestamp(event['end'])}")
        parts.append(f"{quoted(event['subject'])}　{quoted(event['change'])}")
        for key, label in (("text", "原文"), ("position", "位置"), ("basis", "依据"),
                           ("uncertainty", "未确认")):
            if event.get(key):
                parts.append(f"**{label}**　{quoted(event[key])}")
        parts.append(links(event["evidence"], frames))
    parts.append("[返回报告](report.md) · [精确时间数据](timeline.json)")
    return "\n\n".join(parts) + "\n"


def validate(reply, frames, run, allowed):
    sent, read = set(reply["sent"]), set(reply["read"])
    if len(sent) != len(reply["sent"]) or len(read) != len(reply["read"]):
        raise ValueError("已读和提交记录按证据编号去重")
    if not read <= sent <= frames.keys():
        raise ValueError("已读必须属于已提交的本次原帧")
    for key in sent:
        frame = frames[key]
        if not (allowed[0] <= frame["time"] < allowed[1]
                and frame["path"] == f"frames/{key}.png"
                and sha256(run / frame["path"]) == frame["sha256"]):
            raise ValueError("原帧已更改或不在允许范围内")
    cited = set()
    for event in reply["events"]:
        start, end = check_range(event["start"], event["end"], allowed)
        ids = set(event["evidence"])
        if not event["subject"] or not event["change"] or not ids or not ids <= read:
            raise ValueError("事件需有对象、变化及已读证据")
        if any(not start <= frames[key]["time"] < end for key in ids):
            raise ValueError("事件证据时间不在事件内")
        cited.update(ids)
    if not reply["claims"] or reply["status"] not in ("完整通过", "部分完成", "分析受阻"):
        raise ValueError("缺少回答或任务状态")
    for claim in reply["claims"]:
        status = claim["status"]
        ids = set(claim.get("evidence", []))
        if status not in ("已确认", "推断", "无法确认") or not claim["answer"]:
            raise ValueError("回答需标明可信度")
        if not ids <= cited or (status != "无法确认" and not ids):
            raise ValueError("回答须引用时间线中的已读证据")
        if status != "已确认" and not claim.get("reason"):
            raise ValueError("推断或无法确认需说明原因")
    if reply["status"] == "完整通过":
        if reply["gaps"] or any(c["status"] != "已确认" for c in reply["claims"]):
            raise ValueError("仍有未核验项，不可报完整通过")
    elif not reply["gaps"]:
        raise ValueError("请记录缺口及其影响")
    elif reply["status"] == "部分完成" and not cited:
        raise ValueError("缺少支持证据，应报分析受阻")


def finalize(args):
    return record(local_path(args.run), load(local_path(args.answer)))


def record(run, reply):
    if (run / "report.md").exists():
        raise ValueError("已归档，不覆盖此前答复")
    media = load(run / "media.json")
    verify_sources(media)
    coverage = load(run / "coverage.json")
    frames = {frame["id"]: frame for frame in coverage["frames"]}
    if media["local_only"] and (reply["sent"] or reply["read"]):
        raise ValueError("仅本地，禁止提交任何素材")
    validate(reply, frames, run, media["range"])
    events = sorted(reply["events"], key=lambda event: event["start"])
    supported = set()
    lines = []
    for claim in reply["claims"]:
        ids = claim.get("evidence", [])
        supported.update(ids)
        lines.append(f"**{claim['status']}** {quoted(claim['answer'])}")
        if claim.get("reason"):
            lines.append(quoted(claim["reason"]))
        if ids:
            lines.append("原片　" + links(ids, frames))
    text = [{k: e[k] for k in ("start", "end", "text", "position", "evidence")}
            for e in events if e.get("text")]
    has_audio = bool(media["audio"]) or any(s["codec_type"] == "audio" for s in media["streams"])
    transcript = {"status": "有轨未听" if has_audio else "无音轨", "items": []}
    usage = {"tokens": "未知", **reply.get("usage", {})}
    text_ids = sorted({key for item in text for key in item["evidence"]})
    coverage["text"] = {"status": "从画面读取" if text else "未提取", "read": text_ids,
                        "source": "原帧", "supported": sorted(supported.intersection(text_ids))}
    coverage["audio"] = {"status": transcript["status"], "sent": [], "read": [], "supported": []}
    coverage["read_unknown"] = sorted(set(reply["sent"]) - set(reply["read"]))
    coverage.update(extra_cost_cny=0, sent=reply["sent"], read=reply["read"], supported=sorted(supported),
                    claims=reply["claims"], status=reply["status"], gaps=reply["gaps"], usage=usage)
    start, end = media["range"]
    lines.extend([f"任务状态　{reply['status']}", f"问题　{quoted(media['question'])}",
                  f"原片范围　[{start}, {end}) 秒。只核验已读证据，采样之间可能有遗漏。",
                  f"声音　{transcript['status']}", "缺口与影响　" + quoted("、".join(reply["gaps"]) or "无已知关键缺口"),
                  f"本地提取 {len(frames)} 帧，提交 {len(reply['sent'])} 帧，确认读取 {len(reply['read'])} 帧。",
                  "工具　" + quoted("，".join(media["tools"].values())),
                  "本地脚本新增费用 0 元。可见用量　" + quoted(json.dumps(usage, ensure_ascii=False)),
                  "[时间线](timeline.md) · [覆盖记录](coverage.json) · [素材版本](media.json)"])
    from review import supplement
    lines.extend(supplement(run, media, reply))
    save(run / "timeline.json", events)
    save(run / "text.json", {"status": "按事件记录" if text else "未提取", "items": text})
    save(run / "transcript.json", transcript)
    save(run / "coverage.json", coverage)
    (run / "timeline.md").write_text(chronology(events, frames, media["range"]), encoding="utf-8")
    path = run / "report.md"
    path.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return {"run": str(run), "report": str(path), "status": reply["status"]}
