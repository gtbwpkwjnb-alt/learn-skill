from __future__ import annotations

from pathlib import Path
import json
import sys
import subprocess
import tempfile
import unittest


SKILL_ROOT = Path(__file__).resolve().parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from scripts.analysis_pipeline import parse_json_payload, split_transcript, verify_analysis_payload  # noqa: E402
from scripts.assemble_md import assemble  # noqa: E402


class AnalysisPipelineTests(unittest.TestCase):
    def test_split_transcript_keeps_all_paragraphs(self):
        text = "\n\n".join(["第一段内容。" * 8, "第二段内容。" * 8, "第三段内容。" * 8])
        chunks = split_transcript(text, max_chars=50)
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunks).replace("\n", ""), text.replace("\n", ""))
        self.assertTrue(all(len(chunk) <= 50 for chunk in chunks))

    def test_parse_json_payload_accepts_fenced_json(self):
        payload = parse_json_payload("说明\n```json\n[{\"claim\": \"事实\"}]\n```", list)
        self.assertEqual(payload[0]["claim"], "事实")

    def test_verify_analysis_payload_rejects_unsupported_claims(self):
        transcript = "[00:01] Speaker 1: 真正出现在原文的证据。"
        payload = {
            "highlights": [
                {"text": "正确", "evidence": "真正出现在原文的证据"},
                {"text": "幻觉", "evidence": "原文没有这句话"},
            ],
            "glossary": [],
            "chapters": [],
            "flashcards": [],
            "deep_questions": [],
        }
        verified, report = verify_analysis_payload(payload, transcript)
        self.assertEqual([item["text"] for item in verified["highlights"]], ["正确"])
        self.assertEqual(report["rejected"]["highlights"], 1)

    def test_verify_preserves_evidenced_argument_across_long_transcript(self):
        segments = [f"第{i}段：这是用于覆盖长转录的背景信息。" for i in range(30)]
        segments[2] = "问题：旧系统响应慢。因为每次请求都重复读取全部数据，所以延迟随数据量增加。"
        segments[27] = "作者因此建议先建立索引，再只读取匹配记录。这个例子说明索引减少了无关读取；数据规模很小时收益有限。"
        transcript = "\n\n".join(segments)
        chunks = split_transcript(transcript, max_chars=100)
        self.assertGreater(len(chunks), 6)
        payload = {
            "central_thesis": {"text": "索引减少无关读取，能改善大数据量下的响应速度。", "evidence": "作者因此建议先建立索引，再只读取匹配记录。", "timestamp": "01:20"},
            "core_points": [
                {"text": "重复读取全部数据会让延迟随数据量增加。", "contribution": "cause", "evidence": "因为每次请求都重复读取全部数据，所以延迟随数据量增加。"},
                {"text": "先建立索引，再只读取匹配记录。", "contribution": "step", "evidence": "作者因此建议先建立索引，再只读取匹配记录。"},
                {"text": "先建立索引，再只读取匹配记录。", "contribution": "step", "evidence": "作者因此建议先建立索引，再只读取匹配记录。"},
            ],
            "logic_flow": [
                {"from": "索引减少无关读取", "relation": "causes", "to": "改善响应速度", "evidence": "作者因此建议先建立索引，再只读取匹配记录。"},
                {"from": "大数据量下收益更明显", "relation": "contrasts_with", "to": "小数据量下收益有限", "evidence": "数据规模很小时收益有限。"},
            ],
            "examples": [{"text": "索引减少了无关读取。", "evidence": "这个例子说明索引减少了无关读取；数据规模很小时收益有限。"}],
            "limitations": [{"text": "小数据规模下收益有限。", "evidence": "数据规模很小时收益有限。"}],
        }
        verified, report = verify_analysis_payload(payload, transcript)
        self.assertEqual(len(verified["core_points"]), 2)
        self.assertEqual(len(verified["logic_flow"]), 2)
        self.assertEqual(report["duplicates"]["core_points"], 1)
        self.assertIsNotNone(verified["central_thesis"])

    def test_verify_rejects_unanchored_thesis_and_relation(self):
        verified, report = verify_analysis_payload({
            "central_thesis": {"text": "Unsupported", "evidence": "not in transcript"},
            "logic_flow": [{"from": "A", "relation": "causes", "to": "B", "evidence": "invented quote"}],
        }, "源文只包含这一句证据。")
        self.assertIsNone(verified["central_thesis"])
        self.assertEqual(verified["logic_flow"], [])
        self.assertEqual(report["rejected"]["central_thesis"], 1)

    def test_markdown_renderer_keeps_evidence(self):
        markdown = assemble(
            title="测试", url="https://example.com", platform="test",
            highlights=[{"time": "00:01", "text": "要点", "evidence": "原文证据"}],
            glossary=[{"term": "术语", "definition": "定义", "evidence": "原文术语"}],
            chapters=[{"time": "00:00", "title": "章节", "summary": "章节摘要", "evidence": "章节原文"}],
            flashcards=[{"q": "问题", "a": "答案", "evidence": "闪卡原文"}],
        )
        self.assertIn("> 证据：原文证据", markdown)
        self.assertIn("> 证据：章节原文", markdown)
        self.assertIn("> 证据：闪卡原文", markdown)

    def test_markdown_renderer_renders_thesis_relations_and_optional_sections(self):
        markdown = assemble(
            title="主线", url="https://example.com", platform="test",
            central_thesis={"text": "索引降低大数据量下的读取开销。", "evidence": "先建立索引。", "timestamp": "01:20"},
            core_points=[{"text": "索引减少无关读取。", "contribution": "cause", "evidence": "只读取匹配记录。"}],
            logic_flow=[{"from": "建立索引", "relation": "causes", "to": "读取更少数据", "evidence": "只读取匹配记录。"}],
            examples=[{"text": "小规模时收益有限。", "evidence": "规模小收益有限。"}],
            limitations=[{"text": "小数据集收益有限。", "evidence": "规模小收益有限。"}],
        )
        self.assertIn("## 核心论点", markdown)
        self.assertIn("## 论证脉络", markdown)
        self.assertIn("建立索引 —causes→ 读取更少数据", markdown)
        self.assertIn("> 证据：[01:20] 先建立索引。", markdown)
        self.assertNotIn("主要人物/主体与背景", markdown)

    def test_cli_assemble_keeps_legacy_and_new_summary_fields(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            out_path = Path(temp_dir) / "note.md"
            command = [
                sys.executable, str(SKILL_ROOT / "scripts" / "assemble_md.py"),
                "--title", "CLI测试", "--url", "https://example.com", "--platform", "test",
                "--summary", "旧入口摘要仍保留。",
                "--highlights", json.dumps([{"time": "00:02", "text": "旧字段亮点", "evidence": "亮点证据"}], ensure_ascii=False),
                "--central-thesis", json.dumps({"text": "中心论点", "evidence": "论点证据"}, ensure_ascii=False),
                "--core-points", json.dumps([{"text": "核心要点", "evidence": "要点证据"}], ensure_ascii=False),
                "--transcript", "论点证据。要点证据。亮点证据。",
                "--out", str(out_path),
            ]
            result = subprocess.run(command, capture_output=True, text=True, check=True)
            markdown = out_path.read_text(encoding="utf-8")
        self.assertIn(str(out_path), result.stdout)
        self.assertNotIn("旧入口摘要仍保留。", markdown)
        self.assertIn("旧字段亮点", markdown)
        self.assertIn("中心论点", markdown)
        self.assertIn("核心要点", markdown)

    def test_legacy_summary_renders_without_structured_thesis(self):
        markdown = assemble(
            title="兼容", url="https://example.com", platform="test",
            summary="旧调用方的摘要。",
        )
        self.assertIn("旧调用方的摘要。", markdown)

    def test_legacy_summary_renders_when_thesis_text_is_empty(self):
        markdown = assemble(
            title="兼容空论点", url="https://example.com", platform="test",
            summary="旧摘要仍可见。",
            central_thesis={"text": "  ", "evidence": "引用"},
        )
        self.assertIn("旧摘要仍可见。", markdown)
        self.assertNotIn("## 核心论点", markdown)

    def test_cli_filters_unmatched_evidence_before_rendering(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            out_path = Path(temp_dir) / "filtered.md"
            command = [
                sys.executable, str(SKILL_ROOT / "scripts" / "assemble_md.py"),
                "--title", "过滤测试", "--url", "https://example.com", "--platform", "test",
                "--central-thesis", json.dumps({"text": "保留", "evidence": "原文证据"}, ensure_ascii=False),
                "--core-points", json.dumps([{"text": "丢弃", "evidence": "不存在的引文"}], ensure_ascii=False),
                "--transcript", "这里有原文证据。",
                "--out", str(out_path),
            ]
            result = subprocess.run(command, capture_output=True, text=True, check=True)
            markdown = out_path.read_text(encoding="utf-8")
        self.assertIn("保留", markdown)
        self.assertNotIn("丢弃", markdown)
        self.assertIn("引文匹配", result.stderr)

    def test_markdown_renderer_omits_full_transcript_by_default(self):
        markdown = assemble(
            title="测试", url="https://example.com", platform="test",
            transcript="这段全文只用于内部分析",
        )
        self.assertNotIn("Transcript / 内容转录", markdown)
        self.assertNotIn("这段全文只用于内部分析", markdown)

    def test_markdown_renderer_can_include_transcript_explicitly(self):
        markdown = assemble(
            title="测试", url="https://example.com", platform="test",
            transcript="调试转录", include_transcript=True,
        )
        self.assertIn("Transcript / 内容转录", markdown)
        self.assertIn("调试转录", markdown)


if __name__ == "__main__":
    unittest.main()
