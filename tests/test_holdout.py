"""Exercise the offline holdout CLI with fictional papers and receipts."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1] / "evaluation"
REQUEST = "$video-analysis 请分析整片，给出完整时间线、依据、覆盖与缺口。"
FOLLOW = "最后选中的比例？"
SETTINGS = dict(model="demo", reasoning="low", device="local", output="timeline")
SOURCE = hashlib.sha256(b"synthetic").hexdigest()


def rules():
    controls = dict(category="tutorial", difficulty="hard", sample="holdout", exposed=False,
                    tuned=False, version="demo-v1", sha256=SOURCE, duration=10, audio="track1",
                    subtitles="none", follow=FOLLOW, settings=SETTINGS, allow_clip=False,
                    allow_audio=True, audio_comparable=True,
                    reference="independent log #1", independent=True, exhaustive=True,
                    strategies={"G": "combined v1", "H": "local v1"}, screening="screen #1")
    return dict(request=REQUEST, conditions=controls, questions={
        "change": dict(stage="full", tags=["boundary", "unsampled"], tolerance=0.2,
                       windows=[[4, 5], [5, 6]], facts={"old": dict(kind="text", value="16:9"),
                                                       "new": dict(kind="parameter", value="1:1")}),
        "sound": dict(stage="full", tags=["audio"], tolerance=0, windows=[[9, 10]],
                      facts={"ding": dict(kind="semantic", value="铃声"),
                             "who": dict(kind="unknown", value=None)}),
        "later": dict(stage="follow", tags=[], tolerance=0.1, windows=[[5, 6]],
                      facts={"new": dict(kind="parameter", value="1:1")})})


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class Holdout(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.rules = rules()

    def cli(self, *args, script="holdout.py", ok=True):
        run = subprocess.run([sys.executable, ROOT / script, *args], cwd=self.root,
                             capture_output=True, encoding="utf-8")
        self.assertEqual(run.returncode == 0, ok, run.stderr)
        return json.loads(run.stdout) if ok else run.stderr

    def freeze(self):
        write(self.root / "rules.json", self.rules)
        frozen = self.cli("freeze", "rules.json")
        write(self.root / "frozen.json", frozen)
        return frozen

    def test_only_release_the_current_request_and_freeze_alternating_order(self):
        frozen = self.freeze()
        self.assertEqual(frozen["rubric"]["conditions"]["order"], [["G", "H"], ["H", "G"], ["G", "H"]])
        self.assertEqual(self.cli("request", "frozen.json"), {"request": REQUEST})
        self.assertEqual(self.cli("request", "frozen.json", "--follow"), {"request": FOLLOW})
        frozen["rubric"]["conditions"]["strategies"]["G"] = "modified"
        write(self.root / "frozen.json", frozen)
        self.assertIn("digest", self.cli("request", "frozen.json", ok=False))
        self.rules["request"] += " 提示：4 秒处"
        write(self.root / "rules.json", self.rules)
        self.assertIn("request", self.cli("freeze", "rules.json", ok=False))

    def report(self, ok=True):
        write(self.root / "ledger.json", self.ledger)
        args = []
        if hasattr(self, "reviews"):
            write(self.root / "reviews.json", self.reviews)
            args.extend(["--answers", "anon.json", "--reviews", "reviews.json", "--key", "key.json"])
        return self.cli("report", "frozen.json", "ledger.json", *args, ok=ok)

    def test_no_candidate_or_missing_rounds_preserve_reasons_and_retest_conditions(self):
        self.rules["conditions"]["strategies"] = {}
        self.ledger = dict(frozen=self.freeze()["digest"], attempts=[], reasons=["初筛未过"])
        result = self.report()
        self.assertEqual(result["qualified"], [])
        self.assertIn("no_candidate", result["limits"])
        self.assertEqual(result["reasons"], ["初筛未过"])
        self.assertTrue(result["retest"])
        self.rules = rules()
        self.ledger["frozen"] = self.freeze()["digest"]
        result = self.report()
        self.assertIsNone(result["plugin_full"])
        self.assertEqual(result["routes"]["G"]["status"], "unverified")
        self.assertEqual([r["trial"] for r in result["routes"]["G"]["rounds"]], [1, 2, 3])
        self.assertIn("missing_cycle", result["routes"]["G"]["rounds"][0]["limits"])

    def run_batch(self):
        frozen = self.freeze()
        rows = []
        self.ledger = dict(frozen=frozen["digest"], attempts=rows, independent_review=True)
        for i, order in enumerate(frozen["rubric"]["conditions"]["order"], 1):
            for route in order:
                uid = f"{route}-{i}"
                for stage, tokens in [("full", (100, 10, 50)[i-1]), ("follow", (2, 110, 2)[i-1])]:
                    row = dict(id=f"{uid}-{stage}", route=route, trial=i, stage=stage,
                               status="ok", session=uid, usage=dict(input_tokens=tokens, output_tokens=2,
                               cached_input_tokens=1, reasoning_output_tokens=1), seconds=5, cost=0,
                               meter="host-log:" + uid + stage, maintenance="included in base",
                               complete=True, plugin=[], basis="increment",
                               billing=dict(context="included", tools="included", text="included",
                                            images="included", audio="included", video="none",
                                            output="included", reasoning="included", review="included",
                                            extra="included", plugin="none"))
                    rows.append(row)
        return rows

    def test_pair_before_medians_with_linked_review_failed_attempt_and_side_tasks(self):
        rows = self.run_batch()
        rows.extend([dict(rows[0], stage=kind, id=kind, session=kind, meter=kind) for kind in ("clip", "version", "reuse")])
        rows.insert(0, dict(rows[0], id="failed", status="failed", reason="timeout", meter="failure",
                            session="failure",
                            usage=dict(input_tokens=1, output_tokens=0)))
        rows[1]["billing"] = dict(rows[1]["billing"], review="separate")
        rows.append(dict(rows[1], id="review", stage="review", charge_to="G-1-full", meter="review",
                         usage=dict(input_tokens=4, output_tokens=1)))
        rows.append(dict(rows[1], id="detail", stage="extra", included_in="G-1-full"))
        result = self.report()
        g = result["routes"]["G"]
        self.assertEqual([r["visible"]["total"] for r in g["rounds"]], [112, 124, 56])
        self.assertEqual(g["cycle_stats"], dict(minimum=56, median=112, maximum=124))
        self.assertEqual(g["rounds"][0]["visible"]["seconds"], 20)
        self.assertEqual(set(result["side_tasks"]), {"clip", "version", "reuse"})
        self.assertEqual(result["accounting"]["usage"]["failed"], 1)
        self.assertEqual(g["status"], "unverified")
        rows[0]["usage"] = None
        result = self.report()
        self.assertIsNone(result["routes"]["G"]["cycle_stats"])
        self.assertIn("failed", result["accounting"]["unknown_ids"])

    def review_batch(self, omit=False):
        rows = self.run_batch()
        papers = []
        for first, follow in zip(rows[::2], rows[1::2]):
            first["answers"] = dict(change=dict(text="16:9 改成 1:1", times=[4, 5], evidence=[4, 5]),
                                    sound=dict(text="铃声，谁触发未知", times=[9], evidence=[9]))
            follow["answers"] = dict(later=dict(text="1:1", times=[5], evidence=[5]))
            if omit and first is rows[0]:
                del first["answers"]["change"]
            papers.append(dict(id=first["id"], answers=first["answers"] | follow["answers"]))
        write(self.root / "papers.json", papers)
        anon = self.cli("blind", "frozen.json", "--answers", "papers.json", "--key", "key.json",
                        script="evaluate.py")
        write(self.root / "anon.json", anon)
        self.key = json.loads((self.root / "key.json").read_text(encoding="utf-8"))
        self.reviews = {}
        for key, answers in anon["forms"].items():
            by = dict(by="human", source=f"review-{key}", reviewer="judge", note="合成判例", unsupported=[])
            self.reviews[key] = dict(
                change=dict(by, direct=[4, 5], facts=dict(old="16:9", new="1:1")) if "change" in answers
                else dict(by, direct=[], facts={}),
                sound=dict(by, heard_original=True, direct=[9], facts=dict(ding="铃声", who=None)),
                later=dict(by, direct=[5], facts=dict(new="1:1")))
        return rows

    def test_follow_cannot_repair_a_missed_event_and_swapped_stages_cannot_pass(self):
        rows = self.review_batch(omit=True)
        result = self.report()["routes"]["G"]
        self.assertEqual(result["status"], "failed")
        grade = result["rounds"][0]["grade"]
        self.assertEqual(grade["questions"]["change"]["missing_windows"], [1, 2])
        self.assertEqual(grade["questions"]["change"]["mistakes"], {"old": "missing", "new": "missing"})
        self.assertEqual(grade["exact"], {"matched": 1, "required": 2})
        rows[0]["answers"]["later"] = rows[1]["answers"].pop("later")
        self.assertIn("stage", self.report(ok=False))

    def measured_batch(self, rehearsal=False):
        rows = self.review_batch()
        c = self.rules["conditions"]
        (self.root / "logs").mkdir()
        for row in rows:
            uid, first = row["session"], row["stage"] == "full"
            row.update(version=c["version"], sha256=SOURCE, audio=c["audio"], subtitles=c["subtitles"],
                       settings=SETTINGS, strategy=c["strategies"][row["route"]],
                       request=REQUEST if first else FOLLOW, archive=f"archive-{uid}",
                       isolated=True, range=[0, 10], plugin=[],
                       gaps=[], coverage=[[0, 6], [6, 10]], cold=first,
                       capture=f"capture-{uid}", sent=[[8, 10]], heard=[[8.8, 9.8]], listen="original")
            if rehearsal:
                row.update(complete=False, usage=None, meter=None, heard=[], listen="transcript")
            trace = json.dumps(row, ensure_ascii=False).encode()
            row["log"] = hashlib.sha256(trace).hexdigest()
            (self.root / "logs" / (row["log"] + ".json")).write_bytes(trace)
        return rows

    def test_only_three_isolated_cold_cycles_from_the_formal_whole_input_can_qualify(self):
        rows = self.measured_batch()
        self.assertEqual(self.report()["qualified"], ["G", "H"])
        rows[0]["range"] = [1, 10]
        rows[1]["session"] = "new"
        rows[2]["capture"] = rows[0]["capture"]
        rows[4]["cold"] = False
        rows[6]["strategy"] = "retuned"
        rows[8]["request"] += " 9秒处"
        rows[10]["session"] = rows[0]["session"]
        result = self.report()
        self.assertEqual(result["qualified"], [])
        limits = {issue for route in result["routes"].values() for r in route["rounds"] for issue in r["limits"]}
        self.assertTrue({"not_whole", "not_continuous", "reused_capture", "not_cold",
                         "different_setup", "different_request", "reused_session"} <= limits, limits)
        rows[:4] = rows[2:4] + rows[:2]
        self.assertIn("out_of_order", self.report()["limits"])

    def test_missing_or_noncomparable_original_audio_and_unresolved_reviews_never_pass(self):
        rows = self.measured_batch()
        rows[0]["heard"] = [[8, 8.8]]
        rows[2]["listen"] = "transcript"
        rows[4]["sent"] = []
        uid = {v: k for k, v in self.key.items()}
        self.reviews[uid["G-2-full"]]["change"].update(dispute="需确认")
        self.reviews[uid["G-3-full"]]["sound"]["heard_original"] = False
        self.reviews[uid["H-3-full"]]["later"].update(by="ai")
        result = self.report()
        self.assertEqual(result["qualified"], [])
        for route, reasons in {"G": ["unheard:sound", "human_review", "unheard:sound"],
                               "H": ["unheard:sound", "unheard:sound", "human_review"]}.items():
            rounds = result["routes"][route]["rounds"]
            self.assertEqual(result["routes"][route]["status"], "unverified")
            for item, reason in zip(rounds, reasons):
                self.assertIn(reason, item["limits"])

    def test_regression_tuned_sources_missing_annotation_and_unknown_billing_are_explicit(self):
        self.rules["conditions"].update(sample="regression", tuned=True, exposed=True, reference="",
                                        independent=False, exhaustive=False, audio_comparable=False)
        rows = self.measured_batch()
        rows[1]["complete"] = False
        rows[2].pop("meter")
        self.ledger["independent_review"] = False
        result = self.report()
        self.assertEqual(result["qualified"], [])
        self.assertTrue({"regression_only", "missing_reference", "not_independent"} <= set(result["limits"]))
        for route in result["routes"].values():
            self.assertIsNone(route["cycle_stats"])
            self.assertIn("unknown_cost", route["rounds"][0]["limits"])
            self.assertIn("no_comparable_original", route["rounds"][0]["limits"])

    def test_clip_permission_and_billing_cover_metadata_and_combined_plugin_ranges(self):
        self.rules["conditions"]["allow_clip"] = True
        rows = self.measured_batch()
        rows[0]["plugin"] = ["call"]
        rows[0]["billing"]["plugin"] = "separate"
        result = self.report()
        self.assertIn("plugin_unaccounted", result["routes"]["G"]["rounds"][0]["limits"])
        self.assertIsNone(result["routes"]["G"]["cycle_stats"])
        call = dict(id="call", stage="plugin", kind="metadata", charge_to=rows[0]["id"],
                    route="G", trial=1, range=[0, 5], status="ok", seconds=1, cost=0,
                    complete=True, basis="increment", meter="clip-log", maintenance="base", usage=None)
        rows.append(call)
        self.assertEqual(self.report()["qualified"], ["H"])
        call["usage"] = dict(input_tokens=3, output_tokens=1)
        self.assertEqual(self.report()["qualified"], ["G", "H"])
        call["range"] = [0, 10]
        self.assertIn("plugin", self.report(ok=False))
        call["range"] = [0, 5]
        rows.append(dict(call, id="second", kind="analysis", range=[5, 10], meter="clip-log2"))
        rows[0]["plugin"].append("second")
        self.assertIn("plugin", self.report(ok=False))
        rows[-1].update(range=[5, 9], route="H", charge_to=rows[2]["id"])
        self.assertIn("plugin", self.report(ok=False))

    def test_inventory_without_references_then_one_tutorial_never_fills_the_other_types(self):
        empty = self.cli("inventory")
        self.assertEqual(set(empty["missing_samples"]), {"comic", "drama", "tutorial"})
        self.assertIn("inset_text", empty["unverified"])
        self.measured_batch()
        write(self.root / "result.json", self.report())
        report = self.cli("inventory", "result.json")
        self.assertEqual(report["missing_samples"]["tutorial"], ["normal"])
        self.assertNotIn("boundary", report["unverified"])
        self.assertNotIn("unsampled", report["unverified"])
        self.assertIn("tone", report["unverified"])
        self.assertIn("comic_changes", report["unverified"])
        self.assertEqual(report["missing_samples"]["drama"], ["normal", "hard", "holdout"])

    def test_visible_totals_cannot_stand_for_incremental_costs_or_continuous_sessions(self):
        rows = self.measured_batch()
        rows[0]["basis"] = "cumulative"
        rows[2]["billing"]["tools"] = "unknown"
        rows[4]["meter"] = rows[5]["meter"]
        rows[7]["session"] = "fresh"
        rows[8]["billing"].pop("review")
        rows[10]["billing"]["plugin"] = "separate"
        result = self.report()
        self.assertEqual(result["qualified"], [])
        for route in result["routes"].values():
            self.assertIsNone(route["cycle_stats"])
            self.assertTrue(all(r["limits"] for r in route["rounds"]))

    def test_tampered_source_trace_and_partial_scan_prevent_qualification(self):
        rows = self.measured_batch()
        (self.root / "logs" / (rows[0]["log"] + ".json")).write_text("{}", encoding="utf-8")
        rows[2]["coverage"] = [[0, 5], [5.1, 10]]
        result = self.report()
        self.assertEqual(result["qualified"], [])
        self.assertIn("missing_proof", result["routes"]["G"]["rounds"][0]["limits"])
        self.assertIn("coverage_gap", result["routes"]["H"]["rounds"][0]["limits"])


if __name__ == "__main__":
    # Emit a deliberately incomplete rehearsal without access to any video.
    case = Holdout()
    case.root = Path(sys.argv[1])
    case.root.mkdir()
    case.rules = rules()
    case.rules["conditions"].update(sample="regression", exposed=True, tuned=True,
                                    reference="synthetic", exhaustive=False)
    case.measured_batch(rehearsal=True)
    case.ledger.update(independent_review=False, reasons=["合成预演，无真实素材、真人裁决或实际用量"])
    for opinions in case.reviews.values():
        for opinion in opinions.values():
            opinion.update(by="ai", heard_original=False)
            opinion.pop("reviewer")
    write(case.root / "report.json", case.report())
