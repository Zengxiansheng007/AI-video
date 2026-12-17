"""Public commands, real local pixels, no external services."""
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


class Review(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        root.mkdir()
        self.addCleanup(shutil.rmtree, root)
        (root / "source").mkdir()
        self.source = root / "source" / "原片.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=blue:s=64x48:r=4:d=6", "-vf",
                        "drawbox=c=red:t=fill:enable='between(t,2,3.99)'",
                        "-metadata", "title=private", "-c:v", "mpeg4", self.source], check=True)
        self.folder = Path(self.cli("video", "prepare", self.source, "--archive", root / "archive",
                                    "--start", "1", "--end", "5")["run"])

    def cli(self, script, *args, ok=True):
        result = subprocess.run([sys.executable, SCRIPTS / (script + ".py"), *args],
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0 if ok else 2, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def review(self, action, name, *args, ok=True):
        return self.cli("review", action, self.folder, name, *args, ok=ok)

    def gap(self, name, *args):
        self.review("open", name, "--start", "1", "--end", "5", "--question", name,
                    "--checked", "看过首图，未附字幕，覆盖记录显示只采了整秒", *args)

    def test_first_crop_resolves_only_its_question(self):
        self.gap("颜色")
        self.gap("变化")
        result = self.review("start", "颜色", "crop", "--frame", "f000002",
                             "--box", "0", "0", "8", "10")
        pixels = subprocess.check_output(["ffmpeg", "-v", "error", "-i", result["crop"],
                                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        self.assertEqual(len(pixels), 16 * 20 * 3)
        self.assertGreater(pixels[0], 240)
        result = self.review("finish", "颜色", "--gain", "fact", "--new", "左上角红色",
                             "--solved", "--impact", "局部可确认")
        self.assertEqual(result["status"], "已解决")
        self.review("start", "颜色", "frame", "--frame", "f000002", ok=False)
        gaps = read(self.folder / "review.json")["gaps"]
        self.assertEqual(gaps["变化"]["status"], "待补看")
        attempt, = gaps["颜色"]["attempts"]
        self.assertEqual(attempt["new"], "左上角红色")
        self.assertEqual(attempt["time"], 2)
        self.assertEqual(attempt["extra_cost_cny"], 0)

    def test_new_evidence_resets_two_misses_and_duplicates_do_not_count(self):
        self.gap("切点")
        self.review("start", "切点", "frame", "--frame", "f000001")
        self.review("finish", "切点", "--impact", "旧画面")
        self.review("start", "切点", "frame", "--frame", "f000001", ok=False)
        self.review("start", "切点", "burst", "--start", "1.5", "--end", "2.25")
        frames = read(self.folder / "coverage.json")["frames"]
        self.assertEqual([item["time"] for item in frames[4:]], [1.5, 1.75, 2])
        self.review("finish", "切点", "--gain", "time", "--new", "1.75 秒仍蓝色",
                    "--impact", "缩小到 0.25 秒")
        self.review("start", "切点", "frame", "--frame", "f000006")
        self.assertEqual(self.review("finish", "切点", "--impact", "无变化")["status"], "待补看")
        self.review("start", "切点", "crop", "--frame", "f000006", "--box", "0", "0", "4", "4")
        self.review("finish", "切点", "--impact", "相同", "--gain", "time", "--new",
                    "1.75 秒仍蓝色", ok=False)
        self.assertEqual(self.review("finish", "切点", "--impact", "不再缩小")["status"], "已停止")
        self.review("start", "切点", "burst", "--start", "1.7", "--end", "2", ok=False)
        entry = read(self.folder / "review.json")["gaps"]["切点"]
        self.assertEqual(len(entry["attempts"]), 4)
        self.assertIn("连续两次", entry["reason"])

    def test_failed_extractions_count_once_per_question_and_stop_after_two(self):
        self.gap("声音")
        self.gap("画面")
        self.review("start", "声音", "crop", "--frame", "f000002",
                    "--box", "60", "30", "10", "10", ok=False)
        self.review("start", "声音", "listen", "--start", "0", "--end", "2", ok=False)
        args = ("--start", "2", "--end", "4")
        missing = self.review("start", "声音", "listen", *args, ok=False)
        self.assertIn("无音轨", missing["error"])
        gap = read(self.folder / "review.json")["gaps"]["声音"]
        self.assertEqual(gap["misses"], 1)
        self.assertEqual(gap["attempts"][0]["range"], [2, 4])
        self.assertIn("无音轨", gap["attempts"][0]["impact"])
        repeat = self.review("start", "声音", "listen", *args, ok=False)
        self.assertIn("相同尝试", repeat["error"])
        self.review("clip", "声音", *args, "--with-audio", "--allow-video", ok=False)
        self.review("start", "声音", "frame", "--frame", "f000002", ok=False)
        gaps = read(self.folder / "review.json")["gaps"]
        self.assertEqual(gaps["声音"]["status"], "已停止")
        self.assertEqual(len(gaps["声音"]["attempts"]), 2)
        self.assertEqual(gaps["画面"]["attempts"], [])
        self.assertFalse(list(self.folder.glob("clip-*.mp4")))
        self.review("pause", "画面", "--reason", "权限收紧", "--impact", "未复核")
        self.deliver("部分完成")
        self.assertIn("无音轨", (self.folder / "report.md").read_text(encoding="utf-8"))

    def test_plugin_input_is_a_temporary_bounded_cut_without_source_metadata(self):
        self.gap("画面")
        self.review("clip", "画面", "--start", "0", "--end", "2", "--allow-video", ok=False)
        result = self.review("clip", "画面", "--start", "2", "--end", "4", "--allow-video")
        clip = Path(result["clip"])
        self.assertNotEqual(clip, self.source)
        self.assertEqual(result["offset_seconds"], 2)
        info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_format",
                                                  "-show_streams", "-of", "json", clip]))
        self.assertAlmostEqual(float(info["format"]["duration"]), 2, places=2)
        self.assertNotIn("private", str(info))
        self.assertEqual([s["codec_type"] for s in info["streams"]], ["video"])
        pixels = subprocess.check_output(["ffmpeg", "-v", "error", "-i", clip,
                                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        self.assertEqual(len(pixels), 8 * 64 * 48 * 3)
        self.assertGreater(min(pixels[::3]), 230)
        self.review("finish", "画面", "--calls", "none", "--impact", "只验证本地裁片")
        self.assertFalse(clip.exists())
        attempt, = read(self.folder / "review.json")["gaps"]["画面"]["attempts"]
        self.assertEqual(attempt["range"], [2, 4])
        self.assertEqual(attempt["calls"], "none")
        self.assertEqual(len(attempt["sha256"]), 64)
        self.review("clip", "画面", "--start", "2", "--end", "4", "--allow-video", ok=False)

    def test_revocation_cancels_staged_clip_and_local_work_can_continue(self):
        for name in ("切点", "原文", "声音"):
            self.gap(name)
        args = ("--start", "2", "--end", "4")
        path = Path(self.review("clip", "切点", *args, "--allow-video")["clip"])
        denial = self.review("clip", "切点", *args, "--deny-video")
        self.assertEqual(denial, {"status": "暂停"})
        self.assertFalse(path.exists())
        self.assertEqual(self.review("clip", "原文", *args, "--allow-video")["status"], "暂停")
        self.assertFalse(list(self.folder.rglob("*.mp4")))
        self.review("pause", "声音", "--reason", "需新增费用", "--impact", "原声未知")
        gaps = read(self.folder / "review.json")["gaps"]
        self.assertEqual(gaps["声音"]["status"], "暂停")
        self.assertEqual(gaps["切点"]["attempts"][-1]["calls"], "none")
        self.assertEqual(gaps["切点"].get("misses", 0), 0)
        self.gap("局部")
        self.review("start", "局部", "frame", "--frame", "f000001")

    def deliver(self, status, ok=True):
        reply = {"status": status, "read": ["f000002"], "sent": ["f000002"],
                 "events": [{"start": 2, "end": 3, "subject": "屏幕", "change": "红色",
                             "evidence": ["f000002"]}],
                 "claims": [{"status": "已确认", "answer": "并非蓝色，而是红色",
                             "evidence": ["f000002"]}],
                 "gaps": [] if status == "完整通过" else ["缺少声音，无法核对提示音"]}
        answer = self.folder.parent / "reply.json"
        answer.write_text(json.dumps(reply), encoding="utf-8")
        return self.cli("video", "finalize", self.folder, answer, ok=ok)

    def test_misleading_premise_needs_original_review_and_minor_unknown_limits_status(self):
        self.gap("蓝色", "--core", "--high-impact")
        self.gap("提示音")
        self.review("start", "蓝色", "ocr", "--frame", "f000002")
        solved = ("--gain", "change", "--new", "颜色为红", "--solved", "--impact", "纠正蓝色前提")
        self.review("finish", "蓝色", *solved, "--check", "两个工具一致", ok=False)
        self.review("finish", "蓝色", *solved, "--original", "f000002", "--check", "回看原图全屏红色")
        self.review("pause", "提示音", "--reason", "未获许可", "--impact", "未核听")
        self.deliver("完整通过", ok=False)
        self.deliver("部分完成")
        report = (self.folder / "report.md").read_text(encoding="utf-8")
        for expected in ["已解决", "未获许可", "提示音", "review.json", "回看原图全屏红色"]:
            self.assertIn(expected, report)

    def test_missing_core_blocks_answer_even_with_other_events(self):
        self.gap("声音", "--core")
        self.review("clip", "声音", "--start", "2", "--end", "4", "--allow-video")
        self.deliver("分析受阻", ok=False)
        self.review("pause", "声音", "--reason", "未获许可", "--impact", "未核听")
        self.deliver("部分完成", ok=False)
        self.deliver("分析受阻")

    def test_crop_cannot_slide_outside_pixels_or_read_changed_video(self):
        self.gap("角落")
        args = ("start", "角落", "crop", "--frame", "f000002", "--box")
        self.review(*args, "59", "38", "8", "10", ok=False)
        self.assertEqual(list(self.folder.glob("crop-*.png")), [])
        self.source.write_bytes(b"changed")
        self.review(*args, "0", "0", "8", "10", ok=False)
        self.review("clip", "角落", "--start", "1", "--end", "2", "--allow-video", ok=False)
        self.assertFalse(list(self.folder.glob("clip-*.mp4")))

    def test_full_export_is_refused_and_opted_in_external_audio_is_trimmed(self):
        audio = self.source.with_suffix(".wav")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=6", audio], check=True)
        self.folder = Path(self.cli("video", "prepare", self.source, "--audio", audio,
                                    "--archive", self.source.parent.parent / "archive")["run"])
        self.review("open", "声画", "--start", "0", "--end", "6", "--question", "声音",
                    "--checked", "无字幕")
        self.review("clip", "声画", "--start", "0", "--end", "6", "--allow-video", ok=False)
        result = self.review("clip", "声画", "--start", "2", "--end", "4",
                             "--allow-video", "--with-audio")
        info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                                  "-of", "json", result["clip"]]))
        self.assertEqual([s["codec_type"] for s in info["streams"]], ["video", "audio"])
        for stream in info["streams"]:
            self.assertAlmostEqual(float(stream["duration"]), 2, delta=.03)
        self.review("finish", "声画", "--calls", "none", "--impact", "未核听")
        self.assertFalse(Path(result["clip"]).exists())
