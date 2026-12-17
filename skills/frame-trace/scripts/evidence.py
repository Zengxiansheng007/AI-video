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


def links(ids, frames, sounds):
    return " · ".join(
        f"[{timestamp(frame['time'])}]({frame['path']})"
        for frame in sorted((frames[k] for k in ids if k in frames), key=lambda f: f["time"])
    ) + "".join(
        f" [核听 {timestamp(s['start'])}–{timestamp(s['end'])}](transcript.json) "
        f"{quoted(s['kind'])} {quoted(s['heard'])}"
        for s in (sounds[k] for k in ids if k in sounds)
    )


def chronology(events, frames, allowed, sounds):
    start, end = map(timestamp, allowed)
    parts = ["# 时间线", f"原片 {start}–{end}。点击时间查看原帧。未列出的时段不代表没有变化。"]
    if not events:
        parts.append("本次没有可引用的事件。请查阅[报告中的缺口](report.md)。")
    for event in events:
        parts.append(f"## {timestamp(event['start'])}–{timestamp(event['end'])}")
        parts.append(f"{quoted(event['subject'])}　{quoted(event['change'])}")
        if "panel" in event:
            parts.append(f"**画面**　{quoted(event['panel'])} · {quoted(event['kind'])}")
            if event["kind"] == "持续":
                span = event["timing"]
                parts.append(f"**持续**　{timestamp(span['first'])}–{timestamp(span['after'])} "
                             f"约 {span['seconds']:.3f} 秒，按前后帧估算 "
                             f"{span['minimum']:.3f}–{span['maximum']:.3f} 秒")
        for key, label in (("text", "原文"), ("position", "位置"), ("basis", "依据"),
                           ("story", "故事时间"), ("story_basis", "时间依据"), ("motif", "重复动作"),
                           ("uncertainty", "未确认")):
            if event.get(key):
                parts.append(f"**{label}**　{quoted(event[key])}")
        parts.append(links(event["evidence"], frames, sounds))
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
    from audio import check_claim, check_note, check_output, ledger
    data = ledger(run, load(run / "media.json"))
    if any(c["pending"] for c in data["clips"].values()) or next(run.glob("a*.wav"), None):
        raise ValueError("请完成回听或清理临时原声")
    sounds = {item["id"]: item for item in data["items"]}
    for item in sounds.values():
        clip = data["clips"][item["clip"]]
        check_note(item, clip, allowed)
        if not clip["sent"] or not clip["listener"]:
            raise ValueError("缺少核听依据")
    cited = set()
    for event in reply["events"]:
        start, end = check_range(event["start"], event["end"], allowed)
        ids = set(event["evidence"])
        if not event["subject"] or not event["change"] or not ids or not ids <= read | sounds.keys():
            raise ValueError("事件需有对象、变化及已读证据")
        if event.get("text") and not ids & read:
            raise ValueError("画面文字需引用已读原帧，听到的内容用核听记录")
        if any(not start <= frames[key]["time"] < end for key in ids & read):
            raise ValueError("事件证据时间不在事件内")
        heard = [sounds[k] for k in event["evidence"] if k in sounds]
        if any(not start <= item["start"] < item["end"] <= end for item in heard):
            raise ValueError("事件证据时间不在事件内")
        if heard:
            event["audio"] = heard
        elif event.get("audio"):
            raise ValueError("事件原声需引用核听编号")
        check_output(event, sounds, read)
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
        check_claim(claim, sounds, read)
        if status != "已确认" and not claim.get("reason"):
            raise ValueError("推断或无法确认需说明原因")
    if reply["status"] == "完整通过":
        if reply["gaps"] or any(c["status"] != "已确认" for c in reply["claims"]):
            raise ValueError("仍有未核验项，不可报完整通过")
    elif not reply["gaps"]:
        raise ValueError("请记录缺口及其影响")
    elif reply["status"] == "部分完成" and not cited:
        raise ValueError("缺少支持证据，应报分析受阻")
    from drama import check_drama
    check_drama(reply, frames, run)
    from tutorial import check_steps
    return data, sounds, check_steps(reply, frames)


def text_ledger(run, media):
    path = run / "text.json"
    if not path.exists():
        return {"version": media["version"], "ocr": [], "items": []}
    data = load(path)
    if data["version"] != media["version"] or (media["local_only"] and data["ocr"]):
        raise ValueError("识字记录与本次素材或权限不符")
    return data


def text_coverage(data, frames, run, allowed, reply, supported):
    extracted, failed = set(), set()
    for result in data["ocr"]:
        key = result["id"]
        frame = frames[key]
        if (not allowed[0] <= result["time"] < allowed[1] or result["time"] != frame["time"]
                or result["sha256"] != frame["sha256"] or frame["path"] != f"frames/{key}.png"
                or sha256(run / frame["path"]) != result["sha256"]):
            raise ValueError("识字原帧或范围已变更")
        if result["status"] == "识别候选":
            extracted.add(key)
        else:
            failed.add(key)
    sent, read = (set(reply.get(k, [])) for k in ("ocr_sent", "ocr_read"))
    if not read <= sent <= extracted:
        raise ValueError("已读候选须对应已提取且已提交的 OCR 结果")
    ocr = dict(extracted=sorted(extracted), failed=sorted(failed), sent=sorted(sent),
               read=sorted(read), read_unknown=sorted(sent - read), unsent=sorted(extracted - sent))

    # Seeing OCR output never certifies any glyph in the original frame.
    originals = {key for item in data["items"] for key in item["evidence"]}
    confirmed = {key for c in reply["claims"] if c["status"] == "已确认" for key in c["evidence"]}
    return dict(status=data["status"], source="原帧", ocr=ocr, read=sorted(originals),
                confirmed=sorted(originals & confirmed), supported=sorted(originals & supported))


def finalize(args):
    return record(local_path(args.run), load(local_path(args.answer)))


def fingerprint(run):
    """Detect changed archive records before using them for another request."""
    names = ("media", "index", "coverage", "timeline", "transcript")
    return {name: sha256(path) for name in names if (path := run / (name + ".json")).is_file()}


def record(run, reply):
    if (run / "report.md").exists():
        raise ValueError("已归档，不覆盖此前答复")
    media = load(run / "media.json")
    verify_sources(media)
    coverage = load(run / "coverage.json")
    frames = {frame["id"]: frame for frame in coverage["frames"]}
    if media["local_only"] and (reply["sent"] or reply["read"]):
        raise ValueError("仅本地，禁止提交任何素材")
    transcript, sounds, _ = validate(reply, frames, run, media["range"])
    if "page_index_sha256" in coverage or (run / "pages.json").exists():
        from pages import validate_pages
        validate_pages(run, media, coverage, reply)
    events = sorted(reply["events"], key=lambda event: event["start"])
    supported = set()
    lines = []
    for claim in reply["claims"]:
        ids = claim.get("evidence", [])
        if claim["status"] != "无法确认":
            supported.update(ids)
        lines.append(f"**{claim['status']}** {quoted(claim['answer'])}")
        if claim.get("reason"):
            lines.append(quoted(claim["reason"]))
        if ids:
            lines.append("原片　" + links(ids, frames, sounds))
    text = [{**{k: e[k] for k in ("start", "end", "text", "position")},
             "evidence": [k for k in e["evidence"] if k in frames]}
            for e in events if e.get("text")]
    from audio import coverage as sound_coverage, summary as sound_summary
    usage = {"tokens": "未知", **reply.get("usage", {})}
    words = text_ledger(run, media)
    words.update(items=text, status="按事件记录" if text else "未提取")
    if words["ocr"] and not text:
        words["status"] = ("识别候选" if any(r["status"] == "识别候选" for r in words["ocr"])
                           else "本机 OCR 不可用")
    coverage["text"] = text_coverage(words, frames, run, media["range"], reply, supported)
    coverage["audio"] = sound_coverage(transcript, media["range"], supported)
    coverage["read_unknown"] = sorted(set(reply["sent"]) - set(reply["read"]))
    coverage.update(extra_cost_cny=0, sent=reply["sent"], read=reply["read"],
                    supported=sorted(supported.intersection(frames)),
                    claims=reply["claims"], status=reply["status"], gaps=reply["gaps"], usage=usage)
    start, end = media["range"]
    lines.extend([f"任务状态　{reply['status']}", f"问题　{quoted(media['question'])}",
                  f"原片范围　[{start}, {end}) 秒。只核验已读证据，采样之间可能有遗漏。",
                  f"声音　[核听记录](transcript.json)　{transcript['status']}，未听区间 {coverage['audio']['unheard']}",
                  "缺口与影响　" + quoted("、".join(reply["gaps"]) or "无已知关键缺口"),
                  f"本地存档 {len(frames)} 帧，提交 {len(reply['sent'])} 帧，确认读取 {len(reply['read'])} 帧。",
                  "工具　" + quoted("，".join(media["tools"].values())),
                  "本地脚本新增费用 0 元。可见用量　" + quoted(json.dumps(usage, ensure_ascii=False)),
                  "[时间线](timeline.md) · [覆盖记录](coverage.json) · [素材版本](media.json)"])
    if words["ocr"]:
        ocr = coverage["text"]["ocr"]
        lines.append(f"[识字记录](text.json)　提取 {len(ocr['extracted'])} 帧，失败 {len(ocr['failed'])} 帧，"
                     f"提交 {len(ocr['sent'])} 帧，已读 {len(ocr['read'])} 帧，读取未知 {len(ocr['read_unknown'])} 帧。"
                     "候选仅供检索，原文须回查原帧。")
    lines.extend(sound_summary(transcript))
    if "follow_up_id" in media:
        from reuse import summary
        lines.extend(summary(run, media, coverage))
    from review import supplement
    if "pagination" in coverage:
        pagination = coverage["pagination"]
        lines.append(f"[拼图索引](pages.json)　未读 {len(pagination['unread'])} 格，"
                     f"缺页 {len(pagination['missing_pages'])} 面。")
    lines.extend(supplement(run, media, reply))
    save(run / "timeline.json", events)
    save(run / "text.json", words)
    save(run / "transcript.json", transcript)
    save(run / "coverage.json", coverage)
    save(run / "fingerprint.json", fingerprint(run))
    (run / "timeline.md").write_text(chronology(events, frames, media["range"], sounds), encoding="utf-8")
    path = run / "report.md"
    path.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return {"run": str(run), "report": str(path), "status": reply["status"]}
