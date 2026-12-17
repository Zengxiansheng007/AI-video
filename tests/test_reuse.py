"""New requests use independent archives, verified versions and current evidence."""
import json
import os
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


class FollowUp(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        source = self.root / "source"
        source.mkdir()
        self.video = source / "片段.avi"
        self.library = self.root / "library"
        self.render("blue")

    def render(self, color):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"color={color}:s=64x48:r=4:d=4", "-c:v", "rawvideo", self.video], check=True)

    def cli(self, tool, *args, ok=True):
        result = subprocess.run([sys.executable, SCRIPTS / (tool + ".py"), *args],
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0 if ok else 2, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def start(self, *args):
        run = Path(self.cli("video", "prepare", self.video, "--archive", self.library,
                            "--question", "背景是什么颜色？", *args)["run"])
        self.cli("timeline", "scan", run)
        return run

    def follow(self, previous, *args, session="fresh"):
        return Path(self.cli("reuse", previous, self.video, "--archive", self.library,
                             "--session", session, "--question", "最后是什么颜色？", *args)["run"])

    def finish(self, run, reply, ok=True):
        path = self.root / "answer.json"
        path.write_text(json.dumps(reply), encoding="utf-8")
        return self.cli("video", "finalize", run, path, ok=ok)

    def identify(self, run, answer, tokens):
        frames = read(run / "coverage.json")["frames"]
        ids = [row["id"] for row in frames]
        start, end = read(run / "media.json")["range"]
        self.finish(run, dict(sent=ids, read=ids, usage={"tokens": tokens},
                              events=[dict(start=start, end=end, subject="背景",
                                           change=answer, evidence=ids)],
                              claims=[dict(status="已确认", answer=answer, evidence=ids)],
                              gaps=[], status="完整通过"))

    def test_continuation_can_reuse_without_rebilling_or_claiming_fresh_reads(self):
        previous = self.start("--step", "0")
        self.identify(previous, "蓝色背景", 170)
        current = self.follow(previous, session="continued")
        self.assertNotEqual(current, previous)
        self.assertEqual(read(current / "index.json"), read(previous / "index.json"))
        receipt = read(current / "reuse.json")
        self.assertEqual(receipt["session"], "continued")
        self.assertEqual(receipt["events"][0]["change"], "蓝色背景")
        self.assertEqual(receipt["recheck"], [])
        self.assertEqual(len(receipt["frames"]), 16)
        for key in ("read", "sent", "samples"):
            self.assertEqual(read(current / "coverage.json")[key], [])
        self.identify(current, "末帧仍为蓝色", 19)
        self.assertEqual(read(current / "coverage.json")["usage"], {"tokens": 19})
        self.assertEqual(read(previous / "coverage.json")["usage"], {"tokens": 170})
        report = (current / "report.md").read_text(encoding="utf-8")
        self.assertIn("复用", report)
        self.assertIn("末帧仍为蓝色", report)
        self.assertNotIn("170", report)


    def test_reused_motion_uses_real_adjacent_frames_without_another_extraction(self):
        for step, ok in (("0", True), ("1", False)):
            with self.subTest(step=step):
                previous = self.start("--step", step)
                self.identify(previous, "蓝色", 10)
                run = self.follow(previous)
                keys = list(read(run / "reuse.json")["frames"].values())
                event = dict(start=0, end=4, subject="手", change="抬起", basis="模拟标注",
                             panel="主画面", kind="持续", evidence=keys[:4])
                reply = dict(sent=keys, read=keys, status="完整通过", gaps=[], events=[event],
                             claims=[dict(status="已确认", answer="抬起", evidence=keys[:4])])
                if ok:
                    self.finish(run, dict(reply, events=[dict(event, evidence=keys[0:6:2])]), ok=False)
                self.finish(run, reply, ok=ok)
                if ok:
                    self.assertEqual(read(run / "coverage.json")["samples"], [])
                    self.assertEqual(read(run / "timeline.json")[0]["timing"]["seconds"], 0.5)

    def test_narrower_authorization_fills_real_endpoints_and_blocks_outside_evidence(self):
        previous = self.start()
        self.identify(previous, "整片蓝色", 170)
        run = self.follow(previous, "--start", "1.1", "--end", "2.9")
        receipt = read(run / "reuse.json")
        self.assertEqual(receipt["session"], "fresh")
        self.assertEqual(receipt["events"], [])
        self.assertNotIn("整片蓝色", str(receipt))
        self.assertEqual(len(receipt["frames"]), 1)
        index = read(run / "index.json")
        self.assertEqual(index["pts"], [1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75])
        frames = read(run / "coverage.json")["frames"]
        self.assertEqual(sorted(f["time"] for f in frames), [1.25, 2, 2.75])
        self.assertEqual(sorted(r["time"] for r in receipt["recheck"]), [1.25, 2.75])
        self.cli("video", "extract", run, "--start", "0", "--end", "1.5", ok=False)
        self.identify(run, "片段末尾为蓝色", 50)
        result = self.cli("timeline", "find", run, "--event", "红色", "--checked")
        self.assertEqual(result["decision"]["never"], "无法确认")
        blocked = self.cli("reuse", previous, self.video, "--archive", self.library,
                           "--session", "fresh", "--question", "内容", "--local-only", ok=False)
        self.assertNotIn(str(self.video), str(blocked))
        self.assertNotIn("run", blocked)


    def test_same_name_size_mtime_changes_rebuild_evidence_and_answer(self):
        previous = self.start()
        self.identify(previous, "蓝色", 75)
        before = {f: f.read_bytes() for f in previous.rglob("*") if f.is_file()}
        original = self.video.stat()
        self.render("red")
        os.utime(self.video, ns=(original.st_atime_ns, original.st_mtime_ns))
        now = self.video.stat()
        self.assertEqual((now.st_size, now.st_mtime_ns), (original.st_size, original.st_mtime_ns))
        run = self.follow(previous)
        receipt = read(run / "reuse.json")
        self.assertEqual(receipt["changed"], ["原片"])
        self.assertEqual(receipt["frames"], {})
        self.assertEqual(receipt["events"], [])
        self.assertNotEqual(read(previous / "index.json")["version"], read(run / "index.json")["version"])
        frame = read(run / "coverage.json")["frames"][0]
        self.assertNotEqual(frame["id"], "f000001")
        pixel = subprocess.check_output(["ffmpeg", "-v", "error", "-i", run / frame["path"],
                                         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])[:3]
        self.assertGreater(pixel[0], 245)
        self.assertLess(pixel[2], 5)
        self.identify(run, "红色", 60)
        self.assertIn("红色", (run / "report.md").read_text(encoding="utf-8"))
        self.assertEqual(self.cli("timeline", "find", run, "--text", "红色")["events"][0]
                         ["frames"][0]["time"], 0)
        self.assertEqual(before, {f: f.read_bytes() for f in previous.rglob("*") if f.is_file()})


    def test_expansion_requires_authorization_and_reading_beyond_old_boundaries(self):
        previous = self.start("--start", "1", "--end", "2")
        self.identify(previous, "蓝色", 30)
        self.cli("reuse", previous, self.video, "--archive", self.library,
                 "--session", "continued", "--question", "接着？", ok=False)
        run = self.follow(previous, "--full")
        self.assertEqual(read(run / "media.json")["range"], [0, 4])
        receipt = read(run / "reuse.json")
        self.assertEqual(receipt["expansion"], [[0, 1], [2, 4]])
        self.assertEqual(sorted(f["time"] for f in read(run / "coverage.json")["frames"]),
                         [0, 1, 2, 3, 3.75])
        old_ids = list(receipt["frames"].values())
        self.finish(run, dict(sent=old_ids, read=old_ids, events=receipt["events"],
                              claims=[dict(status="已确认", answer="蓝色", evidence=old_ids)],
                              status="完整通过", gaps=[]), ok=False)
        self.identify(run, "蓝色", 80)
        self.assertIn("新增范围", (run / "report.md").read_text(encoding="utf-8"))


    def listen(self, run, word, start=1, end=2, **details):
        clip = self.cli("audio", "extract", run, "--start", str(start), "--end", str(end))
        path = self.root / "listen.json"
        item = dict(start=start, end=end, kind="提示音", heard=word, status="核实无语音") | details
        path.write_text(json.dumps(dict(listener="测试记录", items=[item])), encoding="utf-8")
        new, = self.cli("audio", "note", run, clip["id"], path)["items"]
        return clip, new

    def sound(self, run, word):
        clip, new = self.listen(run, word)
        self.finish(run, dict(sent=[], read=[],
                              events=[dict(start=1, end=2, subject="音轨", change=word,
                                           evidence=[new["id"]])], gaps=[], status="完整通过",
                              claims=[dict(status="已确认", kind="提示音", answer=word,
                                           evidence=[new["id"]])]))
        return clip["sha256"]

    def test_audio_expansion_requires_clear_listening_across_both_added_ranges(self):
        track = self.video.with_suffix(".wav")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "sine=f=300:d=4:r=16000", track], check=True)
        prior = self.start("--start", "1", "--end", "2", "--audio", track)
        self.sound(prior, "低音")
        run = self.follow(prior, "--full", "--audio", track, "--listen")
        _, repeat = self.listen(run, "低音")
        ids = [repeat["id"]]
        reply = dict(sent=[], read=[], status="完整通过", gaps=[],
                     events=[dict(start=0, end=4, subject="音轨", change="低音", evidence=ids)],
                     claims=[dict(status="已确认", kind="提示音", answer="低音", evidence=ids)])
        self.finish(run, reply, ok=False)
        ids.append(self.listen(run, "低音", 0, 1)[1]["id"])
        ids.append(self.listen(run, "低音", 2, 3)[1]["id"])
        self.finish(run, reply, ok=False)
        self.listen(run, "不明", 3, 4, status="听不清", reason="重叠")
        self.finish(run, reply, ok=False)
        ids.append(self.listen(run, "低音", 3, 4)[1]["id"])
        self.finish(run, reply)
        self.assertEqual(read(run / "coverage.json")["audio"]["unheard"], [])

    def test_full_listening_includes_unverified_gaps_inside_the_prior_range(self):
        track = self.video.with_suffix(".wav")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "sine=f=300:d=4:r=16000", track], check=True)
        prior = self.start("--start", "1", "--end", "2", "--audio", track)
        voice = dict(kind="对白", speaker="甲", status="已核听", basis="模拟标注")
        _, first = self.listen(prior, "原话", 1, 1.5, **voice)
        ids = [first["id"]]
        event = dict(start=1, end=1.5, subject="音轨", change="发声", evidence=ids)
        claim = dict(status="已确认", kind="发声者", speaker="甲", answer="听到甲", evidence=ids)
        self.finish(prior, dict(sent=[], read=[], events=[event], claims=[claim],
                               status="部分完成", gaps=["未听后半段"]))
        run = self.follow(prior, "--full", "--audio", track, "--listen")
        self.assertEqual(read(run / "reuse.json")["listen"], [[0, 1], [1.5, 4]])
        for start, end in [(0, 1), (2, 4)]:
            ids.append(self.listen(run, "原话", start, end, **voice)[1]["id"])
        reply = dict(sent=[], read=[], status="完整通过", gaps=[], events=[dict(event, start=0, end=4)],
                     claims=[dict(claim, answer="全片只有甲说话")])
        self.finish(run, reply, ok=False)
        ids.append(self.listen(run, "原话", 1.5, 2, **voice)[1]["id"])
        self.finish(run, reply)
        self.assertEqual(read(run / "coverage.json")["audio"]["unverified"], [])

    def test_reused_audio_receipts_separate_prior_and_current_delivery(self):
        track = self.video.with_suffix(".wav")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "sine=f=300:d=4:r=16000", track], check=True)
        args = ["--start", "1", "--end", "2", "--audio", track]
        prior = self.start(*args)
        self.sound(prior, "低音")
        past = read(prior / "coverage.json")["audio"]
        run = self.follow(prior, *args, "--listen")
        clip = self.cli("audio", "extract", run, "--start", "1", "--end", "2")
        self.cli("audio", "discard", run, clip["id"], "--sent", "--reason", "未确认返回")
        events = read(run / "reuse.json")["events"]
        self.finish(run, dict(sent=[], read=[], events=events, gaps=["本次读取未知"], status="部分完成",
                              claims=[dict(kind="提示音", answer="旧段低音", status="已确认",
                                           evidence=past["read"])]))
        audio = read(run / "coverage.json")["audio"]
        self.assertEqual(audio["extracted"], {clip["id"]: [1, 2]})
        self.assertEqual(audio["sent"], [clip["id"]])
        self.assertEqual(audio["read_unknown"], [clip["id"]])
        self.assertEqual(audio["read"], [])
        self.assertEqual(audio["supported"], [])
        self.assertEqual(audio["unheard"], [])
        for name in ("extracted", "sent", "read", "supported", "read_unknown"):
            self.assertEqual(audio["inherited"][name], past[name])

    def test_added_listening_covers_only_approved_seconds_and_rechecks_replaced_track(self):
        track = self.video.with_suffix(".wav")
        def render(freq):
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            f"sine=f={freq}:d=4:r=16000", track], check=True)
        render(300)
        args = ["--start", "1", "--end", "2", "--audio", track]
        prior = self.start(*args)
        self.identify(prior, "蓝色", 44)
        missing = self.follow(prior, *args, "--listen")
        self.assertEqual(read(missing / "reuse.json")["listen"], [[1, 2]])
        self.cli("audio", "extract", missing, "--start", "0", "--end", "2", ok=False)
        tone = self.sound(missing, "低音")
        follow = self.follow(missing, *args, "--listen")
        self.assertEqual(read(follow / "reuse.json")["listen"], [])
        self.assertIn("低音", str(read(follow / "reuse.json")["audio"]))
        render(1100)
        current = self.follow(missing, *args, "--listen")
        receipt = read(current / "reuse.json")
        self.assertEqual(receipt["changed"], ["外置音轨"])
        self.assertEqual(receipt["listen"], [[1, 2]])
        self.assertNotIn("低音", str(receipt))
        self.assertNotEqual(tone, self.sound(current, "高音"))
        result = self.cli("timeline", "find", current, "--text", "高音")
        self.assertEqual(result["events"][0]["audio"][0]["start"], 1)
        self.assertEqual(result["coverage"]["audio"]["unheard"], [])


    def test_shifted_sidecar_rebuilds_cues_timeline_and_conflict_at_original_time(self):
        sub = self.video.with_suffix(".srt")
        def shift(stamp):
            sub.write_text("1\n00:00:00,000 --> 00:00:00,400\nprivate\n\n"
                           f"2\n00:00:0{stamp},000 --> 00:00:0{stamp},800\n按红色按钮\n",
                           encoding="utf-8")
        shift(1)
        args = ["--start", "1", "--end", "3", "--subtitle", sub]
        first = self.start(*args)
        self.identify(first, "蓝色", 34)
        same = self.follow(first, *args)
        initial, = read(same / "reuse.json")["cues"]
        self.assertEqual(initial, dict(start=1, end=1.8, text="按红色按钮"))
        self.identify(same, "蓝色", 10)
        shift(2)
        later = self.follow(same, *args)
        receipt = read(later / "reuse.json")
        self.assertEqual(receipt["changed"], ["外置字幕"])
        self.assertEqual(receipt["cues"], [dict(start=2, end=2.8, text="按红色按钮")])
        self.assertNotIn("private", str(receipt))
        self.assertEqual(receipt["events"], [])
        point, = [f["id"] for f in read(later / "coverage.json")["frames"] if f["time"] == 2]
        self.finish(later, dict(sent=[point], read=[point],
                    events=[dict(start=2, end=2.8, subject="背景", change="蓝色",
                                 basis="外置字幕 2.0 秒出现，与画面颜色不同", evidence=[point])],
                    claims=[dict(status="已确认", answer="2 秒仍为蓝色", evidence=[point])],
                    gaps=[], status="完整通过"))
        lookup = self.cli("timeline", "find", later, "--text", "外置字幕")
        self.assertEqual(lookup["events"][0]["start"], 2)
        self.assertIn("2 秒仍为蓝色", (later / "report.md").read_text(encoding="utf-8"))


    def test_missing_verified_frame_is_replaced_and_not_inherited_by_silent_assumption(self):
        previous = self.start()
        self.identify(previous, "蓝色", 44)
        frame = read(previous / "coverage.json")["frames"][2]
        (previous / frame["path"]).write_bytes(b"corrupt")
        run = self.follow(previous)
        receipt = read(run / "reuse.json")
        self.assertNotIn(frame["id"], receipt["frames"])
        self.assertEqual(receipt["events"], [])
        replacement, = [f for f in read(run / "coverage.json")["frames"] if f["time"] == 2]
        self.assertEqual(frame["sha256"], replacement["sha256"])
        self.assertIn("原帧失效", str(receipt["recheck"]))
        self.assertEqual((previous / frame["path"]).read_bytes(), b"corrupt")
