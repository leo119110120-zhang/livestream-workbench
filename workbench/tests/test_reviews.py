import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from workbench.fields import Stop
from workbench.reviews import Reviews


class TestReviews(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.assistant = Mock()
        self.reviews = Reviews(SimpleNamespace(root=Path(temp.name)), self.assistant)
        self.input = {"date": "2015-11-22", "host": "主播甲", "source_type": "transcript",
                      "text": "示例活动总价 100 元。", "privacy_checked": True}
        self.assistant.generate_review.return_value = {
            "summary": "材料中出现了报价。",
            "findings": [
                {"kind": "price", "quote": "示例活动总价 100 元。", "observation": "与现行报价不一致。",
                 "suggestion": "先核对本期活动价格。"},
                {"kind": "rule", "quote": "原稿从未出现的句子", "observation": "虚构发现。", "suggestion": "不要保存。"},
            ],
            "next_steps": ["下次开播前核对贴片和报价。"],
        }

    def test_generate_only_keeps_grounded_evidence_and_preserves_history(self):
        card = self.reviews.generate(self.input)["card"]
        self.assertIn("100 元", card["markdown"])
        self.assertIn("先核对本期活动价格", card["markdown"])
        self.assertNotIn("虚构发现", card["markdown"])
        self.assertEqual(self.reviews.for_day(self.input["date"]), [])
        first = self.reviews.save(card)["item"]
        edited = {**card, "markdown": card["markdown"] + "\n\n下一场先核对价目。"}
        second = self.reviews.save(edited)["item"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.reviews.open({"id": first["id"]})["card"], card)
        self.assertEqual(self.reviews.open({"id": second["id"]})["card"], edited)
        self.assertEqual(len(self.reviews.for_day(self.input["date"])), 2)

    def test_needs_material_and_privacy_confirmation_before_calling_model(self):
        for change in ({"text": ""}, {"text": "手机号码：示例"}, {"privacy_checked": False},
                       {"comparison": "客户姓名：样例。"}, {"host": "../主播甲"}):
            with self.subTest(change=change), self.assertRaises(Stop):
                self.reviews.generate({**self.input, **change})
        self.assistant.generate_review.assert_not_called()
        with self.assertRaises(Stop):
            self.reviews.open({"id": "../config/feishu.dpapi"})

    def test_preserves_exact_feishu_actual_link_without_local_receipt(self):
        target = {"actual_key": "a" * 64, "actual_start": "11:00:00"}
        card = self.reviews.generate({**self.input, **target})["card"]
        self.assertEqual(card["actual_key"], target["actual_key"])
        self.assertIn("11:00:00", card["markdown"])
        saved = self.reviews.save(card)["item"]
        self.assertEqual(self.reviews.open({"id": saved["id"]})["card"], card)
        with self.assertRaises(Stop):
            self.reviews.generate({**self.input, "actual_key": "../anything"})

    def test_repeated_passage_requires_matching_comparison(self):
        quote = "大家下午好，今天要带大家学习如何制作一枚有趣的纸质书签。"
        self.assistant.generate_review.return_value = {
            "summary": "复核了提供的片段。", "next_steps": [],
            "findings": [{"kind": "overlap", "quote": quote, "observation": "照搬已证实", "suggestion": "调整顺序。"}],
        }
        without = self.reviews.generate({**self.input, "text": quote})["card"]["markdown"]
        with_reference = self.reviews.generate({**self.input, "text": quote, "comparison": quote})["card"]["markdown"]
        self.assertNotIn(quote, without)
        self.assertIn(quote, with_reference)
        self.assertNotIn("照搬已证实", with_reference)
