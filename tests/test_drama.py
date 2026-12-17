"""Public CLI checks for annotated scenes. Semantic judgements require original media."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid


SCRIPTS = Path(__file__).resolve().parents[1] / "skills/video-analysis/scripts"


class Drama(unittest.TestCase):
    def setUp(self):
        folder = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder)
        (folder / "source").mkdir()
        self.answer = folder / "reply.json"
        self.src = folder / "source" / "动作.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=64x48:rate=10:duration=1", "-f", "lavfi", "-i",
                        "sine=duration=1", "-vf", "select='not(eq(n,3))'", "-fps_mode",
                        "passthrough", "-c:v", "ffv1", "-c:a", "pcm_s16le", self.src], check=True)
        self.run_dir = self.prepare("0")

    def cli(self, name, *args, ok=True):
        result = subprocess.run([sys.executable, SCRIPTS / (name + ".py"), *args],
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0 if ok else 2, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def prepare(self, step):
        return Path(self.cli("video", "prepare", self.src, "--archive", self.src.parents[1] / "out",
                             "--step", step)["run"])

    def event(self, *indices, **fields):
        return dict(start=0, end=1, subject="手", change="落下后抬起", panel="主画面",
                    basis="前后可见缝隙", evidence=[f"f{i:06d}" for i in indices], **fields)

    def check(self, events, claims=None, ok=True):
        ids = sorted({k for e in events for k in e["evidence"] if k.startswith("f")})
        reply = dict(sent=ids, read=ids, events=events, status="部分完成", gaps=["原因不明"],
                     claims=claims or [dict(status="已确认", answer="动作可见", evidence=ids)])
        self.answer.write_text(json.dumps(reply), encoding="utf-8")
        return self.cli("drama", "check", self.run_dir, self.answer, ok=ok)

    def test_duration_uses_adjacent_decoded_boundaries_on_variable_frame_rate(self):
        scene = self.event(2, 3, 4, 5, kind="持续")
        data = self.check([scene])
        span = data["playback"][0]["timing"]
        self.assertEqual([span[k] for k in ("before", "first", "last", "after")], [0.1, 0.2, 0.4, 0.5])
        self.assertAlmostEqual(span["seconds"], 0.3)
        self.assertAlmostEqual(span["minimum"], 0.2)
        self.assertAlmostEqual(span["maximum"], 0.4)
        self.cli("video", "finalize", self.run_dir, self.answer)
        saved = json.loads((self.run_dir / "timeline.json").read_text("utf-8"))
        self.assertEqual(saved[0]["timing"], span)


    def test_motion_requires_consecutive_read_frames_from_a_full_rate_extract(self):
        for seq in [(1, 3, 4), (2, 3, 2), (2,)]:
            self.assertIn("连续", self.check([self.event(*seq, kind="动作")], ok=False)["error"])
        self.run_dir = self.prepare("0.2")
        self.check([self.event(1, 2, 3, kind="持续")], ok=False)
        self.cli("video", "finalize", self.run_dir, self.answer, ok=False)
        self.assertFalse((self.run_dir / "report.md").exists())

    def test_repeated_and_overlapping_events_keep_playback_and_story_separate(self):
        first = self.event(1, 2, 3, kind="动作", motif="落手")
        first["end"] = 0.3
        another = dict(self.event(2, 3, kind="动作"), panel="小窗", start=0.1, end=0.3)
        repeat = dict(self.event(7, 8, 9, kind="动作", motif="落手"), start=0.7,
                      story="回放早前落手", story_basis="角标标明了时间")
        result = self.check([repeat, first, another])
        self.assertEqual([x["start"] for x in result["playback"]], [0, 0.1, 0.7])
        self.assertEqual(result["overlap"], [{"pair": [1, 2], "range": [0.1, 0.2]}])
        self.assertEqual(result["repeated"], {"落手": [1, 3]})
        self.assertEqual(result["playback"][-1]["story"], "回放早前落手")
        self.assertNotIn("story", result["playback"][0])
        del repeat["story_basis"]
        self.check([first, repeat], ok=False)
        self.check([first], [dict(status="已确认", kind="心理", answer="不舍",
                                 evidence=["f000001"])], ok=False)
        self.check([first], [dict(status="已确认", kind="因果", answer="因此",
                                 evidence=["f000001"])], ok=False)

    def test_speaker_needs_matching_heard_voice_even_in_a_reverse_shot(self):
        # Synthetic annotations only. Subject and sound deliberately differ.
        clip = self.cli("audio", "extract", self.run_dir, "--start", "0", "--end", "0.9")
        notes = {"listener": "模拟标注", "items": [
            dict(start=0.1, end=0.4, kind="对白", status="已核听", speaker="甲",
                 heard="原话", basis="声线衔接", picture="反打乙")]}
        self.answer.write_text(json.dumps(notes), encoding="utf-8")
        key = self.cli("audio", "note", self.run_dir, clip["id"], self.answer)["items"][0]["id"]
        event = dict(self.event(3, kind="画面"), subject="乙", change="听者入画")
        event["evidence"].append(key)
        claim = dict(status="已确认", kind="发声者", speaker="乙",
                     evidence=[key, "f000003"], answer="说话者可辨")
        self.check([event], [claim], ok=False)
        self.cli("video", "finalize", self.run_dir, self.answer, ok=False)
        claim["speaker"] = "甲"
        data = self.check([event], [claim])["playback"][0]
        self.assertEqual(data["subject"], "乙")
        self.assertEqual(data["audio"][0]["speaker"], "甲")
        claim["evidence"] = ["f000003"]
        self.check([event], [claim], ok=False)

        # The voice may have its own event, separate from the listener on screen.
        event["evidence"] = ["f000003"]
        voice = dict(start=0.1, end=0.4, subject="声音", change="画外声", evidence=[key])
        claim.update(speaker="乙", evidence=[key])
        self.check([event, voice], [claim], ok=False)
        self.cli("video", "finalize", self.run_dir, self.answer, ok=False)
        claim["speaker"] = "甲"
        self.check([event, voice], [claim])
        self.cli("video", "finalize", self.run_dir, self.answer)

    def test_adjacent_subtitles_and_inset_are_independent_localized_events(self):
        one = dict(self.event(1, kind="字幕", text="没走", position="底部"), end=0.1)
        two = dict(self.event(2, kind="字幕", text="还在", position="底部"), start=0.1, end=0.2)
        inset = dict(self.event(2, kind="画面"), subject="听者", panel="小窗", start=0.1)
        self.check([dict(one, panel="主画面和小窗")], ok=False)
        self.check([dict(one, position="")], ok=False)
        self.check([dict(one, text="")], ok=False)
        self.check([dict(one, text=["没走", "还在"])], ok=False)
        self.check([one, two, inset])
        self.cli("video", "finalize", self.run_dir, self.answer)
        words = json.loads((self.run_dir / "text.json").read_text("utf-8"))["items"]
        self.assertEqual([(e["text"], e["start"]) for e in words], [("没走", 0), ("还在", 0.1)])
        timeline = (self.run_dir / "timeline.md").read_text("utf-8")
        self.assertIn("主画面", timeline)
        self.assertIn("小窗", timeline)

    def test_rejects_fabricated_timing_and_local_only_or_replaced_media(self):
        scene = self.event(1, 2, kind="画面")
        self.check([dict(scene, timing={"seconds": 999})], ok=False)
        self.check([scene])
        self.src.write_bytes(b"new edition")
        self.assertIn("变更", self.cli("drama", "check", self.run_dir, self.answer, ok=False)["error"])
        media = self.run_dir / "media.json"
        record = json.loads(media.read_text("utf-8"))
        media.write_text(json.dumps(dict(record, local_only=True)), encoding="utf-8")
        result = self.cli("drama", "check", self.run_dir, self.answer, ok=False)
        self.assertIn("仅本地", result["error"])
        self.assertNotIn("playback", result)
