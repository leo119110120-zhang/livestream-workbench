import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.assistant_provider import CodexAssistantProvider
from workbench.fields import Stop
from workbench.local import Store
from workbench.scriptwriting import ScriptWriting


BRIEF = {"format": "product", "duration": 60, "brief": "介绍今天的手工体验活动。"}
TITLE = "体验活动"
TEXT = "欢迎大家来到直播间。\n今天我们来做一枚书签。"


class TestScriptWriting(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.scripts = ScriptWriting(Store(self.root), assistant=CodexAssistantProvider())

    def test_generation_only_returns_an_editable_draft_and_save_reads_it_back(self):
        with patch("workbench.scriptwriting_agent.generate_script", return_value={"title": TITLE, "text": TEXT}) as generate:
            self.assertEqual(self.scripts.generate(BRIEF), {"title": TITLE, "text": TEXT})
            generate.assert_called_once_with(BRIEF)
        self.assertEqual(self.scripts.list({})["items"], [])
        edited = TEXT + "\n先选一张喜欢的卡纸。"
        saved = self.scripts.save({"title": TITLE, "text": edited})["item"]
        path = Path(saved["path"])
        self.assertEqual(path.parent, self.root / "scripts")
        self.assertEqual(path.read_text(encoding="utf-8"), f"# {TITLE}\n\n{edited}\n")
        self.assertEqual(self.scripts.open(saved)["item"]["text"], edited)
        self.assertEqual(self.scripts.list({})["items"], [saved])

    def test_saving_another_version_keeps_earlier_file(self):
        first = self.scripts.save({"title": TITLE, "text": TEXT})["item"]
        second = self.scripts.save({"title": TITLE, "text": TEXT + "\n先画一片叶子。"})["item"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.scripts.open(first)["item"]["text"], TEXT)
        with self.assertRaises(Stop):
            self.scripts.open({"id": "../config/source"})

    def test_live_copy_rules_block_conflicting_prices_and_claims(self):
        for fragment in ("总价 100 元。", "只要 ￥100。", "请拨打我的电话。", "客户姓名为示例。"):
            with self.subTest(fragment=fragment), self.assertRaises(Stop):
                self.scripts.save({"title": TITLE, "text": TEXT + "\n" + fragment})
        self.assertEqual(self.scripts.list({})["items"], [])

    def test_invalid_input_and_off_policy_ai_output_do_not_create_files(self):
        with patch("workbench.scriptwriting_agent.generate_script", return_value={"title": TITLE, "text": "总价 100 元。"}) as generate:
            for payload in ({**BRIEF, "duration": -1}, {**BRIEF, "brief": "请填写客户姓名"}):
                with self.assertRaises(Stop):
                    self.scripts.generate(payload)
            generate.assert_not_called()
            with self.assertRaises(Stop):
                self.scripts.generate(BRIEF)
        self.assertEqual(self.scripts.list({})["items"], [])
