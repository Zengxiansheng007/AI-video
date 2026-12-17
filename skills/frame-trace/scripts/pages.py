"""Build paginated comic previews without equating extraction with reading."""
import argparse
from bisect import bisect_left
from difflib import SequenceMatcher
import json
import os
import re
import subprocess
import sys

from evidence import check_range, load, save, text_ledger
from media import local_path, media_tool, sample, sha256, verify_sources
from review import frame_in
from video import staging

CAPACITY = 15


def draw(run, cells, destination):
    # The PNG pipe keeps arbitrary paths out of filter expressions.
    command = [media_tool("ffmpeg"), "-v", "error", "-nostdin", "-n", "-f", "png_pipe", "-i", "pipe:0",
               "-vf", "scale=300:320:force_original_aspect_ratio=decrease,"
               "pad=300:320:(ow-iw)/2:(oh-ih)/2,setsar=1,"
               "tile=5x3:padding=3:margin=3:color=gray", "-frames:v", "1", destination]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as proc:
        for cell in cells:
            proc.stdin.write((run / cell["path"]).read_bytes())
        proc.stdin.close()
    if proc.returncode or not destination.is_file():
        raise ValueError("拼图生成失败，请回看原帧")


def build(run, media, args):
    index = load(run / "index.json")
    if (index["version"], index["range"]) != (media["version"], media["range"]):
        raise ValueError("索引版本或范围不符")
    if (run / "pages.json").exists() or (run / "report.md").exists():
        raise ValueError("不覆盖既有分页或归档")
    coverage = load(run / "coverage.json")
    frames = {f["time"]: f for f in coverage["frames"]}
    pts = index["pts"]
    times = sorted(frames.keys() | {c["time"] for c in index["candidates"]} | {pts[0], pts[-1]})
    if len(times) > 450:
        raise ValueError("候选超过 30 面，请按原片时间分段建档并核对交界")
    # Prioritize high-contrast transitions. Audit all other candidates separately.
    threshold = max(12, max(index["scores"]) * 0.55)
    primary, audit = [], []
    for number, t in enumerate(times, 1):
        i = bisect_left(pts, t)
        if i == len(pts) or pts[i] != t or not media["range"][0] <= t < media["range"][1]:
            raise ValueError("候选超出范围或不在本次索引")
        if t in frames:
            frame_in(run, frames[t]["id"], media["range"])
        else:
            start = (pts[i - 1] + t) / 2 if i else media["range"][0]
            end = (pts[i + 1] + t) / 2 if i + 1 < len(pts) else media["range"][1]
            bounds = check_range(start, end, media["range"])
            with staging(run) as work:
                frame, = sample(media, work, start, end, 0, len(coverage["frames"]))
                target = run / frame["path"]
                if frame["time"] != t or target.exists() or target.resolve() != target:
                    raise ValueError("无法定位或保存候选原帧")
                (work / target.name).rename(target)
            frames[t] = frame
            coverage["frames"].append(frame)
            coverage["samples"].append({"range": bounds, "step": 0})
            save(run / "coverage.json", coverage)
        tier = primary if i == 0 or index["scores"][i] >= threshold else audit
        tier.append(dict(frames[t], index=number, frame_index=i))
    pages = []
    with staging(run) as work:
        for kind, cells in [("主候选", primary), ("补查", audit)]:
            for offset in range(0, len(cells), CAPACITY):
                number = len(pages) + 1
                group = [dict(c, slot=j) for j, c in enumerate(cells[offset:offset+CAPACITY], 1)]
                name = f"sheet-{number:04}.png"
                draw(run, group, work / name)
                pages.append({"kind": kind, "number": number, "path": name, "first": group[0]["time"],
                              "last": group[-1]["time"], "cells": group, "sha256": sha256(work / name)})
        verify_sources(media)
        for page in pages:
            (work / page["path"]).rename(run / page["path"])
    save(run / "pages.json", {"version": media["version"], "range": media["range"], "pages": pages})
    coverage["page_index_sha256"] = sha256(run / "pages.json")
    save(run / "coverage.json", coverage)
    return {"pages": len(pages), "cells": len(times), "index": "pages.json"}


def validate_pages(run, media, coverage, reply):
    if sha256(run / "pages.json") != coverage["page_index_sha256"]:
        raise ValueError("分页索引有缺失或已更改")
    manifest = load(run / "pages.json")
    if (manifest["version"], manifest["range"]) != (media["version"], media["range"]):
        raise ValueError("分页版本或范围不符")
    pages = manifest["pages"]
    ids = [c["id"] for p in pages for c in p["cells"]]
    sent, read = (set(reply.get(k, [])) for k in ("sheet_sent", "sheet_read"))
    originals = set(reply["read"])
    if not read <= sent <= set(ids) or not originals <= set(reply["sent"]):
        raise ValueError("已读须对应已提交的原图或拼图格")
    for event in reply.get("events", []):
        if event.get("text") and (not set(event["evidence"]) & originals or not event.get("position")):
            raise ValueError("逐字项须附已读原帧及文字位置")
    unseen = [p["number"] for p in pages if not any(c["id"] in sent for c in p["cells"])]
    missing = []
    for page in pages:
        path = run / f"sheet-{page['number']:04}.png"
        if (page["path"] != path.name or path.resolve() != path or not path.is_file()
                or sha256(path) != page["sha256"]):
            missing.append(page["number"])
            read.difference_update(c["id"] for c in page["cells"])
    for key in originals:
        frame_in(run, key, media["range"])
    unread = [key for key in ids if key not in read | originals]
    result = {"missing_pages": missing, "unseen_pages": unseen, "unread": unread, "sheet_sent": sorted(sent),
              "sheet_read": sorted(read), "sheet_read_unknown": sorted(sent - read)}
    if unread and (reply["status"] == "完整通过" or not reply.get("gaps")):
        raise PageGap(result)
    coverage["pagination"] = result
    return result


class PageGap(ValueError):
    def __init__(self, details):
        self.details = details
        super().__init__("存在未读格，请补看原图或记录缺口，不能报完整通过")


def check(run, media, args):
    return validate_pages(run, media, load(run / "coverage.json"), load(local_path(args.answer)))


# Fixed program. Pass only a validated original PNG as data, never as a command.
WIN_OCR = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
$method = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Get-OcrOperationResult($operation, [Type]$type) {
    $task = $method.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
$lang = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages |
    Where-Object LanguageTag -eq 'zh-Hans-CN' | Select-Object -First 1
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
$file = Get-OcrOperationResult ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:FRAME_PNG)) ([Windows.Storage.StorageFile])
$stream = Get-OcrOperationResult ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
$decoder = Get-OcrOperationResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Get-OcrOperationResult ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Get-OcrOperationResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
@{lines=@($result.Lines | ForEach-Object { $_.Text })} | ConvertTo-Json -Compress
$bitmap.Dispose()
$stream.Dispose()
"""


def ocr(run, media, args):
    if (run / "report.md").exists():
        raise ValueError("已归档，无法追加识字记录")
    frame, path = frame_in(run, args.frame, media["range"])
    ledger = text_ledger(run, media)
    data = {"id": args.frame, "time": frame["time"], "sha256": frame["sha256"],
            "tool": "Windows.Media.Ocr zh-Hans-CN"}
    try:
        process = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", WIN_OCR],
                                 env={**os.environ, "FRAME_PNG": str(path)}, check=True,
                                 timeout=30, encoding="utf-8", capture_output=True)
        lines = json.loads(process.stdout)["lines"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        data.update(status="本机 OCR 不可用")
    else:
        data.update(status="识别候选", lines=lines)
    verify_sources(media)
    frame_in(run, args.frame, media["range"])
    ledger["ocr"].append(data)
    save(run / "text.json", ledger)
    return data


def glyphs(raw):
    """Keep 1-based positions in the original, including the gap after its last character."""
    positions = [i for i, char in enumerate(raw, 1) if not char.isspace()]
    return "".join(raw.split()), positions + [len(raw) + 1]


def compare_line(text, text_at, raw):
    candidate, ocr_at = glyphs(raw)
    matcher = SequenceMatcher(None, text, candidate, autojunk=False)
    # A possible speaker label should not swallow a disagreement on the first spoken glyph.
    prefix = ""
    label = re.match(r"[^\W\d_]+[：:](?=.)", text)
    if label:
        body = SequenceMatcher(None, text[label.end():], candidate, autojunk=False)
        if body.ratio() > matcher.ratio():
            prefix, text, matcher = label.group(), text[label.end():], body
    differences = [
        {"text_at": text_at[len(prefix) + i], "text": text[i:j],
         "ocr_at": ocr_at[k], "ocr": candidate[k:end]}
        for tag, i, j, k, end in matcher.get_opcodes() if tag != "equal"
    ]
    return dict(ocr=raw, prefix=prefix, differences=differences, similarity=matcher.ratio())


def compare(run, media, args):
    text, text_at = glyphs(args.text)
    if not text:
        raise ValueError("请输入待核原文")
    frame, _ = frame_in(run, args.frame, media["range"])
    candidates = []
    for record, result in enumerate(text_ledger(run, media)["ocr"], 1):
        if result["id"] != args.frame:
            continue
        if result["time"] != frame["time"] or result["sha256"] != frame["sha256"]:
            raise ValueError("识字原帧或范围已变更")
        if result["status"] != "识别候选":
            continue
        if not isinstance(result["lines"], list):
            raise ValueError("识字候选行格式有误")
        for line, raw in enumerate(result["lines"], 1):
            if raw.strip():
                candidates.append(dict(record=record, line=line, **compare_line(text, text_at, raw)))
    candidates.sort(key=lambda c: -c["similarity"])
    return dict(status="待复核" if candidates else "无识别候选",
                id=args.frame, time=frame["time"], path=frame["path"],
                text=args.text, candidates=candidates,
                review="请回看原图，局部放大分歧字及相邻字，核对偏旁和漏字。OCR 不能判定正误。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    build_cmd = commands.add_parser("build")
    build_cmd.add_argument("run")
    build_cmd.set_defaults(func=build)
    audit = commands.add_parser("check")
    audit.add_argument("run")
    audit.add_argument("answer")
    audit.set_defaults(func=check)
    recognize = commands.add_parser("ocr")
    recognize.add_argument("run")
    recognize.add_argument("--frame", required=True)
    recognize.set_defaults(func=ocr)
    comparison = commands.add_parser("compare")
    comparison.add_argument("run")
    comparison.add_argument("--frame", required=True)
    comparison.add_argument("--text", required=True)
    comparison.set_defaults(func=compare)
    args = parser.parse_args()
    try:
        run = local_path(args.run)
        media = load(run / "media.json")
        if media["local_only"]:
            raise ValueError("仅本地，禁止返回内容")
        check_range(*media["range"], [0, media["duration"]])
        verify_sources(media)
        result = args.func(run, media, args)
    except PageGap as exc:
        print(json.dumps({"status": "分析受阻", "error": str(exc), **exc.details}, ensure_ascii=False))
        return 2
    except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError) as exc:
        message = str(exc) if type(exc) is ValueError else "档案、素材或工具不可用"
        print(json.dumps({"status": "分析受阻", "error": message}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
