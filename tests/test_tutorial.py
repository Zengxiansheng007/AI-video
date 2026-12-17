"""Tutorial checks through the public, local evidence CLI."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/video-analysis/scripts"
BOX = ["--box", "40", "12", "80", "48"]


class Tutorial(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "src").mkdir()
        self.video = self.root / "src" / "教程.mkv"

    def cli(self, command, *args, ok=True):
        script = "video.py" if command in ("prepare", "finalize") else "tutorial.py"
        proc = subprocess.run([sys.executable, SCRIPTS / script, command, *args],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode == 0, ok, proc.stderr + proc.stdout)
        return json.loads(proc.stdout)

    def prepare(self, filters, *args):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=white:s=160x96:r=12:d=2", "-vf", filters, "-c:v", "ffv1",
                        self.video], check=True)
        return Path(self.cli("prepare", self.video, "--archive", self.root / "out",
                             "--step", "0", *args)["run"])

    def test_local_black_with_real_neighbors_and_unresolved_tail(self):
        run = self.prepare("drawbox=x=40:y=12:w=80:h=48:c=black:t=fill:enable='between(n,9,12)',"
                           "drawbox=c=black:t=fill:enable='gte(n,22)'")
        result = self.cli("scan", run, *BOX, "--start", "0.5", "--end", "2")
        local, tail = result["dark"]
        self.assertEqual([local[k] for k in ("before", "first", "last", "after")],
                         [0.667, 0.75, 1, 1.083])
        self.assertTrue(local["outside_lit"])
        self.assertAlmostEqual(local["duration"], 0.333)
        self.assertFalse(tail["outside_lit"])
        self.assertIsNone(tail["after"])
        self.assertIsNone(tail["duration"])
        self.assertEqual(json.loads((run / "coverage.json").read_text("utf-8"))["read"], [])

    def test_flash_at_open_middle_segment_boundary_and_last_frame_plus_clean_control(self):
        events = "eq(n,0)+eq(n,4)+between(n,11,12)+eq(n,23)"
        run = self.prepare(f"drawbox=x=42:y=14:w=32:h=12:c=red:t=fill:enable='{events}'")
        result = self.cli("scan", run, *BOX, "--start", "0", "--end", "2")
        changes = result["changes"]
        self.assertEqual([c["time"] for c in changes], [0, 0.083, 0.333, 0.417, 0.917, 1.083, 1.917])
        self.assertIsNone(changes[0]["before"])
        self.assertIsNone(changes[-1]["after"])
        self.assertEqual(changes[4]["after"], 1)
        self.assertEqual(changes[5]["before"], 1)
        clean = self.prepare("null")
        result = self.cli("scan", clean, *BOX, "--start", "0", "--end", "2")
        self.assertEqual([c["time"] for c in result["changes"]], [0, 1.917])
        self.assertEqual(result["dark"], [])

    def test_movement_tracks_change_from_right_to_left_in_the_requested_region(self):
        run = self.prepare(",".join(
            f"drawbox=x={x}:y=20:w=8:h=32:c=black:t=fill:enable='eq(n,{i})'"
            for i, x in enumerate((110, 94, 78, 62, 46))))
        data = self.cli("scan", run, *BOX, "--start", "0", "--end", "0.4")
        self.assertEqual([c["x"] for c in data["changes"][1:]], [106, 90, 74, 58])

    def event(self, n, kind, text, position="左栏"):
        return dict(step="调整时长", subject="时长", position=position, kind=kind,
                    text=text, basis="原帧可见标记", change=kind + text, start=round(n / 12, 3),
                    end=round((n + 1) / 12, 3), evidence=[f"f{n+1:06}"])

    def steps(self, run, events, claim, ok=True):
        read = sorted({key for e in events for key in e["evidence"]})
        reply = dict(sent=read, read=read, events=events, claims=[dict(status="已确认", **claim)],
                     status="部分完成", gaps=["导出未知"])
        path = self.root / "reply.json"
        path.write_text(json.dumps(reply), encoding="utf-8")
        return self.cli("steps", run, path, ok=ok)

    def test_steps_keep_decimal_units_control_location_and_cancellation_in_evidence_order(self):
        # Synthetic annotations exercise the evidence contract, not semantic recognition.
        run = self.prepare("null")
        events = [self.event(5, "取消", "不保存"), self.event(1, "目标", "1 s"),
                  self.event(2, "输入", "0.5 s"), self.event(4, "输入", "0.05 s"),
                  self.event(3, "选中", "5 s", position="右栏")]
        claim = dict(step="调整时长", kind="取消", answer="取消，本次未提交", evidence=["f000006"])
        left, right = self.steps(run, events, claim)["steps"]
        self.assertEqual(left["inputs"], ["0.5 s", "0.05 s"])
        self.assertEqual(left["selected"], [])
        self.assertEqual(left["submission"], ["取消"])
        self.assertEqual(left["output"], [])
        self.assertEqual(right["selected"], ["5 s"])
        self.assertEqual(right["submission"], [])
        self.cli("finalize", run, self.root / "reply.json")
        saved = json.loads((run / "timeline.json").read_text("utf-8"))
        self.assertEqual([e["text"] for e in saved], ["1 s", "0.5 s", "5 s", "0.05 s", "不保存"])

    def test_claim_cannot_promote_target_hover_jump_or_selection_to_an_action(self):
        run = self.prepare("drawbox=x=4:y=4:w=20:h=20:c=red:t=fill:enable='eq(n,6)'")
        clues = [self.event(1, "目标", "16:9"), self.event(2, "悬停", "保存"),
                 self.event(3, "跳切", "画面换页"), self.event(4, "选中", "16:9")]
        for kind, source in [("选中", 1), ("点击", 2), ("提交", 3), ("输出", 4)]:
            claim = dict(step="调整时长", kind=kind, answer=kind, evidence=[f"f{source+1:06}"])
            self.steps(run, clues, claim, ok=False)
            self.cli("finalize", run, self.root / "reply.json", ok=False)
            self.assertFalse((run / "report.md").exists())
        click = self.event(5, "点击", "保存")
        claim = dict(step="调整时长", kind="点击", answer="点击保存", evidence=["f000006"])
        self.steps(run, clues + [click], claim, ok=False)
        click.update(end=0.59, evidence=["f000006", "f000007"], basis="按下前和按下后有反馈")
        claim.update(evidence=click["evidence"])
        result = self.steps(run, clues + [click], claim)
        self.assertEqual(result["steps"][0]["submission"], [])
        self.assertEqual(result["steps"][0]["output"], [])

    def test_scope_and_track_changes_block_reuse_without_disclosing_private_content(self):
        run = self.prepare("null", "--start", "1")
        args = ["--start", "1", "--end", "2"]
        self.cli("scan", run, *BOX, "--start", "0", "--end", "2", ok=False)
        self.cli("scan", run, "--box", "100", "12", "80", "48", *args, ok=False)
        self.cli("prepare", self.video, "--archive", self.root / "local", "--local-only")
        private = next((self.root / "local").rglob("media.json")).parent
        blocked = self.cli("scan", private, *BOX, *args, ok=False)
        self.assertNotIn("教程.mkv", str(blocked))
        self.video.write_bytes(b"replacement")
        self.cli("scan", run, *BOX, *args, ok=False)
        self.cli("steps", run, self.root / "absent.json", ok=False)

    def test_scope_rejects_unread_or_missing_source_text_for_errors(self):
        run = self.prepare("null")
        warning = self.event(4, "报错", "E27: invalid range")
        claim = dict(step="调整时长", kind="报错", answer="发生报错", evidence=["f000005"])
        self.steps(run, [warning], claim)
        path = self.root / "reply.json"
        answer = json.loads(path.read_text("utf-8"))
        answer["read"] = []
        path.write_text(json.dumps(answer), encoding="utf-8")
        self.cli("steps", run, path, ok=False)
        warning["text"] = ""
        self.steps(run, [warning], claim, ok=False)
        warning["text"] = "E27: invalid range"
        warning["uncertainty"] = "原文不可辨"
        self.steps(run, [warning], claim, ok=False)
