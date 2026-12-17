"""Public commands and archive files. Notes are controlled inputs, not model evaluations."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
import wave

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/video-analysis/scripts"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Sound(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        source = self.root / "source"
        source.mkdir()
        self.video = source / "原片.mp4"
        self.track = source / "声音.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=blue:s=64x48:r=4:d=4", "-c:v", "mpeg4", self.video], check=True)
        self.tone("sine=f=880:d=4:r=16000")

    def tone(self, signal):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", signal,
                        "-metadata", "title=private", self.track], check=True)

    def cli(self, script, *args, ok=True):
        res = subprocess.run([sys.executable, SCRIPTS / (script + ".py"), *args],
                             capture_output=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0 if ok else 2, res.stdout + res.stderr)
        return json.loads(res.stdout)

    def prepare(self, audio=True):
        args = ["--audio", self.track] if audio else []
        self.run_dir = Path(self.cli("video", "prepare", self.video, "--archive",
                                  self.root / "archive", "--start", "1", "--end", "3", *args)["run"])

    def extract(self, start="1.25", end="2.5", ok=True):
        return self.cli("audio", "extract", self.run_dir, "--start", start, "--end", end, ok=ok)

    def test_authorized_cut_is_pcm_from_the_original_range_and_not_listening(self):
        self.prepare()
        self.extract("0", ok=False)
        self.extract(end="3.5", ok=False)
        clip = self.extract()
        path = Path(clip["wav"])
        self.assertEqual(clip["range"], [1.25, 2.5])
        self.assertNotIn(b"private", path.read_bytes())
        self.assertEqual(clip["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        with wave.open(str(path)) as audio, wave.open(str(self.track)) as source:
            self.assertEqual(audio.getnframes(), 20000)
            source.setpos(20000)
            self.assertEqual(audio.readframes(20000), source.readframes(20000))
        self.assertEqual(read(self.run_dir / "transcript.json")["status"], "有轨未听")
        self.cli("audio", "discard", self.run_dir, clip["id"], "--reason", "禁止提交")
        self.assertFalse(path.exists())
        self.prepare(audio=False)
        self.assertIn("无音轨", self.extract(ok=False)["error"])

    def note(self, clip, *items, ok=True):
        doc = self.root / "note.json"
        doc.write_text(json.dumps({"listener": "受控样例", "items": items}), encoding="utf-8")
        return self.cli("audio", "note", self.run_dir, clip["id"], doc, ok=ok)

    def deliver(self, *ids, ok=True, kind="声音", start=1.25, end=2.5):
        doc = self.root / "answer.json"
        events = [{"start": start, "end": end, "subject": "音轨", "change": "短响",
                   "evidence": ids}]
        claims = [{"answer": "有声音", "kind": kind, "status": "已确认", "evidence": ids}]
        if not ids:
            claims = [{"answer": "无法回答", "status": "无法确认", "reason": "未核实声音"}]
        reply = {"sent": [], "read": [], "events": events if ids else [], "claims": claims,
                 "status": "完整通过" if ids else "分析受阻", "gaps": [] if ids else ["缺少听辨"]}
        doc.write_text(json.dumps(reply), encoding="utf-8")
        return self.cli("video", "finalize", self.run_dir, doc, ok=ok)

    def test_only_bounded_listening_notes_support_their_own_time_on_the_timeline(self):
        self.prepare()
        self.cli("timeline", "scan", self.run_dir)
        clip = self.extract()
        self.deliver(ok=False)
        item = dict(start=1.25, end=2.5, status="核实无语音", kind="提示音", heard="持续高音")
        self.note(clip, item | {"start": 1}, ok=False)
        entry, = self.note(clip, item)["items"]
        self.assertFalse(Path(clip["wav"]).exists())
        self.deliver(entry["id"], start=2, ok=False)
        self.deliver(entry["id"], kind="操作结果", ok=False)
        self.deliver(entry["id"])
        result = self.cli("timeline", "find", self.run_dir, "--text", "持续高音")
        self.assertEqual(len(result["events"]), 1)
        audio = result["coverage"]["audio"]
        self.assertEqual(audio["status"], "核实无语音")
        self.assertEqual(audio["read"], [entry["id"]])
        self.assertEqual(audio["supported"], audio["read"])
        self.assertEqual(audio["unheard"], [[1, 1.25], [2.5, 3]])
        self.assertEqual(read(self.run_dir / "coverage.json")["supported"], [])
        for name in ("report.md", "timeline.md"):
            body = (self.run_dir / name).read_text(encoding="utf-8")
            self.assertIn("持续高音", body)
            self.assertIn("00:01.250", body)
            self.assertIn("transcript.json", body)


    def test_tutorial_output_may_be_heard_directly_but_not_inferred_from_a_beep(self):
        self.tone("sine=f=440:d=4:r=16000,afade=t=out:st=1.25:d=1.25")
        self.prepare()
        clip = self.extract()
        note = dict(start=1.25, end=2.5, status="核实无语音", kind="配乐", heard="持续音逐渐消失")
        direct = note | {"output_basis": "从播放的持续音实听到尾部淡出"}
        beep, unclear, incidental, music = self.note(
            clip, direct | {"kind": "提示音"}, direct | {"status": "听不清", "reason": "被遮盖"},
            note, direct)["items"]
        doc = self.root / "answer.json"
        event = dict(start=1.25, end=2.5, step="淡出", subject="音轨", position="试听段",
                     kind="输出", basis="回听到音量渐弱至无声", change="声音淡出")
        claim = dict(step="淡出", answer="声音淡出", kind="操作结果", status="已确认")
        for item in (beep, unclear, incidental, music):
            ids = [item["id"]]
            reply = dict(sent=[], read=[], status="完整通过", gaps=[],
                         events=[event | {"evidence": ids}], claims=[claim | {"evidence": ids}])
            doc.write_text(json.dumps(reply), encoding="utf-8")
            ok = item == music
            result = self.cli("tutorial", "steps", self.run_dir, doc, ok=ok)
            self.cli("video", "finalize", self.run_dir, doc, ok=ok)
        self.assertEqual(result["steps"][0]["output"], ["声音淡出"])
        saved = read(self.run_dir / "coverage.json")
        self.assertEqual(saved["claims"][0]["kind"], "输出")
        self.assertEqual(saved["audio"]["supported"], [music["id"]])

    def test_changed_soundtrack_and_song_never_prove_dialogue(self):
        self.prepare()
        clip = self.extract()
        self.tone("anullsrc=r=16000:cl=mono:d=4")
        silent = dict(start=1.25, end=2.5, kind="静音", status="核实无语音", heard="无可闻声音")
        self.note(clip, silent, ok=False)
        self.cli("audio", "discard", self.run_dir, clip["id"], "--reason", "换声")
        self.prepare()
        new = self.extract()
        self.assertNotEqual(new["sha256"], clip["sha256"])
        self.note(new, silent)
        self.assertEqual(read(self.run_dir / "transcript.json")["status"], "核实无语音")

        self.prepare()
        clip = self.extract()
        # Deliberately supplied labels exercise the evidence contract, not speech recognition.
        lyrics = dict(start=1.3, end=2, kind="歌词", status="已核听", heard="当时")
        song, = self.note(clip, lyrics)["items"]
        self.deliver(song["id"], kind="对白", ok=False)
        self.deliver(song["id"], kind="歌词")

    def test_preserves_unclear_overlapping_voice_and_conflicting_subtitle_timing(self):
        self.prepare()
        clip = self.extract()
        item = dict(start=1.3, end=2, status="听不清", kind="对白", heard="两人重叠发声",
                    speaker="未知", picture="反打听者", relation="画外音先入并延续",
                    subtitle={"start": 1.6, "end": 2.2, "text": "期末", "source": "外挂字幕"},
                    conflict="疑似听到“七”，不能仅靠同音转写定字")
        self.note(clip, item, ok=False)
        item["reason"] = "音色难分"
        self.note(clip, item | {"subtitle": item["subtitle"] | {"start": 0}}, ok=False)
        voice, = self.note(clip, item)["items"]
        self.assertEqual(read(self.run_dir / "transcript.json")["status"], "听不清")
        self.deliver(voice["id"], kind="对白", ok=False)
        self.deliver()
        body = (self.run_dir / "report.md").read_text(encoding="utf-8")
        for expected in ("听不清", "期末", "00:01.600", "音色难分", "反打听者", "重叠", "同音转写"):
            self.assertIn(expected, body)


    def review(self, action, *args, ok=True):
        return self.cli("review", action, self.run_dir, "sound", *args, ok=ok)

    def test_recheck_needs_an_actual_listening_record_and_can_revisit_the_original(self):
        self.prepare()
        self.review("open", "--start", "1", "--end", "3", "--question", "有无响声",
                    "--checked", "画面不足", "--high-impact")
        clip = self.review("start", "listen", "--start", "1.25", "--end", "2.5")
        solved = ["--gain", "fact", "--new", "短响", "--impact", "确认有提示音", "--solved"]
        self.review("finish", *solved, "--original", "f000002", "--check", "无画面", ok=False)
        item = dict(start=1.25, end=2.5, kind="提示音", status="核实无语音", heard="持续高音")
        entry, = self.note(clip, item)["items"]
        self.review("finish", *solved, "--original", entry["id"], "--check", "独立回听原声")
        self.deliver(entry["id"], kind="提示音")
        self.assertIn("独立回听原声", (self.run_dir / "report.md").read_text(encoding="utf-8"))

    def test_asr_alone_never_proves_listening_and_pause_cleans_up(self):
        self.prepare()
        self.review("open", "--start", "1", "--end", "3", "--question", "原话", "--checked", "无字幕")
        clip = self.review("start", "transcribe", "--start", "1.25", "--end", "2.5")
        err = self.cli("audio", "transcribe", self.run_dir, clip["id"], "--model",
                       self.root / "missing", ok=False)
        self.assertIn("本地模型", err["error"])
        self.review("finish", "--gain", "fact", "--new", "有对白", "--impact", "有对白",
                    "--solved", ok=False)
        self.review("pause", "--reason", "无权限", "--impact", "无法核声")
        self.assertFalse(Path(clip["wav"]).exists())
        self.deliver()
        audio = read(self.run_dir / "coverage.json")["audio"]
        self.assertEqual(audio["status"], "有轨未听")
        self.assertEqual(audio["read"], [])
        self.assertEqual(audio["unheard"], [[1, 3]])


    def test_fractional_aac_cut_binds_sample_times_and_unknown_delivery_to_actual_range(self):
        embedded = self.video.with_name("带声.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-i", self.video, "-f", "lavfi", "-i",
                        "sine=f=440:d=4:r=44100", "-c:v", "copy", "-c:a", "aac", embedded], check=True)
        self.video = embedded
        self.prepare(audio=False)
        clip = self.extract("2.07", "2.37")
        self.assertEqual(clip["range"], [2.07, 2.37])
        self.cli("audio", "discard", self.run_dir, clip["id"], "--sent", "--reason", "宿主未返回音频")
        self.deliver()
        audio = read(self.run_dir / "coverage.json")["audio"]
        self.assertEqual(audio["read_unknown"], [clip["id"]])
        self.assertEqual(audio["status"], "有轨未听")
        self.extract(ok=False)

    def test_local_only_and_mismatched_clip_cannot_supply_listening_evidence(self):
        self.prepare()
        media = read(self.run_dir / "media.json")
        media["local_only"] = True
        (self.run_dir / "media.json").write_text(json.dumps(media), encoding="utf-8")
        self.extract(ok=False)
        self.prepare()
        clip = self.extract()
        edited = Path(clip["wav"])
        edited.write_bytes(b"changed")
        self.note(clip, dict(start=1.25, end=2.5, kind="配乐", status="核实无语音", heard="纯音乐"),
                  ok=False)
        self.cli("audio", "discard", self.run_dir, clip["id"], "--reason", "放弃", ok=False)
        self.assertEqual(edited.read_bytes(), b"changed")
