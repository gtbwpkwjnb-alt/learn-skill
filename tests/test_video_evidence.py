"""Offline regression tests. No real vault writes, network requests or models."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts.analysis_pipeline import bind_evidence, validate_ranking
from scripts import video_evidence as video


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.media = self.root / "本地 视频.mp4"
        self.media.write_bytes(b"sample")
        self.caption = self.root / "test.srt"
        self.caption.write_text("1\n00:00:00,000 --> 00:00:02,500\n讲解内容\n", encoding="utf8")
        self.frame = self.root / "V001.jpg"
        self.frame.write_bytes(b"picture")
        self.digest = hashlib.sha256(b"picture").hexdigest()
        self.manifest = self.root / "evidence.json"
        self.manifest.write_text(json.dumps(dict(schema=1, duration=4, mode="rea-video",
            speech=[dict(id="A001", start=0, text="讲解内容")],
            visual=[dict(id="V001", image=self.frame.name, start=2.125, sha256=self.digest,
                         text="字幕 文字")])) , encoding="utf8")

    def bind(self, key, quote, **kwargs):
        entry = dict(text="要点", evidence=quote, evidence_id=key, **kwargs)
        return bind_evidence({"core_points":[entry]}, self.manifest)[0]["core_points"][0]

    def test_actual_time_replaces_claimed_time(self):
        self.assertEqual(self.bind("A001","讲解", timestamp="99:00")["timestamp"], "00:00.000")
        self.assertEqual(self.bind("V001","字幕文字", reviewed=True)["time"], "00:02.125")

    def test_modality_and_source_id(self):
        for key, quote in [("A001", "字幕文字"), ("V001","讲解"), ("A999","讲解"), ("A001","")]:
            with self.assertRaises(ValueError):
                self.bind(key, quote, reviewed=True)

    def test_unreviewed_visual(self):
        with self.assertRaises(ValueError):
            self.bind("V001","字幕文字")

    def test_image_tamper(self):
        self.frame.write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            self.bind("V001","字幕文字",reviewed=True)

    def test_manual_observation_bound_to_image_only(self):
        obs = self.bind("V001","图示",reviewed=True,frame_sha256=self.digest)
        self.assertIn("读图记录", obs["evidence"])
        for key, digest in [("A001", self.digest), ("V001","wrong")]:
            with self.assertRaises(ValueError):
                self.bind(key,"图示", reviewed=True,frame_sha256=digest)

    def test_caption_out_of_bounds(self):
        with self.assertRaises(ValueError):
            video.timed_text(video.read_srt(self.caption), 1)

    def test_cross_cut_speech_and_image_boundary(self):
        def timeline(path, directory, duration, warnings):
            (directory / "V001.jpg").write_bytes(b"picture")
            return "rea-video", [dict(start=0,end=2),dict(start=2,end=4)], [dict(start=2,image="V001.jpg")]
        with patch.object(video, "probe",return_value=(4, True)), patch.object(video,"timeline",timeline), \
                patch.object(video,"recognize"):
            manifest = video.build(self.media, self.root, self.caption)
        data = json.loads(manifest.read_text(encoding="utf8"))
        self.assertEqual([s["speech"] for s in data["shots"]], [["A001"],["A001"]])
        self.assertEqual([s["visual"] for s in data["shots"]], [[],["V001"]])
        self.assertTrue(manifest.with_name("证据索引.md").exists())

    def test_list_cues_cover_tail_but_not_a_single_repeated_number(self):
        rows = [dict(id=f"A{i}", start=t, text=txt) for i, (t, txt) in
                enumerate([(0, "第三名"), (4, "第 2 篇"), (8, "第一名呢？")])]
        self.assertEqual(video.review_points(rows[:1] * 4, 15), [])
        picks = video.review_points(rows, 15)
        self.assertEqual([cue for _, cue in picks], ["A0", "A1", "A2", "end"])
        self.assertTrue(all(0 <= t < 15 for t, _ in picks))

    def test_large_lists_bound_extra_work_and_keep_ends(self):
        rows = [dict(id=f"A{i}", start=10*i, text=f"第{i+1}项") for i in range(90)]
        picks = video.review_points(rows, 900)
        self.assertEqual((len(picks), picks[0][1], picks[-2][1], picks[-1][1]),
                         (17, "A0", "A89", "end"))

    def test_failed_extra_frame_does_not_remove_representatives(self):
        rows = [dict(id=f"A{i}", start=3*i, text=f"第{i+1}条") for i in range(3)]
        images, warnings = [{"start": 2.5}], []
        with patch.object(video, "run", side_effect=OSError()):
            video.add_review_frames(self.media, self.root, images, rows, 15, warnings)
        self.assertEqual(images, [{"start": 2.5}])
        self.assertEqual(len(warnings), 3)

    def test_extra_frame_time_is_approximate(self):
        data = json.loads(self.manifest.read_text(encoding="utf8"))
        data["visual"][0]["cue"] = "A001"
        self.manifest.write_text(json.dumps(data), encoding="utf8")
        self.assertEqual(self.bind("V001","字幕文字", reviewed=True)["time"], "约00:02.125")

    def test_list_rejects_gaps_duplicate_ranks_and_invented_open_title(self):
        entry = dict(rank=2, status="named", title="乙", text="要点")
        for other in [entry, dict(entry, rank=1, status="open"), dict(entry, rank=3),
                      dict(entry, rank=True), dict(entry, rank=1, title="")]:
            with self.assertRaises(ValueError):
                validate_ranking(dict(total=2, items=[entry,other]))
        with self.assertRaises(ValueError):
            validate_ranking(dict(total=2, items=[entry]))

    def test_cli_ranking_preserves_open_slot_and_validates_source(self):
        import subprocess
        import sys
        ranking = self.root / "ranking.json"
        dest = self.root / "note.md"
        data = dict(total=2,items=[
            dict(rank=2,status="named",title="乙",text="简介|举例",evidence_id="V001",
                 evidence="字幕",reviewed=True),
            dict(rank=1,status="open",text="提问",evidence_id="A001",evidence="讲解内容")])
        cmd = [sys.executable, "-B", "-X", "utf8", str(Path(video.__file__).with_name("assemble_md.py")),
               "--url","https://example.org","--title","示例","--platform","test",
               "--task-id","abc123","--ranking-file",str(ranking),"--video-evidence",str(self.manifest),"--out",str(dest)]
        (self.root / "证据索引.md").write_text("index", encoding="utf8")
        manifest = json.loads(self.manifest.read_text(encoding="utf8"))
        manifest.update(sha256=self.digest, warnings=[])
        self.manifest.write_text(json.dumps(manifest), encoding="utf8")
        ranking.write_text(json.dumps(data), encoding="utf8")
        subprocess.run(cmd, check=True, capture_output=True)
        text = dest.read_text(encoding="utf8")
        from urllib.parse import unquote
        self.assertIn('task_id: "abc123"', text)
        self.assertIn("[查看本批次证据索引](证据索引.md)", unquote(text))
        self.assertNotIn(str(self.root), text)
        self.assertIn("明确列出 1 项，留给观众 1 项", text)
        self.assertIn(r"简介\|举例", text)
        self.assertIn("00:02.125", text)
        data["items"][1]["evidence"] = "错误引文"
        ranking.write_text(json.dumps(data), encoding="utf8")
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.assertEqual(text, dest.read_text(encoding="utf8"))

    def test_douyin_description_attribution_only(self):
        from scripts.douyin_playwright_extract import author_from_description
        self.assertEqual(author_from_description("主题 - 小甲于20261101发布在抖音，其他"), "小甲")
        self.assertEqual(author_from_description("主题 - 未认证"), "")

    def test_manual_review_frames_respect_limits_and_sort(self):
        with patch.object(video, "probe", return_value=(10, True)):
            for values in [[float("nan")], [-1], [10], [1]*17]:
                with self.assertRaises(ValueError):
                    video.build(self.media, self.root, review_at=values)
        images = [{"start": 5}]
        def fake(args):
            Path(args[-1]).write_bytes(b"image")
        with patch.object(video, "run", side_effect=fake):
            video.add_review_frames(self.media, self.root, images, [], 10, [], [7, 2, 2])
        self.assertEqual([i["start"] for i in images], [2,5,7])
        self.assertEqual(images[0]["cue"], "manual")

    def test_rationale_is_verified_independently_of_title(self):
        entry = dict(evidence_id="V001", evidence="字幕", reviewed=True,
                     support=dict(evidence_id="A001", evidence="讲解内容"))
        out, _ = bind_evidence({"ranking": [entry]}, self.manifest)
        self.assertEqual(out["ranking"][0]["support"]["timestamp"], "00:00.000")
        entry["support"]["evidence"] = "字幕"
        with self.assertRaises(ValueError):
            bind_evidence({"ranking": [entry]}, self.manifest)

    def test_near_end_cue_never_hides_closing_frame(self):
        rows = [dict(id=f"A{i}", start=t, text=f"第{i+1}名") for i, t in enumerate([1,5,11.5])]
        self.assertEqual(video.review_points(rows, 15)[-1], (14.4, "end"))

    def test_sampling_never_claims_shots(self):
        def fake(args):
            Path(args[-1]).write_bytes(b"image")
        warnings = []
        with patch.object(video, "run", fake):
            mode, shots, frames = video.timeline(self.media, self.root, 3800, warnings)
        self.assertEqual((mode,shots,len(frames)), ("sample", [], 16))
        self.assertTrue(warnings)
