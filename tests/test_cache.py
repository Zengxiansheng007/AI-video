"""Read-only cache selection via the skill's CLI, using generated local tracks."""
import hashlib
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


def corrupt_audio(path):
    data = bytearray(path.read_bytes())
    pos = data.index(b"mdat") + 4
    data[pos:pos + 4096] = bytes(4096)
    path.write_bytes(data)


class Cache(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        root.mkdir()
        self.addCleanup(shutil.rmtree, root)
        self.cache = root / "缓存"
        self.library = root / "library"

    def item(self, part=1, title="教程", author="甲", duration=4, color="blue", audio=0):
        folder = self.cache / str(part)
        folder.mkdir(parents=True)
        total = 0
        for name, src in [("v", f"color={color}:s=64x48:r=4:d={duration}"),
                          ("a", f"sine=d={audio or duration}")]:
            file = folder / (name + ".m4s")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", src,
                            "-c:v", "mpeg4", "-f", "mp4", file], check=True)
            total += file.stat().st_size
            file.write_bytes(b"000000000" + file.read_bytes())
        info = dict(title=title, uname=author, duration=duration, bvid="BVtest", p=part,
                    status="completed", progress=100, totalSize=total, loadedSize=total,
                    uid="excluded")
        (folder / "videoInfo.json").write_text(json.dumps(info), encoding="utf-8")
        return folder

    def cli(self, *args):
        result = subprocess.run([sys.executable, *args], capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertNotIn("excluded", result.stdout)
        return json.loads(result.stdout)

    def test_prefixed_tracks_reopen_in_authorized_range_without_copies(self):
        folder = self.item()
        video, audio = folder / "v.m4s", folder / "a.m4s"
        before = [hashlib.sha256(f.read_bytes()).hexdigest() for f in (video, audio)]
        result = self.cli(SCRIPTS / "video.py", "prepare", video, "--audio", audio,
                          "--archive", self.library, "--last", "2", "--step", "2")
        run = Path(result["run"])
        self.cli(SCRIPTS / "video.py", "extract", run, "--start", "3", "--end", "4")
        media = read(run / "media.json")
        self.assertEqual([media["source"], media["audio"]], [str(video), str(audio)])
        self.assertEqual([media["sha256"], media["audio_sha256"]], before)
        self.assertEqual([hashlib.sha256(f.read_bytes()).hexdigest() for f in (video, audio)], before)
        self.assertEqual([f["time"] for f in read(run / "coverage.json")["frames"]], [2, 3])
        self.assertLessEqual({f.suffix for f in self.library.rglob("*") if f.is_file()}, {".json", ".png"})

    def test_local_only_withholds_identity_candidates_and_results_and_rejects_nested_library(self):
        self.item()
        self.item(2)
        output = self.select("--pick", "title=教程", "--pick", "bv=BVtest", "p=1",
                             "--pick", "title=无匹配", "--local-only")
        self.assertEqual(len(output), 3)
        for item in output:
            self.assertEqual(set(item), {"status", "reason"})
            self.assertEqual(item["status"], "分析受阻")
            self.assertIn("仅本地", item["reason"])
        coverage = read(next(self.library.rglob("coverage.json")))
        self.assertEqual([coverage["read"], coverage["sent"], coverage["extra_cost_cny"]], [[], [], 0])
        self.library = self.cache / "nested"
        blocked, = self.select("--pick", "title=教程", "p=1")
        self.assertIn("独立", blocked["reason"])
        self.assertFalse(self.library.exists())

    def test_bad_download_missing_track_bad_decode_or_wrong_size_do_not_block_other_rows(self):
        broken = self.item()
        (broken / "v.m4s").write_bytes(b"bad media")
        missing = self.item(2)
        (missing / "a.m4s").unlink()
        for part, overrides in [(3, {"progress": 60}), (4, {"totalSize": 1, "loadedSize": 1})]:
            info = self.item(part) / "videoInfo.json"
            info.write_text(json.dumps(read(info) | overrides), encoding="utf-8")
        self.item(5, title="保留")
        a, b, c, d, good = self.select("--pick", "bv=BVtest", "p=1", "--pick", "bv=BVtest", "p=2",
                                      "--pick", "bv=BVtest", "p=3", "--pick", "bv=BVtest", "p=4",
                                      "--pick", "title=保留", "--start", "1", "--end", "3")
        for row, reason in zip((a, b, c, d), ("解码", "音轨", "下载", "大小")):
            self.assertEqual(row["status"], "分析受阻")
            self.assertIn(reason, row["reason"])
        self.assertEqual(good["range"], [1, 3])
        self.assertEqual([Path(good["run"]) / "media.json"], list(self.library.rglob("media.json")))

    def test_two_selected_rows_keep_sources_times_evidence_and_reports_separate(self):
        first = self.item()
        second = self.item(2, title="教程 下", author="乙", duration=5, color="red")
        left, right = self.select("--pick", "prefix=教", "author=乙", "duration=5",
                                  "--pick", "bv=BVtest", "p=1", "--last", "2", "--step", "2")
        runs = [Path(x["run"]) for x in (left, right)]
        self.assertNotEqual(runs[0].parent.parent, runs[1].parent.parent)
        self.assertNotEqual(*(read(run / "coverage.json")["frames"][0]["id"] for run in runs))
        for i, (folder, run, text, start) in enumerate(zip(
                (second, first), runs, ("红色", "蓝色"), (3, 2))):
            media = read(run / "media.json")
            self.assertEqual(media["cache"]["p"], 2 - i)
            self.assertEqual(media["range"], [start, start + 2])
            self.assertEqual(media["source"], str(folder / "v.m4s"))
            self.assertEqual(media["audio"], str(folder / "a.m4s"))
            self.assertNotIn("excluded", str(media))
            frame, = read(run / "coverage.json")["frames"]
            self.assertEqual(frame["time"], start)
            ids = [frame["id"]]
            reply = dict(sent=ids, read=ids, usage={"tokens": i + 10}, status="完整通过", gaps=[],
                         events=[dict(start=start, end=start+1, subject="屏幕", change=text, evidence=ids)],
                         claims=[dict(status="已确认", answer=text, evidence=ids)])
            path = run / "answer.json"
            path.write_text(json.dumps(reply), encoding="utf-8")
            if i == 0:
                other = subprocess.run([sys.executable, SCRIPTS / "video.py", "finalize",
                                        runs[1], path], capture_output=True)
                self.assertNotEqual(other.returncode, 0)
            self.cli(SCRIPTS / "video.py", "finalize", run, path)
            coverage = read(run / "coverage.json")
            self.assertEqual(coverage["usage"]["tokens"], i + 10)
            self.assertIn(text, (run / "report.md").read_text(encoding="utf-8"))
            self.assertEqual(read(run / "timeline.json")[0]["change"], text)

    def select(self, *args):
        return self.cli(SCRIPTS / "cache.py", "--root", self.cache,
                        "--archive", self.library, *args)["items"]

    def test_direct_entry_never_searches_other_folders(self):
        self.cache = self.item()
        self.item(2)
        one, other = self.select("--pick", "title=教程", "--pick", "bv=BVtest", "p=2")
        self.assertEqual(one.get("selected", {}).get("p"), 1)
        self.assertIn("无匹配", other["reason"])

    def test_reviewed_duration_uses_real_end_and_records_nominal_gap(self):
        info = self.item(duration=3.75) / "videoInfo.json"
        info.write_text(json.dumps(read(info) | {"duration": 5}), encoding="utf-8")
        pick = ("--pick", "title=教程", "duration=5", "--last", "1")
        strict, = self.select(*pick)
        self.assertIn("时长", strict["reason"])
        self.assertFalse(self.library.exists())
        chosen, = self.select(*pick, "--reviewed-duration")
        self.assertEqual(chosen["range"], [2.75, 3.75])
        self.assertEqual(chosen["duration_delta"], 1.25)
        media = read(Path(chosen["run"]) / "media.json")
        cache = media["cache"]
        self.assertEqual([cache["duration"], media["duration"], cache["duration_delta"]], [5, 3.75, 1.25])
        self.assertTrue(cache["duration_reviewed"])
        self.assertEqual(cache["audio_decoded"], [2.75, 3.75])

    def test_default_identifies_reviewable_difference_without_assuming_completion(self):
        info = self.item() / "videoInfo.json"
        info.write_text(json.dumps(read(info) | {"duration": 6}), encoding="utf-8")
        strict, = self.select("--pick", "bv=BVtest")
        self.assertIn("标称 6 秒", strict["reason"])
        self.assertIn("实长 4.000 秒", strict["reason"])
        self.assertIn("复核", strict["reason"])
        reviewed, = self.select("--reviewed-duration", "--pick", "bv=BVtest")
        self.assertEqual(reviewed["duration_delta"], 2)
        self.assertEqual(reviewed["range"], [0, 4])

    def test_review_rejects_other_durations_incomplete_downloads_and_overruns(self):
        info = self.item() / "videoInfo.json"
        base = read(info) | {"duration": 6}
        for changes, reason in [
            ({"duration": 7}, "时长"), ({"duration": 2}, "时长"), ({"duration": 5.5}, "时长"),
            ({"duration": "6"}, "时长"), ({"progress": 99}, "下载"), ({"loadedSize": 1}, "下载"),
            ({"status": "pending"}, "下载"), ({"totalSize": 1, "loadedSize": 1}, "大小"),
            ({"status": None}, "时长"), ({}, "范围"),
        ]:
            with self.subTest(changes=changes):
                data = {k: v for k, v in (base | changes).items() if v is not None}
                info.write_text(json.dumps(data), encoding="utf-8")
                blocked, = self.select("--reviewed-duration", "--pick", "bv=BVtest",
                                       "--end", "2" if changes else "5")
                self.assertIn(reason, blocked["reason"])
        self.assertFalse(self.library.exists())

    def test_review_applies_to_one_unambiguous_pick_and_still_checks_sync_and_decode(self):
        first = self.item()
        for folder in (first, self.item(2, audio=2)):
            info = folder / "videoInfo.json"
            info.write_text(json.dumps(read(info) | {"duration": 6}), encoding="utf-8")
        pick = ("--reviewed-duration", "--pick", "bv=BVtest")
        ambiguous, = self.select(*pick)
        self.assertEqual(ambiguous["status"], "待选择")
        many = self.select(*pick, "p=1", "--pick", "bv=BVtest", "p=2")
        for item in many:
            self.assertIn("复核", item["reason"])
        skew, = self.select(*pick, "p=2")
        self.assertIn("音画", skew["reason"])
        corrupt_audio(first / "a.m4s")
        corrupt, = self.select(*pick, "p=1")
        self.assertIn("解码", corrupt["reason"])
        self.assertFalse(self.library.exists())

    def test_duration_sync_audio_decode_and_sidecar_version(self):
        sub = self.item() / "clip.srt"
        sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nhello\n", encoding="utf-8")
        self.item(2, audio=2)
        info = self.item(3) / "videoInfo.json"
        info.write_text(json.dumps(read(info) | {"duration": 9}), encoding="utf-8")
        corrupt_audio(self.item(4) / "a.m4s")
        good, skew, wrong, corrupt = self.select(
            "--pick", "bv=BVtest", "p=1", "--pick", "bv=BVtest", "p=2",
            "--pick", "bv=BVtest", "p=3", "--pick", "bv=BVtest", "p=4", "--end", "2")
        self.assertIn("音画", skew["reason"])
        self.assertIn("时长", wrong["reason"])
        self.assertIn("解码", corrupt["reason"])
        media = read(Path(good["run"]) / "media.json")
        self.assertEqual(media["subtitle_sha256"], hashlib.sha256(sub.read_bytes()).hexdigest())
        self.assertEqual(media["cache"]["audio_decoded"], [0, 2])
        self.assertIn("未核验", media["sync"])

    def test_same_title_and_bv_need_disambiguation_only_for_conflicting_rows(self):
        self.item()
        self.item(2, author="乙", duration=5)
        a, b, c = self.select("--pick", "title=教程", "--pick", "bv=BVtest",
                              "--pick", "title=教程", "author=甲", "duration=5")
        for row in (a, b):
            self.assertEqual(row["status"], "待选择")
            self.assertEqual([(x["author"], x["p"], x["duration"]) for x in row["candidates"]],
                             [("甲", 1, 4), ("乙", 2, 5)])
        self.assertEqual(c["status"], "分析受阻")
        self.assertIn("无匹配", c["reason"])
        self.assertFalse(self.library.exists())
