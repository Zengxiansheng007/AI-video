"""Public pagination and evidence checks with synthetic, frame-accurate media."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/video-analysis/scripts"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class ComicPages(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "src").mkdir()
        self.video = self.root / "src" / "原片.mkv"
        # 18 distinct states with the same black background. One-frame last panel.
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x96:r=4:d=8.75",
            "-vf", "drawbox=x=12:y=10:w=5:h=9:c=white:t=fill:enable='eq(mod(n,4),2)+eq(mod(n,4),3)'",
            "-c:v", "ffv1", self.video], check=True)

    def cli(self, command, *args, ok=True):
        script = {"prepare": "video", "scan": "timeline", "finalize": "video"}.get(command, "pages")
        p = subprocess.run([sys.executable, SCRIPTS / (script + ".py"), command, *args],
                           capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode == 0, ok, p.stderr + p.stdout)
        return json.loads(p.stdout)

    def prepare(self, *args):
        run = Path(self.cli("prepare", self.video, "--archive", self.root / "out", *args)["run"])
        self.cli("scan", run)
        return run

    def with_ocr(self, *lines):
        run = self.prepare("--last", "2")
        frames = load(run / "coverage.json")["frames"]
        ledger = {"version": load(run / "media.json")["version"], "items": [], "ocr": []}
        # Fixed OCR observations make the CLI test independent of installed language packs.
        for frame, candidates in zip(frames, [lines, ["小陶：我们明早启程"]]):
            ledger["ocr"].append(dict(id=frame["id"], time=frame["time"], sha256=frame["sha256"],
                                      tool="Windows.Media.Ocr zh-Hans-CN", status="识别候选",
                                      lines=candidates))
        (run / "text.json").write_text(json.dumps(ledger), encoding="utf-8")
        return run, frames[0]

    def test_compare_locates_a_homophone_on_the_requested_frame_without_confirming_it(self):
        run, frame = self.with_ocr("其他文字", "我 们 明 早 起 程")
        before = {p: p.read_bytes() for p in run.glob("*.json")}
        result = self.cli("compare", run, "--frame", frame["id"], "--text", "小陶：我们明早启程")
        self.assertEqual(result["status"], "待复核")
        self.assertEqual((result["path"], result["time"]), (frame["path"], 6.75))
        self.assertIn("原图", result["review"])
        row = result["candidates"][0]
        self.assertEqual((row["line"], row["ocr"]), (2, "我 们 明 早 起 程"))
        self.assertIn({"text_at": 8, "text": "启", "ocr_at": 9, "ocr": "起"}, row["differences"])
        self.assertEqual(before, {p: p.read_bytes() for p in run.glob("*.json")})

    def test_compare_blocks_stale_or_unauthorized_evidence_before_returning_any_text(self):
        run, frame = self.with_ocr("禁止泄露的候选")

        def blocked():
            result = self.cli("compare", run, "--frame", frame["id"], "--text", "待核原文", ok=False)
            self.assertEqual(result["status"], "分析受阻")
            self.assertEqual(set(result), {"status", "error"})

        ledger = load(run / "text.json")
        media = load(run / "media.json")
        for name, reason, changed in [
            ("text", "hash", dict(ledger, ocr=ledger["ocr"] + [dict(ledger["ocr"][0], sha256="bad")])),
            ("text", "time", dict(ledger, ocr=[dict(ledger["ocr"][0], time=media["range"][1])])),
            ("text", "lines", dict(ledger, ocr=[dict(ledger["ocr"][0], lines="损坏记录")])),
            ("text", "version", dict(ledger, version="other")),
            ("media", "range", dict(media, range=[7, 8])),
            ("media", "permission", dict(media, local_only=True)),
        ]:
            path = run / (name + ".json")
            original = path.read_bytes()
            path.write_text(json.dumps(changed), encoding="utf-8")
            with self.subTest(reason=reason):
                blocked()
            path.write_bytes(original)
        image = run / frame["path"]
        original = image.read_bytes()
        image.write_bytes(b"changed frame")
        blocked()
        image.write_bytes(original)
        self.video.write_bytes(b"changed version")
        blocked()

    def test_compare_needs_nonempty_text_and_an_actual_ocr_line(self):
        run, frame = self.with_ocr("   ")
        ledger = load(run / "text.json")
        command = ("compare", run, "--frame", frame["id"], "--text")
        for status in ("识别候选", "本机 OCR 不可用", None):
            if status:
                ledger["ocr"][0]["status"] = status
                (run / "text.json").write_text(json.dumps(ledger), encoding="utf-8")
            else:
                (run / "text.json").unlink()
            with self.subTest(status=status):
                result = self.cli(*command, "风向")
                self.assertEqual(result["status"], "无识别候选")
                self.assertEqual(result["candidates"], [])
                self.assertIn("原图", result["review"])
        self.cli(*command, "   ", ok=False)

    def test_compare_separates_a_possible_speaker_prefix_from_a_changed_first_character(self):
        run, frame = self.with_ocr("老师", "再 等 一 下", "在 等 一 下")
        result = self.cli("compare", run, "--frame", frame["id"], "--text", "值班老师：在等一下")
        self.assertEqual(result["status"], "待复核")
        same, near = result["candidates"][:2]
        self.assertEqual((same["line"], same["differences"]), (3, []))
        self.assertEqual(near["prefix"], "值班老师：")
        self.assertEqual(near["differences"], [
            {"text_at": 6, "text": "在", "ocr_at": 1, "ocr": "再"}])

    def test_direct_report_does_not_hide_unread_pages(self):
        run = self.prepare()
        self.cli("build", run)
        frames = load(run / "coverage.json")["frames"]
        key = frames[0]["id"]
        answer = self.root / "report-input.json"
        packet = dict(sent=[key], read=[key], gaps=[], status="完整通过",
                      claims=[dict(answer="开头黑底", status="已确认", evidence=[key])],
                      events=[dict(subject="背景", change="黑底", start=0, end=0.5,
                                   evidence=[key])])
        answer.write_text(json.dumps(packet), encoding="utf-8")
        self.cli("finalize", run, answer, ok=False)
        self.assertFalse((run / "report.md").exists())
        packet.update(status="部分完成", gaps=["只核对首格，不能确认片尾"])
        answer.write_text(json.dumps(packet), encoding="utf-8")
        self.cli("finalize", run, answer)
        check = load(run / "coverage.json")["pagination"]
        self.assertEqual(len(check["unread"]), 17)

    def test_pages_keep_blank_returns_small_changes_and_one_frame_tail(self):
        run = self.prepare()
        result = self.cli("build", run)
        first, second = load(run / "pages.json")["pages"]
        self.assertEqual(result["pages"], 2)
        self.assertEqual([p["number"] for p in (first, second)], [1, 2])
        self.assertEqual((first["first"], first["last"]), (0, 7))
        self.assertEqual((second["first"], second["last"]), (7.5, 8.5))
        self.assertEqual([c["slot"] for c in second["cells"]], [1, 2, 3])
        cells = first["cells"] + second["cells"]
        self.assertEqual([c["time"] for c in cells], [i/2 for i in range(18)])
        self.assertEqual([c["index"] for c in cells], list(range(1, 19)))
        self.assertEqual([c["frame_index"] for c in cells], list(range(0, 35, 2)))
        for page in (first, second):
            self.assertTrue((run / page["path"]).is_file())
        self.assertTrue(all((run / cell["path"]).is_file() for cell in cells))
        coverage = load(run / "coverage.json")
        self.assertEqual(coverage["sent"], [])
        self.assertEqual(coverage["read"], [])

    def test_weak_change_is_indexed_separately_and_missing_sheet_needs_recheck(self):
        # A one-frame weak gray glyph cannot disappear behind dominant white flashes.
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x96:r=4:d=2",
            "-vf", "drawbox=x=10:y=10:w=8:h=10:c=white:t=fill:enable='eq(n,2)',"
            "drawbox=x=50:y=10:w=8:h=10:c=0x404040:t=fill:enable='eq(n,5)'",
            "-c:v", "ffv1", self.video], check=True)
        run = self.prepare("--start", "0.25")
        self.cli("build", run)
        primary, extras = load(run / "pages.json")["pages"]
        self.assertEqual([c["time"] for c in primary["cells"]], [0.25, 0.5, 0.75])
        self.assertEqual([c["time"] for c in extras["cells"]], [1.25, 1.5, 1.75])
        answer = self.root / "reply.json"
        ids = [c["id"] for c in primary["cells"]]
        unread = [c["id"] for c in extras["cells"]]
        reply = {"sheet_sent": ids, "sheet_read": ids, "read": [], "sent": [], "status": "完整通过"}
        answer.write_text(json.dumps(reply), encoding="utf-8")
        result = self.cli("check", run, answer, ok=False)
        self.assertEqual(result["unread"], unread)
        self.assertEqual(result["unseen_pages"], [2])
        reply["status"] = "部分完成"
        reply["gaps"] = ["未见后页，片尾不明"]
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.assertEqual(self.cli("check", run, answer)["unread"], unread)
        reply.update(status="完整通过", gaps=[], sent=unread, read=unread)
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.assertEqual(self.cli("check", run, answer)["unread"], [])
        self.assertEqual(load(run / "coverage.json")["read"], [])

    def test_deleted_page_cannot_pass_as_read_or_be_hidden_by_truncating_manifest(self):
        run = self.prepare()
        self.cli("build", run)
        manifest = load(run / "pages.json")
        first, last = manifest["pages"]
        ids = [c["id"] for p in manifest["pages"] for c in p["cells"]]
        reply = {"sheet_sent": ids, "sheet_read": ids, "read": [], "sent": [], "status": "完整通过"}
        answer = self.root / "reply.json"
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.cli("check", run, answer)
        (run / last["path"]).unlink()
        result = self.cli("check", run, answer, ok=False)
        self.assertEqual(result["missing_pages"], [2])
        reply.update(sheet_sent=ids[:15], sheet_read=ids[:15], sent=ids[15:], read=ids[15:])
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.assertEqual(self.cli("check", run, answer)["unread"], [])
        (run / last["cells"][0]["path"]).write_bytes(b"bad frame")
        self.cli("check", run, answer, ok=False)
        manifest["pages"] = [first]
        (run / "pages.json").write_text(json.dumps(manifest), encoding="utf-8")
        reply.update(read=[], sent=[])
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.cli("check", run, answer, ok=False)

    def test_ocr_is_only_a_hint_and_rejects_changed_frames_and_local_only_runs(self):
        run = self.prepare("--last", "1")
        frame = load(run / "coverage.json")["frames"][0]
        key = frame["id"]
        result = self.cli("ocr", run, "--frame", key)
        self.assertIn(result["status"], ["识别候选", "本机 OCR 不可用"])
        self.assertEqual(result["time"], 7.75)
        self.assertEqual(load(run / "coverage.json")["read"], [])
        (run / frame["path"]).write_bytes(b"changed")
        self.cli("ocr", run, "--frame", key, ok=False)
        self.cli("prepare", self.video, "--archive", self.root / "private", "--local-only")
        private = next((self.root / "private").rglob("media.json")).parent
        self.cli("ocr", private, "--frame", key, ok=False)
        self.cli("build", private, ok=False)
        self.video.write_bytes(b"other")
        self.cli("build", run, ok=False)

    def test_unquoted_ocr_is_preserved_separately_from_reading_and_confirming_text(self):
        run = self.prepare("--last", "4")
        first, second, third, fourth = [f["id"] for f in load(run / "coverage.json")["frames"]]
        results = [self.cli("ocr", run, "--frame", key) for key in (first, second, third)]
        self.assertEqual(load(run / "text.json")["ocr"], results)
        extracted = [r["id"] for r in results if r["status"] == "识别候选"]
        answer = self.root / "reply.json"
        packet = dict(sent=[fourth], read=[fourth], status="部分完成", gaps=["漏字未查明"],
                      events=[dict(subject="标记", change="字形变化", start=7.75, end=8.75,
                                   position="左上", text="甲", evidence=[fourth])],
                      claims=[dict(answer="甲", status="已确认", evidence=[fourth])],
                      ocr_sent=extracted[:2], ocr_read=[fourth])
        answer.write_text(json.dumps(packet), encoding="utf-8")
        self.cli("finalize", run, answer, ok=False)
        packet["ocr_read"] = extracted[:1]
        answer.write_text(json.dumps(packet), encoding="utf-8")
        self.cli("finalize", run, answer)
        archive = load(run / "text.json")
        self.assertEqual(archive["ocr"], results)
        self.assertEqual([item["text"] for item in archive["items"]], ["甲"])
        text = load(run / "coverage.json")["text"]
        self.assertEqual(text["ocr"]["extracted"], extracted)
        self.assertEqual(text["ocr"]["sent"], extracted[:2])
        self.assertEqual(text["ocr"]["read"], extracted[:1])
        self.assertEqual(text["ocr"]["read_unknown"], extracted[1:2])
        self.assertEqual(text["ocr"]["unsent"], extracted[2:])
        self.assertEqual(text["ocr"]["failed"], [r["id"] for r in results if r["id"] not in extracted])
        self.assertEqual(text["confirmed"], [fourth])
        self.assertEqual(text["supported"], [fourth])
        self.cli("ocr", run, "--frame", fourth, ok=False)

    def test_truncating_the_submitted_sheet_to_15_does_not_mark_original_text_as_read(self):
        run = self.prepare()
        self.cli("build", run)
        first, last = load(run / "pages.json")["pages"]
        sheet = [c["id"] for c in first["cells"]]
        other = [c["id"] for c in last["cells"]]
        answer = self.root / "partial.json"
        reply = {"sheet_sent": sheet, "sheet_read": sheet, "sent": [], "read": [], "status": "完整通过"}
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.assertEqual(self.cli("check", run, answer, ok=False)["unread"], other)
        reply["sheet_read"] = sheet + other
        reply["sheet_sent"] = sheet[:15]
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.cli("check", run, answer, ok=False)
        reply.update(sheet_sent=sheet + other, sheet_read=sheet + other)
        reply["events"] = [{"text": "甲", "position": "左侧", "evidence": [other[0]]}]
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.cli("check", run, answer, ok=False)
        reply.update(sent=[other[0]], read=[other[0]])
        answer.write_text(json.dumps(reply), encoding="utf-8")
        self.assertEqual(self.cli("check", run, answer)["unread"], [])
