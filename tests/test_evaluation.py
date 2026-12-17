"""Entirely synthetic examples, tested through the evaluator's command line."""
import json
import subprocess
import sys
import shutil
import uuid
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "evaluation" / "evaluate.py"


class Evaluation(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        self.path.mkdir()
        self.addCleanup(shutil.rmtree, self.path)

    def save(self, name, value):
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def call(self, *args, error=False):
        proc = subprocess.run([sys.executable, "-B", CLI, *args],
                              capture_output=True, cwd=self.path)
        if error:
            self.assertNotEqual(proc.returncode, 0)
            return proc.stderr.decode("utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_pair_by_case_route_and_round_before_statistics(self):
        rows = []
        for trial, first, follow in [(1, 90, 11), (2, 30, 62), (3, 40, 14)]:
            for stage, value in [("follow", follow), ("full", first)]:
                rows.append(dict(id=f"{trial}-{stage}", case="comic", route="x",
                                 trial=trial, stage=stage, status="ok",
                                 usage=dict(input_tokens=value-5, output_tokens=5,
                                            cached_input_tokens=3, reasoning_output_tokens=2)))
        report = self.call("usage", self.save("runs.json", rows))
        self.assertEqual(report["usage"]["total"], 247)
        self.assertEqual(report["usage"]["cached_input_tokens"], 18)
        self.assertEqual(report["usage"]["reasoning_output_tokens"], 12)
        self.assertEqual([v["total"] for v in report["cycles"]], [101, 92, 54])
        self.assertEqual(report["groups"], [
            dict(case="comic", route="x", n=3, median=92, minimum=54, maximum=101)])


    def test_failed_retries_included_substeps_and_unknown_cost(self):
        def attempt(key, stage, status="ok", n=10, **kw):
            usage = dict(input_tokens=n, output_tokens=1) if n is not None else None
            return dict(id=key, case="comic", route="x", trial=1, stage=stage,
                        status=status, usage=usage, **kw)

        rows = [attempt("failed", "full", "failed", n=4),
                attempt("success", "full", retry_events=3),
                attempt("vision", "review", included_in="success", n=8),
                attempt("last", "follow"), attempt("fix", "repair", "failed", n=None)]
        data = self.call("usage", self.save("runs.json", rows))
        self.assertEqual(data["usage"]["known_total"], 27)
        self.assertIsNone(data["usage"]["total"])
        self.assertIsNone(data["usage"]["cached_input_tokens"])
        self.assertEqual(data["unknown_ids"], ["fix"])
        self.assertEqual(data["cycles"][0]["total"], 27)
        self.assertEqual(data["cycles"][0]["attempt_ids"], ["failed", "success", "last"])
        self.assertEqual(data["stages"]["repair"]["failed"], 1)
        self.assertEqual(data["attempts"][1]["retry_events"], 3)
        rows[0]["usage"] = None
        data = self.call("usage", self.save("runs.json", rows))
        self.assertIsNone(data["groups"][0]["median"])
        self.assertIsNone(data["cycles"][0]["total"])
        self.assertIn("success", self.call("usage", self.save("bad.json", rows + [rows[1]]),
                                          error=True))


    def test_replay_uses_raw_records_and_reports_trial_level_discrepancies(self):
        uid = "d777b4"  # anonymous hash of synthetic thread
        record = dict(job=["clip", "c", "q", 1], thread_ids=["synthetic"], ok=True,
                      code=0, tool_calls=[], answers=[{"a": str(n)} for n in range(3)],
                      usage=dict(input_tokens=16, output_tokens=4, cached_input_tokens=5,
                                 reasoning_output_tokens=1, cache_write_input_tokens=0),
                      network_retries=1, seconds=4, cells=1, images=["sample"])
        self.save("records/clip/c/q/1.json", record)
        self.save("review/clip.json", {uid: dict(case="c", answers=record["answers"])})
        self.save("review/clip-auto.json", {uid: dict(case="c", content=[0, 0, 1],
                                                       clock=[1, 1, 0])})
        self.save("exceptions.json", {uid: {"1": 1}})
        (self.path / "usage.csv").write_text(
            "blind_id,total,correct,mask\n" + uid + ",22,1,100\n", encoding="utf-8")
        (self.path / "cycle.csv").write_text("first_id,follow_id,total\n", encoding="utf-8")
        report = self.call("history", self.path)
        self.assertEqual(report["usage"]["total"], 20)
        self.assertEqual(report["attempts"][0]["mask"], "100")
        self.assertEqual(report["errors"]["clip"]["content"], 1)
        self.assertEqual(report["errors"]["clip"]["time"], 1)
        self.assertFalse(report["human_reviewed"])
        self.assertIn(dict(id=uid, field="total", csv="22", actual="20"), report["differences"])

        # Missing usage must stay unknown even when the comparison CSV supplies a total.
        raw = self.save("records/clip/c/q/1.json", record | {"usage": None})
        report = self.call("history", self.path)
        self.assertEqual(report["unknown_ids"], [uid])
        self.assertIn(dict(id=uid, field="total", csv="22", actual="None"), report["differences"])
        self.assertIsNone(json.loads(raw.read_text(encoding="utf-8"))["usage"])


    def rubric(self):
        return dict(request="最后设置成多少？能判断是谁改的吗？",
                    conditions="private settings", questions={
                        "q": dict(tolerance=0.5, windows=[[1, 2], [5, 6]], facts={
                            "scale": dict(kind="parameter", value="-0.5 %", ignore=" "),
                            "who": dict(kind="unknown", value=None)})})

    def test_freeze_is_checked_and_views_are_separate(self):
        rubric = self.rubric()
        frozen = self.call("freeze", self.save("raw.json", rubric))
        source = self.save("frozen.json", frozen)
        self.assertEqual(self.call("request", source), {"request": rubric["request"]})
        raw = [dict(id=f"route-{n}", trial=3, notes="do not share", answers={
            "q": dict(text="unknown", times=[1], evidence=[1], private="hidden")
        }) for n in (1, 2)]
        view = self.call("blind", source, "--answers", self.save("raw.json", raw),
                         "--key", "key.json")
        mapping = json.loads((self.path / "key.json").read_text(encoding="utf-8"))
        self.assertEqual(set(view["forms"]), set(mapping))
        self.assertEqual(set(mapping.values()), {"route-1", "route-2"})
        for form in view["forms"].values():
            self.assertEqual(form, {"q": dict(text="unknown", times=[1], evidence=[1])})
        for secret in ("route-", "settings", "do not share", "hidden", "-0.5"):
            self.assertNotIn(secret, json.dumps(view))
        frozen["rubric"]["questions"]["q"]["tolerance"] = 2
        self.assertIn("digest", self.call("request", self.save("edited.json", frozen), error=True))


    def prepare(self, rubric, *papers):
        frozen = self.call("freeze", self.save("rules.json", rubric))
        source = self.save("frozen.json", frozen)
        batch = [dict(id=str(i), answers=p) for i, p in enumerate(papers)]
        packet = self.call("blind", source, "--answers", self.save("batch.json", batch),
                           "--key", "key.json")
        return ["score", source, "--answers", self.save("anon.json", packet)], packet["forms"]

    def test_cross_window_evidence_is_strict_and_human_review_is_separate(self):
        rubric = self.rubric()
        answers = {"q": dict(text="-0.5%，人物未知", times=[1.5, 5], evidence=[1, 4.99, 5.2])}
        args, forms = self.prepare(rubric, answers)
        uid = next(iter(forms))
        review = dict(by="ai", note="两处读数", facts={"scale": "-0.5%", "who": None},
                      direct=[1, 4.99], unsupported=[])
        opinions = {uid: {"q": review}}
        report = self.call(*args, "--reviews", self.save("reviews.json", opinions))
        row = report["papers"][uid]
        self.assertFalse(report["human_reviewed"])
        self.assertFalse(row["all_correct"])
        self.assertEqual(row["questions"]["q"]["missing_windows"], [2])
        self.assertEqual(row["questions"]["q"]["time_errors"], [0.5, 0.01])
        self.assertEqual(row["exact"], {"matched": 1, "required": 1})
        self.assertEqual(row["recall"], {"matched": 0, "required": 1})
        review.update(direct=[1, 5.2], by="human", source="simulated-review",
                      reviewer="synthetic", dispute="边界待核实")
        report = self.call(*args, "--reviews", self.save("reviews.json", opinions))
        self.assertFalse(report["human_reviewed"])
        review.update(decision="已看原图", note="合成示例")
        report = self.call(*args, "--reviews", self.save("reviews.json", opinions))
        self.assertTrue(report["human_reviewed"])
        self.assertTrue(report["papers"][uid]["all_correct"])
        review["direct"] = [1, 5.1]
        self.assertIn("evidence", self.call(*args, "--reviews",
                                         self.save("reviews.json", opinions), error=True))


    def test_error_distribution_distinguishes_unknown_missing_and_false_claims(self):
        rubric = self.rubric()
        first = rubric["questions"]["q"]
        first["facts"].update(sequence=dict(kind="order", value="AB"),
                              speaker=dict(kind="ownership", value="B"),
                              motion=dict(kind="motion", value="向左"),
                              line=dict(kind="text", value="未下单！", ignore="！"))
        rubric["questions"]["again"] = dict(tolerance=0, windows=[[1, 2]],
                                             facts={"line": first["facts"]["line"]})
        answers = {"q": dict(text="0.5%，A操作，BA，A发言，方向未知，未下单，已导出",
                             times=[1, 5], evidence=[1, 5]),
                   "again": dict(text="未下单", times=[1], evidence=[1])}
        args, forms = self.prepare(rubric, answers)
        uid = next(iter(forms))
        review = dict(by="ai", note="末句无证据",
                      facts=dict(scale="0.5%", who="A", sequence="BA", speaker="A",
                                 motion=None, line="未下单"),
                      direct=[1, 5], unsupported=["已导出"])
        opinions = {uid: {"q": review, "again": dict(
            by="ai", note="原文", facts={"line": "未下单"}, direct=[1], unsupported=[])}}
        report = self.call(*args, "--reviews", self.save("reviews.json", opinions))
        row = report["papers"][uid]
        self.assertEqual(row["recall"], {"matched": 1, "required": 5})
        self.assertEqual(row["exact"], {"matched": 1, "required": 2})
        self.assertEqual(row["errors"], dict(parameter=1, order=1, ownership=1, unknown=1,
                                              missing=1, unsupported=2))
        self.assertEqual(row["questions"]["q"]["mistakes"]["motion"], "missing")
        self.assertFalse(row["all_correct"])
        first["facts"]["scale"]["ignore"] = "-."
        self.assertIn("ignore", self.call("freeze", self.save("bad.json", rubric), error=True))


    def test_revision_requires_a_reason_and_rejudges_every_anonymous_paper(self):
        rubric = self.rubric()
        answers = {"q": dict(text="0.5% 归属不清", times=[1, 5], evidence=[1, 5])}
        args, forms = self.prepare(rubric, answers, answers)
        review = dict(by="ai", note="初判", direct=[1, 5], unsupported=[],
                      facts=dict(scale="0.5%", who=None))
        opinions = {uid: {"q": review} for uid in forms}
        args += ["--reviews", self.save("old.json", opinions)]
        rubric["questions"]["q"]["facts"]["scale"]["value"] = "0.5%"
        revision = self.call("freeze", self.save("corrected.json", rubric))
        args += ["--revision", self.save("revision.json", revision)]
        self.assertIn("reason", self.call(*args, error=True))
        review["note"] = "核对原图"
        args += ["--reason", "原标注多写负号", "--rejudgments", "new.json"]
        uid = next(iter(forms))
        self.save("new.json", {uid: opinions[uid]})
        self.assertIn("all papers", self.call(*args, error=True))
        self.save("new.json", opinions)
        report = self.call(*args)
        self.assertEqual(report["reason"], "原标注多写负号")
        self.assertEqual(report["before"]["packet_digest"], report["after"]["packet_digest"])
        for uid in forms:
            self.assertFalse(report["before"]["papers"][uid]["all_correct"])
            self.assertTrue(report["after"]["papers"][uid]["all_correct"])
            self.assertFalse(report["after"]["human_reviewed"])


    def test_extra_metered_review_belongs_to_one_cycle_only(self):
        def step(key, stage, **kw):
            return dict(id=key, stage=stage, case="c", route="x", trial=1, status="ok",
                        usage=dict(input_tokens=3, output_tokens=1), **kw)

        rows = [step("first", "full"), step("last", "follow"),
                step("separate", "review", charge_to="first"),
                step("already", "vision", included_in="first"), step("repair", "repair")]
        report = self.call("usage", self.save("runs.json", rows))
        self.assertEqual(report["usage"]["total"], 16)
        self.assertEqual(report["cycles"][0]["total"], 12)
        self.assertEqual(report["cycles"][0]["first"], 8)
        rows[2]["route"] = "other"
        self.assertIn("charge_to", self.call("usage", self.save("runs.json", rows), error=True))


    def test_omitted_question_and_absent_human_record_stay_unconfirmed(self):
        args, forms = self.prepare(self.rubric(), {})
        uid = next(iter(forms))
        review = dict(by="human", note="缺题", source="  ", reviewer="case",
                      direct=[], facts={}, unsupported=[])
        report = self.call(*args, "--reviews", self.save("reviews.json", {uid: {"q": review}}))
        self.assertFalse(report["human_reviewed"])
        row = report["papers"][uid]
        self.assertFalse(row["all_correct"])
        self.assertEqual(row["errors"], {"missing": 1, "unknown_omitted": 1, "time": 1})
        self.assertEqual(row["questions"]["q"]["missing_windows"], [1, 2])
