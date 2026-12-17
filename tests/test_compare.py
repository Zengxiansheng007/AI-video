"""Cross-route evidence and visibility through the public comparison CLI."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "skills/video-analysis/scripts/video.py"
COMPARE = ROOT / "evaluation/compare.py"


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Comparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        cls.root.mkdir()
        cls.addClassCleanup(shutil.rmtree, cls.root)
        cls.src = cls.root / "src" / "video.mp4"
        cls.src.parent.mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=s=64x48:r=24:d=3", "-f", "lavfi", "-i", "sine=duration=3",
                        "-c:v", "mpeg4", "-c:a", "aac", cls.src], check=True)

        def prepare(*bounds):
            output = subprocess.check_output([
                sys.executable, VIDEO, "prepare", cls.src, "--archive", cls.root / "library",
                "--question", "画面有什么变化？", *bounds])
            return Path(json.loads(output)["run"])

        cls.full = prepare()
        cls.clip = prepare("--start", "1", "--end", "2.5")
        cls.policy = dict(model="demo", reasoning="low", device="test", output="分项列出时间及证据",
                          trial=1, allow_clip=True, order="交替", review="先补看再作答",
                          strategies={k: f"路线 {k}" for k in "ABCDEFGH"},
                          windows={"clip": [[1, 2], [2, 2.5]], "full": [[0, 1], [1, 3]]})

    def setUp(self):
        self.work = self.root / uuid.uuid4().hex
        self.work.mkdir()

    def cli(self, *args, ok=True):
        p = subprocess.run([sys.executable, COMPARE, *args], cwd=self.work, capture_output=True,
                           encoding="utf-8")
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        return json.loads(p.stdout) if ok and p.stdout else p.stderr

    def freeze(self, **changes):
        self.cli("freeze", self.clip, self.full, write(self.work / "policy.json", self.policy | changes),
                 "--out", "frozen.json")
        return read(self.work / "frozen.json")

    def test_same_request_version_tracks_scope_and_settings_are_locked_before_runs(self):
        plan = self.freeze()["plan"]
        self.assertEqual(plan["question"], "画面有什么变化？")
        self.assertEqual(plan["ranges"], {"clip": [1, 2.5], "full": [0, 3]})
        self.assertEqual(plan["version"], read(self.full / "media.json")["version"])
        self.assertEqual(plan["streams"][0]["avg_frame_rate"], "24/1")
        self.assertEqual(plan["policy"], self.policy)
        self.assertEqual(plan["extra_cost_limit"], 0)
        self.assertNotIn(str(self.src), json.dumps(plan))
        error = self.cli("freeze", self.full, self.full, "policy.json", ok=False)
        self.assertIn("clip", error)

    def observed(self, frozen, route="B"):
        folder = self.work / "packs" / "clip" / route
        folder.mkdir(parents=True)
        frames = []
        for n, frame in enumerate(read(self.clip / "coverage.json")["frames"]):
            file = f"{n}.png"
            shutil.copyfile(self.clip / frame["path"], folder / file)
            frames.append(dict(id=f"f{n}", file=file, t=n, time=n+1, sha256=frame["sha256"]))
        index = dict(question="画面有什么变化？", range=[1, 2.5], frames=frames)
        write(folder / "index.json", index)
        return dict(route=route, scope="clip", mode="visual", run=route + "1",
                    packet_index_sha256=hashlib.sha256((folder / "index.json").read_bytes()).hexdigest(),
                    version=frozen["plan"]["version"], engine="ffmpeg", candidates=3,
                    settings={k: self.policy[k] for k in ("model", "reasoning", "device", "output")},
                    attempts=[dict(step="extract", status="failed", reason="no frames"),
                              dict(step="retry", status="ok")],
                    sent=["f0", "f1"], read=["f0"],
                    events=[dict(text="颜色发生变化", evidence=["f0"])],
                    gaps=["未确认第二帧"], usage={"input_tokens": 12})

    def report(self, frozen, *rows, ok=True):
        obs = write(self.work / "observations.json", dict(frozen=frozen["digest"], rows=rows))
        return self.cli("report", "frozen.json", "packs", obs, ok=ok)

    def test_missing_reads_usage_semantics_and_whole_plugin_are_never_inferred(self):
        frozen = self.freeze()
        row = self.observed(frozen)
        data = self.report(frozen, row)
        clips = data["visual"]["clip"]
        self.assertEqual(set(clips), set("ABCDEFGH"))
        self.assertIsNone(data["visual"]["full"]["A"])
        self.assertIsNone(data["audio"]["full"]["A"])
        self.assertEqual(clips["G"]["status"], "missing")
        self.assertIsNone(clips["G"]["read"])
        self.assertIsNone(clips["G"]["candidates"])
        self.assertEqual(clips["B"]["candidates"], 3)
        self.assertEqual(clips["B"]["read_unknown"], ["f1"])
        self.assertEqual(clips["B"]["windows"][1]["packed"], ["f1"])
        self.assertEqual(clips["B"]["windows"][1]["read"], [])
        self.assertEqual(clips["B"]["windows"][0]["cited"], ["f0"])
        self.assertIsNone(clips["B"]["review"])
        self.assertIsNone(clips["B"]["visible_total"])
        self.assertEqual(clips["B"]["attempts"], row["attempts"])
        self.assertEqual(clips["B"]["events"], row["events"])
        self.assertEqual(data["audio"]["clip"]["B"]["status"], "missing")
        self.assertIn("unread", self.report(frozen, row | {"read": []}, ok=False))
        self.assertIn("not sent", self.report(frozen, row | {"sent": []}, ok=False))
        self.assertIn("range", self.report(frozen, row | {"scope": "full"}, ok=False))

    def test_separate_conditions_and_do_not_treat_same_images_as_independent_review(self):
        frozen = self.freeze()
        c = self.observed(frozen, "C")
        d = self.observed(frozen, "D")
        other = self.observed(frozen, "E")
        other["settings"]["reasoning"] = "high"
        review = dict(by="ai", note="第一段已核，第二段缺失", supported=["f0"], missing=["第二段"])
        data = self.report(frozen, c | dict(review=review), d, other)
        self.assertEqual(data["visual"]["clip"]["E"]["status"], "missing")
        self.assertEqual(data["incompatible"][0]["different"], ["reasoning"])
        self.assertEqual(data["visual"]["clip"]["C"]["review"], review)
        self.assertEqual(data["visual"]["clip"]["C"]["windows"][0]["supported"], ["f0"])
        pair = data["shared"][0]
        self.assertEqual(pair["routes"], ["C", "D"])
        self.assertEqual(pair["same_bytes_at"], [1, 2])
        self.assertEqual(pair["same_engine"], True)
        self.assertFalse(pair["independent_review"])
        self.assertIn("unread", self.report(frozen, c | dict(review=review | {"supported": ["f1"]}),
                                             ok=False))
        self.assertIn("duplicate run", self.report(frozen, c, d | dict(run=c["run"]), ok=False))
        self.assertIn("version", self.report(frozen, c | dict(version="wrong"), ok=False))

    def test_local_only_blocks_export_and_permission_applies_even_to_plugin_metadata(self):
        local = subprocess.check_output([sys.executable, VIDEO, "prepare", self.src, "--archive",
                                         self.work / "private", "--local-only"])
        self.assertNotIn("run", json.loads(local))
        private = next((self.work / "private").rglob("media.json")).parent
        frozen = self.freeze(allow_clip=False)
        self.assertIn("local-only", self.cli("freeze", self.clip, private, "policy.json", ok=False))
        row = self.observed(frozen, "G")
        calls = [{"kind": "metadata", "range": [1, 1.5]}]
        self.assertIn("plugin", self.report(frozen, row | dict(plugin=calls), ok=False))
        blocked = dict(route="A", scope="clip", mode="visual", status="blocked", reason="not allowed",
                       version=row["version"], run="blocked", settings=row["settings"], attempts=[])
        data = self.report(frozen, blocked, row)
        self.assertEqual(data["visual"]["clip"]["A"]["status"], "blocked")
        self.assertIsNone(data["visual"]["clip"]["A"]["visible_total"])
        self.assertIn("plugin", self.report(frozen, blocked | dict(scope="full"), ok=False))
        self.assertIn("plugin", self.report(frozen, blocked | dict(plugin=calls), ok=False))

    def test_audio_requires_actual_listening_separate_from_visual_and_estimates(self):
        frozen = self.freeze()
        row = self.observed(frozen)
        heard = dict(sent=[[1, 2.5]], heard=[[1, 1.5]], note="只听到前半秒")
        item = row | dict(run="sound", mode="audio", audio=heard,
                          usage={"input_tokens": 9, "output_tokens": 3, "cached_input_tokens": 4})
        data = self.report(frozen, row, item)
        self.assertEqual(data["audio"]["clip"]["B"]["visible_total"], 12)
        self.assertEqual(data["audio"]["clip"]["B"]["audio"], heard)
        self.assertIsNone(data["visual"]["clip"]["B"]["visible_total"])
        heard["heard"] = []
        self.assertIn("audio", self.report(frozen, row, item, ok=False))
        self.assertIn("audio", self.report(frozen, row | {"audio": heard}, ok=False))
        self.assertIn("audio", self.report(frozen, row | dict(mode="audio"), ok=False))

    def test_reject_changed_packet_or_frozen_conditions(self):
        frozen = self.freeze()
        row = self.observed(frozen)
        self.assertIn("packet digest", self.report(frozen, row | {"packet_index_sha256": "other"},
                                                    ok=False))
        folder = self.work / "packs/clip/B"
        index = read(folder / "index.json")
        index["frames"][0]["t"] = 1
        write(folder / "index.json", index)
        self.assertIn("offset", self.report(frozen, row, ok=False))
        index["frames"][0]["t"] = 0
        write(folder / "index.json", index)
        (folder / "0.png").write_bytes(b"changed")
        self.assertIn("image", self.report(frozen, row, ok=False))
        frozen["plan"]["ranges"]["full"] = [0, 4]
        write(self.work / "frozen.json", frozen)
        self.assertIn("frozen", self.report(frozen, row, ok=False))

    def test_composition_brackets_cuts_with_real_pts_and_recomputes_gaps(self):
        subprocess.run([sys.executable, VIDEO.with_name("timeline.py"), "scan", self.full],
                       check=True, capture_output=True)
        signal = dict(version=read(self.full / "media.json")["version"], range=[0, 3],
                      base=[0.5], cuts=[1.01])
        source = write(self.work / "signals.json", signal)
        result = self.cli("select", self.full, source)
        self.assertEqual(result["times"], [0, 0.5, 1, 25/24, 71/24])
        self.assertEqual(result["gaps"], [])
        write(source, signal | {"cuts": []})
        without_detector = self.cli("select", self.full, source)
        self.assertEqual(without_detector["times"], [0, 0.5, 1, 2, 71/24])
        self.assertEqual(without_detector["gaps"], [[0.5, 71/24]])
        write(source, signal | {"base": [3]})
        self.assertIn("range", self.cli("select", self.full, source, ok=False))
