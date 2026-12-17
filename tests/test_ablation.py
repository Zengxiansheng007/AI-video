"""Public replay of private, independently captured component-removal trials."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid


CLI = Path(__file__).resolve().parents[1] / "evaluation/ablation.py"
SETTINGS = dict(model="demo", reasoning="low", device="local", output="events")
GROUPS = dict(G=None, N1="E", N2="C", N3="F", N4="A", N5="OCR")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    return sha(path.read_bytes())


class Ablation(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.policy = dict(SETTINGS, trial=1, allow_clip=False, windows={"clip": [[2, 3]]},
                           strategies={"G": "independent index and detector"}, sample="holdout", cut=sha(b"cut"))
        self.plan = dict(policy=self.policy, version="v1", ranges={"clip": [2, 3], "full": [0, 5]},
                         question="画面内容？", extra_cost_limit=0)
        self.rows = []

    def add(self, group, trial=1, image=b"red", text="红色", used=("E", "C"), key="1"):
        folder = self.root / ("" if trial == 1 else f"round{trial}") / "packs/clip" / group
        folder.mkdir(parents=True)
        (folder / "frame.png").write_bytes(image)
        frame = dict(id=key, file="frame.png", time=2, t=0, sha256=sha(image))
        index = write(folder / "index.json", dict(question="画面内容？", range=[2, 3], frames=[frame]))
        run = f"trial-{trial}-{group}"
        attempts = [dict(step="extract", status="ok")]
        for component in ["E", "C", "F", "A", "OCR"]:
            if component == GROUPS[group]:
                attempts.append(dict(step=component, status="skipped", reason="removed"))
            elif component in used:
                attempts.append(dict(step=component, status="ok"))
            else:
                attempts.append(dict(step=component, status="skipped", reason="no gap"))
        out = folder.parents[2] / "out/clip" / group
        out.mkdir(parents=True)
        events = [json.dumps(dict(run=run, g=group, scope="clip", step=a["step"], code=0))
                  for a in attempts if a["status"] == "ok"]
        log = sha("\n".join(events).encode())
        (out / "log.jsonl").write_bytes("\n".join(events).encode())
        write(out / "receipt.json", dict(id=run, index=index, seconds=1.5, group=group, scope="clip",
                                         log=log, source=sha(b"cut")))
        row = dict(group=group, trial=trial, run=run, session=run+"-session", version="v1",
                   settings=SETTINGS, packet_index_sha256=index, prompt_sha256=sha(b"question"),
                   attempts=attempts, engine="local", candidates=1, sent=[key], read=[key],
                   events=[dict(text=text, evidence=[key])], gaps=[],
                   answer_seconds=3, usage=dict(input_tokens=10, output_tokens=2))
        self.rows.append(row)
        return row

    def report(self, ok=True):
        digest = sha(json.dumps(self.plan, sort_keys=True, ensure_ascii=False).encode())
        write(self.root / "frozen.json", dict(plan=self.plan, digest=digest))
        write(self.root / "observations.json", dict(frozen=digest, scope="clip", rows=self.rows))
        process = subprocess.run([sys.executable, CLI, "frozen.json", "observations.json"],
                                 cwd=self.root, capture_output=True, encoding="utf-8")
        self.assertEqual(process.returncode == 0, ok, process.stderr)
        return json.loads(process.stdout) if ok else process.stderr

    def test_five_pairs_separate_trigger_input_and_read_changes_from_answer_variation(self):
        self.add("G")
        self.add("N1", image=b"blue", text="蓝色")
        self.add("N2", text="偏红")
        self.add("N3").update(read=[], events=[], gaps=["无法确认"])
        self.add("N4")
        self.add("N5")
        pairs = self.report()["pairs"]
        self.assertEqual(list(pairs), ["N1", "N2", "N3", "N4", "N5"])
        a, b, c = (pairs[k]["trials"][0] for k in ("N1", "N2", "N3"))
        self.assertEqual((a["component"], a["triggered"]), ("E", True))
        self.assertTrue(a["input_changed"] and a["read_changed"])
        self.assertFalse(a["same_input_different_answer"])
        self.assertFalse(b["input_changed"] or b["read_changed"])
        self.assertTrue(b["same_input_different_answer"])
        self.assertFalse(c["triggered"] or c["input_changed"])
        self.assertTrue(c["read_changed"])
        self.assertIsNone(c["fixed_missing"])
        self.assertTrue(all(pair["benefit"] is None for pair in pairs.values()))

    def test_renumbering_identical_frames_never_establishes_a_gain_or_answer_change(self):
        for trial in (1, 2, 3):
            for group, key, tokens in (("G", "1", 10), ("N1", "renamed", 20)):
                row = self.add(group, trial, key=key)
                row["usage"]["input_tokens"] = tokens
                row.update(usage_complete=True, review=dict(by="human", note="匿名核对",
                           reviewer="A", source="test", supported=[key], missing=[], errors=[]))
        result = self.report()
        pair = result["pairs"]["N1"]
        self.assertIsNone(pair["benefit"])
        self.assertIn("same_input", pair["limits"])
        self.assertEqual(result["same_input_variations"], [])
        for trial in pair["trials"]:
            self.assertFalse(trial["input_changed"])
            self.assertFalse(trial["read_changed"])
            self.assertFalse(trial["same_input_different_answer"])

    def test_no_reused_session_static_deletion_or_second_disabled_component(self):
        g, n = self.add("G"), self.add("N1")
        n["session"] = g["session"]
        self.assertIn("session", self.report(False))
        n["session"] = "new"
        n["attempts"][2].update(status="skipped", reason="removed")
        self.assertIn("removal", self.report(False))
        n["attempts"][2] = dict(step="C", status="ok")
        (self.root / "out/clip/N1/log.jsonl").write_bytes(b"changed")
        self.assertIn("capture", self.report(False))

    def test_accounting_keeps_plugin_included_separate_and_unknown_costs_distinct(self):
        self.policy["allow_clip"] = True
        g = self.add("G", used=("C", "E", "A"))
        self.add("N4")
        cost = dict(input_tokens=4, cached_input_tokens=3, output_tokens=1)
        g["plugin"] = [dict(kind="metadata", range=[2, 3], included=True, usage=cost),
                       dict(kind="analysis", range=[2, 3], included=False, usage=cost),
                       dict(kind="analysis", range=[2, 3], included=None, usage=None)]
        g["extra"] = [dict(step="retry", status="failed", usage=None)]
        g["usage_complete"] = True
        record = self.report()["rows"][0]
        self.assertEqual(record["known_tokens"], 17)
        self.assertEqual(record["elapsed_seconds"], 4.5)
        self.assertEqual(record["plugin_tokens"], [5, 5, None])
        self.assertIsNone(record["total_tokens"])
        self.policy["allow_clip"] = False
        self.assertIn("plugin denied", self.report(False))
        self.policy["allow_clip"] = True
        self.rows[-1]["plugin"] = g["plugin"]
        self.assertIn("trigger", self.report(False))

    def test_quality_changes_are_in_direction_of_adding_component_to_G(self):
        g, n = self.add("G"), self.add("N1", image=b"blue", text="蓝色")
        common = dict(by="ai", note="逐图对照", supported=["1"])
        g.update(review=dict(common, missing=["片尾"], errors=["归属"]))
        n.update(review=dict(common, missing=["切点"], errors=["时间"]))
        item = self.report()["pairs"]["N1"]["trials"][0]
        self.assertEqual(item["fixed_missing"], ["切点"])
        self.assertEqual(item["new_missing"], ["片尾"])
        self.assertEqual(item["new_errors"], ["归属"])
        self.assertEqual(item["fixed_errors"], ["时间"])
        self.assertIn("unverified", item["limits"])
        self.assertIn("new_errors", item["limits"])
        n["settings"] = dict(SETTINGS, model="other")
        item = self.report()["pairs"]["N1"]["trials"][0]
        self.assertIn("incompatible", item["limits"])
        self.assertIsNone(item["fixed_missing"])

    def test_stable_only_for_three_independent_matched_holdout_trials(self):
        review = dict(by="human", note="匿名核对", reviewer="A", source="test",
                      supported=["1"], missing=[], errors=[])
        for trial in [1, 2, 3]:
            g = self.add("G", trial)
            n1 = self.add("N1", trial, image=b"blue")
            n2 = self.add("N2", trial, image=b"green")
            for row in [g, n1, n2]:
                row.update(review=review, usage_complete=True)
            n1.update(review=dict(review, missing=["切点"]))
            n2["usage"]["input_tokens"] = 20
            if trial == 2:
                self.assertIsNone(self.report()["pairs"]["N1"]["benefit"])
        pairs = self.report()["pairs"]
        self.assertEqual(pairs["N1"]["benefit"], {"fixed_missing": ["切点"]})
        self.assertEqual(pairs["N2"]["benefit"], {"saved_tokens": [10, 10, 10]})
        n1["review"]["missing"] = ["片尾"]
        n2["usage_complete"] = False
        pairs = self.report()["pairs"]
        self.assertIsNone(pairs["N1"]["benefit"])
        self.assertIsNone(pairs["N2"]["benefit"])
        n1["review"]["missing"] = ["切点"]
        self.policy["sample"] = "regression"
        self.assertIsNone(self.report()["pairs"]["N1"]["benefit"])

    def test_human_label_without_reviewer_source_or_dispute_resolution_is_unverified(self):
        for trial in (1, 2, 3):
            for group, image in (("G", b"red"), ("N1", b"blue")):
                row = self.add(group, trial, image=image)
                row["review"] = dict(by="human", note="匿名核对", reviewer="A", source="test",
                                     supported=["1"], missing=[] if group == "G" else ["切点"], errors=[])
        complete = row["review"]
        for missing in [dict(reviewer="", source=""), dict(reviewer=" "), dict(source=" "),
                        dict(dispute="漏了切点？", decision="")]:
            with self.subTest(missing=missing):
                row["review"] = complete | missing
                pair = self.report()["pairs"]["N1"]
                self.assertIn("unverified", pair["limits"])
                self.assertIsNone(pair["trials"][-1]["passed"][1])
                self.assertIsNone(pair["benefit"])
        row["review"]["decision"] = "确实漏了"
        self.assertEqual(self.report()["pairs"]["N1"]["benefit"], {"fixed_missing": ["切点"]})

    def test_blocked_is_kept_separate_from_missing_and_unverified(self):
        g = self.add("G")
        n = self.add("N1")
        n.update(status="blocked", reason="answer failed", usage=None, answer_seconds=22,
                 events=[], sent=[], read=[])
        n.pop("session")
        data = self.report()
        self.assertEqual(data["rows"][1]["reason"], "answer failed")
        self.assertEqual(data["rows"][1]["elapsed_seconds"], 23.5)
        self.assertIn("blocked", data["pairs"]["N1"]["limits"])
        self.assertIn("incomplete", data["pairs"]["N2"]["limits"])
        self.assertNotIn("blocked", data["pairs"]["N2"]["limits"])
        self.assertIsNone(data["pairs"]["N1"]["benefit"])

    def test_hashed_capture_must_show_fresh_scan_and_only_retained_components(self):
        self.add("G")
        self.add("N1")
        out = self.root / "out/clip/N1"
        log, proof = out / "log.jsonl", out / "receipt.json"
        for steps in (["C"], ["extract", "C", "E"]):
            events = [json.dumps(dict(g="N1", scope="clip", step=name, code=0)) for name in steps]
            log.write_bytes("\n".join(events).encode())
            data = json.loads(proof.read_text(encoding="utf-8"))
            write(proof, dict(data, log=sha(log.read_bytes())))
            self.assertIn("capture", self.report(False))

    def test_flags_repeated_inputs_across_rounds_and_failed_detectors(self):
        self.add("G", text="一张红图")
        self.add("N1", image=b"blue")
        g = self.add("G", trial=2, text="红色画面")
        self.add("N1", trial=2, image=b"blue")
        g["attempts"][1].update(status="failed", reason="probe failure")
        report = self.report()
        self.assertEqual(report["same_input_variations"], [["trial-1-G", "trial-2-G"]])
        self.assertIn("failed_component", report["pairs"]["N1"]["limits"])
