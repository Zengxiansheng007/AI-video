"""Public evaluator: synthetic old samples, no access to a real answer key."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "evaluation" / "evaluate.py"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RegressionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tasks = {}
        self.papers = {}
        self.answers = {}
        for case, count in zip("MRT", (4, 7, 7)):
            for prefix, size in (("W", count), ("P", 6), ("X", 6), ("F", 1)):
                self.sample(prefix + case, size)

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def sample(self, task, size):
        prefix, case = task
        version = hashlib.sha256((("old" if prefix == "W" else "later") + case).encode()).hexdigest()
        self.tasks[task] = dict(version=version, rules=[dict(windows=[[1, 2]], expected="red")
                                                       for _ in range(size)])
        archive = "run-" + (("X" + case) if prefix == "F" else task)
        origin = 10 if prefix == "P" else 0
        span = [origin, origin + (12 if prefix == "P" else 23)]
        times = [1, 2, 4, 4.9996]
        frames, cells, labels = [], [], []
        for i, label in enumerate(times):
            pts = origin + label
            name = f"frames/{i}.png"
            digest = sha(self.write(archive + "/" + name, i))
            frames.append(dict(id=str(i), path=name, time=pts, sha256=digest))
            labels.append(round(label, 3))
            cells.append(dict(id=str(i), pts=pts, t=round(label, 3), sha=digest))
        self.write(archive + "/media.json", dict(version=version, range=span, duration=23,
                                                  sha256=version, audio_sha256=version))
        self.write(archive + "/index.json", dict(version=version, range=span, pts=[x["time"] for x in frames]))
        self.write(archive + "/coverage.json", dict(frames=frames))
        page = self.write(task + "/page.jpg", "page")
        questions = ["color?"] * (1 if prefix == "W" else size)
        packet = self.write(task + "/index.json", dict(version=version, origin=origin, cells=cells,
                                                        questions=questions, ranges=[span],
                                                        images=[dict(name=page.name, sha=sha(page), times=labels)]))
        self.tasks[task].update(archive=archive, packet=task + "/index.json", packet_sha256=sha(packet),
                                questions=questions, origin=origin, span=span, video=version, audio_track=version)
        if prefix == "W":
            self.tasks[task].update(audio="background music", unknown="who?", scope=[0, 12])
            self.write(archive + "/transcript.json", dict(version=version,
                       clips={"c": dict(range=[0, 12], sent=True, pending=False, listener="tester", sha256=version)},
                       items=[dict(clip="c", start=0, end=12, status="已核听", heard="music")]))
        trials = [0] if prefix == "W" else [1, 2, 3]
        for trial in trials:
            key = task + str(trial)
            self.answers[key] = dict(key=key, version=version, packet=sha(packet),
                                     prior="X" + key[1:] if prefix == "F" else None,
                                     sessions=[key], tools=[], code=0,
                                     answers=[dict(a="red, person unclear", t=[1]) for _ in range(size)])
            self.papers[key] = dict(reviews=[dict(note="color agrees", direct=[1], errors=[], unsupported=[])
                                             for _ in range(size)])

            if prefix == "W":
                self.papers[key].update(heard="music", listening="music only", unknown="person unclear",
                                        clip="c", audio_errors=[], clip_sha256=version)

    def run_report(self, *, fails=None, pin=None):
        ref = self.write("reference.json", dict(reference="r2", tasks=self.tasks))
        for key, paper in self.papers.items():
            paper["receipt"] = key + ".json"
            paper["sha256"] = sha(self.write(paper["receipt"], self.answers[key]))
        reviews = self.write("reviews.json", dict(current=self.papers, history=[{"id": "old"}],
                                                  prompted=[{"id": "repair"}]))
        proc = subprocess.run([sys.executable, "-B", CLI, "regression", ref, "--sha256", pin or sha(ref),
                               "--reviews", reviews], capture_output=True, encoding="utf-8")
        if fails:
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(fails, proc.stderr)
            return
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_reports_every_round_and_never_substitutes_history_or_prompted_answers(self):
        del self.papers["FR2"]
        report = self.run_report()
        self.assertEqual(len(report["rows"]), 18 + 39 * 3)
        self.assertEqual(report["rounds"]["XR2"]["correct"], 6)
        self.assertEqual(report["rounds"]["XR2"]["required"], 7)
        self.assertEqual(report["rounds"]["XR1"]["correct"], 7)
        self.assertEqual(report["unresolved"], ["FR2.1"])
        self.assertEqual(report["history"], [{"id": "old"}])
        self.assertEqual(report["prompted"], [{"id": "repair"}])
        self.assertEqual(report["rows"]["PM1.2"]["reference"], "r2")
        self.assertFalse(report["all_correct"])

    def test_requires_direct_pts_in_each_window_and_real_input_frames(self):
        self.tasks["PM"]["rules"][0]["windows"] = [[1, 2], [4, 5]]
        self.answers["PM1"]["answers"][1]["t"] = [1.9]
        self.papers["PM1"]["reviews"][1]["direct"] = [2]
        self.papers["PM1"]["reviews"][2]["direct"] = [1.1]
        self.answers["PM1"]["answers"][3]["t"] = [1.5]
        self.answers["PM1"]["answers"][4]["t"] = [1.501]
        rows = self.run_report()["rows"]
        self.assertEqual(rows["PM1.1"]["missing_windows"], [2])
        self.assertEqual(rows["PM1.2"]["missing_windows"], [1])
        self.assertIn("unavailable evidence", rows["PM1.3"]["errors"])
        self.assertEqual(rows["PM1.4"]["evidence"][0]["pts"], 11)
        self.assertTrue(rows["PM1.4"]["correct"])
        self.assertEqual(rows["PM1.5"]["time_errors"], [0.501])
        self.assertFalse(rows["PM1.5"]["correct"])
        self.write("run-PM/frames/0.png", "tampered")
        self.run_report(fails="frame")

    def test_checks_batch_isolation_and_same_trial_followup_from_raw_receipts(self):
        self.assertTrue(self.run_report()["all_correct"])
        self.answers["PM1"]["sessions"] = self.answers["PM2"]["sessions"]
        self.answers["PR1"]["version"] = "other-cut"
        self.answers["FT2"]["prior"] = "XT1"
        self.answers["FM2"]["packet"] = self.answers["XM2"]["packet"]
        self.answers["XT3"]["tools"] = ["lookup"]
        self.answers["XR1"]["key"] = "PR1"
        report = self.run_report()
        for key in ["PM1", "PM2", "PR1", "FT2", "FM2", "XT3", "FT3", "XR1", "FR1"]:
            with self.subTest(key=key):
                self.assertIn("identity", report["rows"][key + ".1"]["errors"])
        self.assertEqual(report["rounds"]["XT2"]["correct"], 6)
        self.assertEqual(report["rounds"]["XT3"]["correct"], 0)
        self.assertEqual(report["rounds"]["XT1"]["correct"], 7)

    def test_reviews_keep_semantics_literals_unknowns_and_listening_independent_of_hits(self):
        rules = self.tasks["PM"]["rules"]
        rules[0]["literals"] = ["Red"]
        rules[1]["unknown"] = "who?"
        rules[2]["motion"] = True
        reviews = self.papers["PM1"]["reviews"]
        reviews[1]["unknown"] = "person unclear"
        reviews[3]["errors"] = ["left and right reversed"]
        reviews[4]["unsupported"] = ["date invented"]
        reviews[5]["note"] = ""
        self.papers["WM0"]["audio_errors"] = ["mistaken speaker"]
        self.papers["WR0"]["unknown"] = "absent"
        self.papers["WT0"]["clip_sha256"] = "different-audio"
        rows = self.run_report()["rows"]
        self.assertIn("literal", rows["PM1.1"]["errors"])
        self.assertTrue(rows["PM1.2"]["correct"])
        self.assertIn("unknown", rows["PM2.2"]["errors"])
        self.assertIn("motion", rows["PM1.3"]["errors"])
        self.assertIn("left and right reversed", rows["PM1.4"]["errors"])
        self.assertIn("unsupported", rows["PM1.5"]["errors"])
        self.assertIn("missing review", rows["PM1.6"]["errors"])
        self.assertIn("audio", rows["WM0.1"]["errors"])
        self.assertIn("unknown", rows["WR0.2"]["errors"])
        self.assertIn("audio", rows["WT0.1"]["errors"])

    def check_literals(self, examples):
        for rule, answer, (literal, text, _) in zip(
                self.tasks["PT"]["rules"], self.answers["PT1"]["answers"], examples, strict=True):
            rule["literals"] = [literal]
            answer["a"] = text
        rows = self.run_report()["rows"]
        for i, (literal, text, correct) in enumerate(examples, 1):
            with self.subTest(literal=literal, answer=text):
                self.assertEqual(rows[f"PT1.{i}"]["errors"], [] if correct else ["literal"])

    def test_numeric_literals_keep_sign_decimal_and_unit_boundaries_in_chinese_text(self):
        self.check_literals([("0.5秒", "停留10.5秒后恢复", False),
                             ("0.5秒", "停留0.5秒后恢复", True),
                             ("0.5", "参数为-0.5", False),
                             ("5", "参数为5.1", False),
                             ("5m", "长度为5mm", False),
                             ("未提交", "显示未提交的原文", True)])

    def test_fullwidth_signs_and_compound_units_are_significant_in_numeric_literals(self):
        self.check_literals([("0.5秒", "设置为－0.5秒", False),
                             ("0.5秒", "设置为＋0.5秒", False),
                             ("5米", "速度为5米/秒", False),
                             ("5m", "速度为5m ／ s", False),
                             ("5米/秒", "速度为5米/秒后减速", True),
                             ("5米", "移动5米后停止", True)])

    def test_replays_pinned_criteria_and_preserves_unreviewed_answers(self):
        self.run_report(pin="0" * 64, fails="SHA-256")
        self.tasks["XR"]["rules"][0]["windows"] = [[4.99, 5]]
        self.answers["XR1"]["answers"][0]["t"] = [5]
        self.papers["XR1"]["reviews"][0]["direct"] = [5]
        self.papers["XR1"]["reviews"][1]["dispute"] = "wrong attribution?"
        self.papers["XR1"]["reviews"].pop()
        rows = self.run_report()["rows"]
        self.assertTrue(rows["XR1.1"]["correct"])
        self.assertIn("disputed", rows["XR1.2"]["errors"])
        self.assertIn("missing review", rows["XR1.6"]["errors"])
        self.assertEqual(rows["XR1.6"]["answer"], self.answers["XR1"]["answers"][5])
        self.tasks["PM"]["audio_track"] = "swapped"
        self.run_report(fails="source")
