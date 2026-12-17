"""Exercise the public CLI on controlled video. Requires ffmpeg and ffprobe."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "skills/video-analysis/scripts/video.py"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class LocalVideo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.library = root / "library"
        self.video = root / "重复出现红色.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=64x48:r=4:d=4",
            "-vf", "drawbox=c=red:t=fill:enable='lt(mod(t,2),1)'", "-c:v", "mpeg4",
            self.video], check=True)
        self.original = hashlib.sha256(self.video.read_bytes()).hexdigest()

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, CLI, *args], capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def prepare(self, *args, **kwargs):
        return self.cli("prepare", self.video, "--archive", self.library, *args, **kwargs)

    def test_only_last_pair_of_red_and_blue_frames_is_retained(self):
        result = self.prepare("--last", "2")
        run = Path(result["run"])
        media = read(run / "media.json")
        self.assertEqual(media["sha256"], self.original)
        self.assertEqual(media["duration"], 4)
        self.assertEqual(media["range"], [2, 4])
        self.assertTrue(media["streams"][0]["time_base"])
        self.assertEqual(media["streams"][0]["codec_type"], "video")
        self.assertIsNone(media["subtitle"])
        frames = read(run / "coverage.json")["frames"]
        self.assertEqual([f["time"] for f in frames], [2, 3])
        self.assertEqual(len(list(run.rglob("*.png"))), 2)
        for frame, color in zip(frames, [0, 2]):
            pixels = subprocess.check_output([
                "ffmpeg", "-v", "error", "-i", run / frame["path"],
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
            self.assertGreater(pixels[color], 240)
        self.assertEqual(hashlib.sha256(self.video.read_bytes()).hexdigest(), self.original)
        self.assertFalse(list(self.library.rglob("*.mp4")))

    def test_bounded_recheck_uses_actual_pts_and_rejects_bad_ranges(self):
        for bounds in [("--last", "5"), ("--start", "0", "--end", "nan"),
                       ("--start", "1", "--end", "1")]:
            self.assertIn("范围", self.prepare(*bounds, ok=False)["error"])
        result = self.prepare("--start", "1.1", "--end", "2.61", "--step", "0.5")
        run = Path(result["run"])
        self.cli("extract", run, "--start", "1.2", "--end", "1.8", "--step", "0")
        prior = read(run / "coverage.json")
        self.assertEqual([f["time"] for f in prior["frames"]], [1.25, 1.75, 2.25, 1.25, 1.5, 1.75])
        for start, end in [("0.9", "2"), ("2.5", "2.62"), ("1.1", "1.11")]:
            self.cli("extract", run, "--start", start, "--end", end, ok=False)
        self.video.write_bytes(b"unreadable")
        self.cli("extract", run, "--start", "1.5", "--end", "2", ok=False)
        self.assertEqual(read(run / "coverage.json"), prior)
        self.assertEqual(self.prepare(ok=False)["status"], "分析受阻")

    def test_final_report_links_agent_answer_to_read_in_range_evidence(self):
        run = Path(self.prepare("--last", "2", "--question", "第 2 秒什么颜色？")["run"])
        a, b = [f["id"] for f in read(run / "coverage.json")["frames"]]
        event = {"start": 2, "end": 2.1, "subject": "屏幕", "change": "显示红色",
                 "text": "示例", "position": "中央", "evidence": [a]}
        claim = {"status": "已确认", "answer": "画面为红色", "evidence": [a]}
        answer = {"sent": [a,b], "read": [a], "events": [event], "claims": [claim],
                  "gaps": [], "status": "完整通过"}
        path = run.parent / "answer.json"
        path.write_text(json.dumps(answer), encoding="utf-8")
        result = self.cli("finalize", run, path)
        self.assertEqual(result["status"], "完整通过")
        report = Path(result["report"]).read_text(encoding="utf-8")
        self.assertIn("画面为红色", report.splitlines()[0])
        for field in ["完整通过", "已确认", "原片", "2", "frames/" + a + ".png", "ffmpeg", "未知"]:
            self.assertIn(field, report)
        self.assertEqual(read(run / "timeline.json")[0]["subject"], "屏幕")
        self.assertEqual(read(run / "text.json")["items"][0]["position"], "中央")
        self.assertEqual(read(run / "transcript.json")["status"], "无音轨")
        coverage = read(run / "coverage.json")
        self.assertEqual(coverage["read"], [a])
        self.assertEqual(coverage["sent"], [a,b])
        self.assertEqual(coverage["supported"], [a])
        self.cli("finalize", run, path, ok=False)
        self.assertEqual(Path(result["report"]).read_text(encoding="utf-8"), report)

    def test_evidence_and_gaps_bound_the_result(self):
        run = Path(self.prepare("--last", "2")["run"])
        a, b = [f["id"] for f in read(run / "coverage.json")["frames"]]
        event = {"start": 2, "end": 2.2, "subject": "屏幕", "change": "红色", "evidence": [a]}
        claim = {"status": "已确认", "answer": "红色", "evidence": [a]}
        answer = {"sent": [a], "read": [a], "events": [event], "claims": [claim],
                  "gaps": [], "status": "完整通过"}
        path = run.parent / "answer.json"
        for change in ({"read": []}, {"sent": []}, {"gaps": ["漏看，无法判定"]},
                       {"events": [dict(event, start=0)]},
                       {"events": [dict(event, start=3, end=3.4)]},
                       {"claims": [dict(claim, evidence=[b])]}, {"claims": []},
                       {"claims": [dict(claim, evidence=[])]}):
            path.write_text(json.dumps(answer | change), encoding="utf-8")
            self.cli("finalize", run, path, ok=False)
            self.assertFalse((run / "report.md").exists())
        path.write_text(json.dumps(answer), encoding="utf-8")
        (run / "frames" / (a + ".png")).write_bytes(b"changed")
        self.cli("finalize", run, path, ok=False)
        self.assertFalse((run / "report.md").exists())
