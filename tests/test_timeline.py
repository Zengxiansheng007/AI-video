"""Public CLI checks on a short video, including single-frame inserts."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/video-analysis/scripts"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Timeline(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "src").mkdir()
        self.video = self.root / "src" / "视频.mkv"
        # Same background, short insert at 0.25 and 2.25, action across 2, different last frame.
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x96:r=4:d=3",
            "-f", "lavfi", "-i", "sine=d=3", "-vf",
            "drawbox=x=10:y=10:w=4:h=6:c=white:t=fill:enable='eq(mod(n,8),1)',"
            "drawbox=x=60:y=60:w=16:h=16:c=blue:t=fill:enable='between(n,7,8)',"
            "drawbox=c=red:t=fill:enable='eq(n,11)'",
            "-c:v", "ffv1", "-c:a", "pcm_s16le", self.video], check=True)

    def cli(self, command, *args, ok=True):
        script = "timeline.py" if command in ("scan", "find") else "video.py"
        proc = subprocess.run([sys.executable, SCRIPTS / script, command, *args],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode == 0, ok, proc.stderr + proc.stdout)
        return json.loads(proc.stdout)

    def prepare(self, *args):
        return Path(self.cli("prepare", self.video, "--archive", self.root / "out", *args)["run"])

    def test_scan_finds_short_inserts_on_both_sides_of_a_segment_and_final_frame(self):
        run = self.prepare()
        self.cli("scan", run, "--segment", "2")
        index = read(run / "index.json")
        candidates = {c["time"]: c for c in index["candidates"]}
        self.assertEqual(index["range"], [0, 3])
        for time in (0, 0.25, 0.5, 1.75, 2, 2.25, 2.5, 2.75):
            self.assertIn(time, candidates)
        self.assertEqual(candidates[2]["before"], 1.75)
        self.assertEqual(candidates[2]["after"], 2.25)
        self.assertEqual(candidates[0.25]["before"], 0)
        self.assertIsNone(candidates[2.75]["after"])
        # Navigation does not produce a frame dump or claim anyone read it.
        self.assertEqual(len(list(run.rglob("*.png"))), 3)
        self.assertEqual(read(run / "coverage.json")["read"], [])

    def test_focus_records_permitted_context_but_last_only_stays_within_bounds(self):
        run = self.prepare("--last", "1.5")
        self.cli("scan", run, "--focus", "0", "2", ok=False)
        self.cli("scan", run, "--focus", "1.75", "2.5")
        index = read(run / "index.json")
        self.assertEqual(index["pts"], [1.5, 1.75, 2, 2.25, 2.5, 2.75])
        self.assertEqual(index["focus"], [1.75, 2.5])
        self.assertEqual(index["context"], [[1.5, 1.75], [2.5, 3]])
        self.assertIsNone(index["candidates"][0]["before"])
        self.cli("scan", run, ok=False)
        self.assertEqual(read(run / "index.json"), index)

    def archive(self, run, unread=(), gaps=(), skipped=()):
        self.cli("scan", run, "--segment", "2")
        frames = {item["time"]: item["id"] for item in read(run / "coverage.json")["frames"]
                  if item["time"] not in skipped}
        events = [{"start": 1.75, "end": 2.25, "subject": "中央", "change": "出现蓝块，持续到下一段",
                   "tags": ["蓝块"], "basis": "交界两侧可见", "uncertainty": "原因不明",
                   "evidence": [frames[1.75], frames[2]]}]
        for time in (2.25, 0.25):
            if time in frames and time not in unread:
                events.append({"start": time, "end": time + 0.25, "subject": "左上角",
                               "change": "白点闪现", "tags": ["闪现"], "evidence": [frames[time]]})
        reply = {"sent": list(frames.values()), "read": [v for t, v in frames.items() if t not in unread],
                 "events": events, "gaps": gaps, "status": "部分完成" if gaps else "完整通过",
                 "claims": [{"answer": "发生过闪现", "status": "已确认", "evidence": events[1]["evidence"]}]}
        path = self.root / "reply.json"
        path.write_text(json.dumps(reply), encoding="utf-8")
        self.cli("finalize", run, path)

    def test_omitted_cross_segment_detail_links_to_both_frames_and_preserves_unknowns(self):
        run = self.prepare("--step", "0")
        self.archive(run, unread=[0.25], gaps=["缺页，片头闪现未确认"])
        result = self.cli("find", run, "--text", "蓝块")
        event, = result["events"]
        self.assertEqual([frame["time"] for frame in event["frames"]], [1.75, 2])
        self.assertTrue(all((run / f["path"]).is_file() for f in event["frames"]))
        self.assertEqual(event["uncertainty"], "原因不明")
        self.assertEqual(result["coverage"]["read_unknown"], [0.25])
        self.assertEqual(result["coverage"]["supported"], [2.25])
        self.assertEqual(result["coverage"]["search_only"], [[0.25, 0.5]])
        self.assertEqual(result["coverage"]["audio"]["status"], "有轨未听")
        self.assertIn("缺页，片头闪现未确认", result["coverage"]["gaps"])

    def test_first_only_and_never_need_explicit_semantic_and_visual_review(self):
        run = self.prepare("--step", "0")
        self.archive(run)
        actual = self.cli("find", run, "--event", "闪现", "--checked")
        self.assertEqual([e["start"] for e in actual["events"]], [0.25, 2.25])
        self.assertEqual(actual["decision"]["first"], 0.25)
        self.assertEqual(actual["decision"]["unique"], "否")
        self.assertEqual(actual["decision"]["never"], "否")
        absent = self.cli("find", run, "--event", "黄块", "--checked")
        self.assertEqual(absent["decision"]["never"], "是")
        no_review = self.cli("find", run, "--event", "黄块")
        self.assertEqual(no_review["decision"]["never"], "无法确认")

    def test_missing_opening_with_or_without_explicit_gap_limits_exclusivity(self):
        for args, unread in [(("--last", "1.5"), []), ((), [0.25])]:
            with self.subTest(args=args):
                run = self.prepare("--step", "0", *args)
                self.archive(run, unread=unread)
                result = self.cli("find", run, "--event", "闪现", "--checked")
                self.assertEqual(result["decision"]["earliest_evidence"], 2.25)
                self.assertEqual(result["decision"]["first"], "无法确认")
                self.assertEqual(result["decision"]["unique"], "无法确认")
                self.assertEqual(result["decision"]["never"], "否")
                absent = self.cli("find", run, "--event", "黄块", "--checked")
                self.assertEqual(absent["decision"]["never"], "无法确认")

    def test_duplicate_frames_suffice_only_within_a_continuous_state(self):
        run = self.prepare("--step", "0")
        self.archive(run, skipped=[0.75, 1, 1.25, 1.5])
        sole = self.cli("find", run, "--event", "蓝块", "--checked")
        self.assertEqual(sole["decision"]["unique"], "是")
        self.assertEqual(sole["decision"]["first"], 1.75)
        self.assertNotIn(1, sole["coverage"]["read"])
        self.assertIn([0.5, 1.75], sole["coverage"]["identical_states"])
        # The same black screen reappears after a single-frame insert.
        other = self.prepare("--step", "0")
        self.archive(other, skipped=[0.5, 0.75, 1, 1.25, 1.5])
        missed = self.cli("find", other, "--event", "蓝块", "--checked")
        self.assertEqual(missed["decision"]["unique"], "无法确认")
        self.assertIn([0.5, 1.75], missed["coverage"]["search_only"])

    def test_disallow_partial_tag_matches_modified_anchors_and_local_only_outputs(self):
        self.cli("prepare", self.video, "--archive", self.root / "private", "--local-only")
        private = next((self.root / "private").rglob("media.json")).parent
        for command in ("scan", "find"):
            denied = self.cli(command, private, ok=False)
            self.assertEqual(denied["status"], "分析受阻")
            self.assertNotIn("视频.mkv", str(denied))
        run = self.prepare("--step", "0")
        self.archive(run)
        timeline = run / "timeline.json"
        events = read(timeline)
        saved = timeline.read_bytes()
        events[0]["tags"] = "未闪现"
        timeline.write_text(json.dumps(events), encoding="utf-8")
        self.cli("find", run, "--event", "闪现", "--checked", ok=False)
        timeline.write_bytes(saved)
        first = run / "frames" / (events[0]["evidence"][0] + ".png")
        image = first.read_bytes()
        first.write_bytes(b"changed")
        self.cli("find", run, "--event", "闪现", ok=False)
        first.write_bytes(image)
        self.video.write_bytes(b"other")
        self.cli("find", run, ok=False)
