import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from workbench.assistant_provider import CodexAssistantProvider
from workbench.fields import Stop


BRIEF = {
    "date": "2015-12-13",
    "host": "测试主播",
    "source_type": "transcript",
    "text": "[00:00:05] 欢迎大家进直播间。",
    "comparison": "",
}
SESSION = {
    "platform": "视频号", "account": "测试账号", "start": "09:00:00",
    "duration": "00:30:00", "metrics": {"场观": 100, "毛线索": 0, "净增关注": -2},
}
RESULT = {"summary": "复核了欢迎话术。", "findings": [], "next_steps": []}


class TestReviewAgent(unittest.TestCase):
    def run_fixture(self, brief, *, screenshot=None, returncode=0):
        request = {}

        def fake_codex(args, *, cwd, input, **kwargs):
            request.update(args=args, cwd=cwd, payload=json.loads(input), images=list(cwd.glob("*.png")))
            if "-i" in args:
                path = Path(args[args.index("-i") + 1])
                request.update(image_path=path, image=path.read_bytes())
            if not returncode:
                path = Path(args[args.index("--output-last-message") + 1])
                path.write_text(json.dumps(RESULT), encoding="utf-8")
            return subprocess.CompletedProcess(args, returncode, stderr=b"")

        provider = CodexAssistantProvider()
        with patch("workbench.recognition.codex_command", return_value=["fixture-cli"]), \
             patch("workbench.review_agent.codex_command", return_value=["fixture-cli"]), \
             patch("workbench.review_agent.subprocess.run", side_effect=fake_codex):
            if screenshot is None:
                result = provider.generate_review(brief)
                self.assertEqual(result, RESULT)
            else:
                self.assertTrue(provider.available("review_image"))
                if returncode:
                    with self.assertRaisesRegex(Stop, "暂时无法生成复盘"):
                        provider.generate_review_with_screenshot(brief, screenshot)
                else:
                    result = provider.generate_review_with_screenshot(brief, screenshot)
                    self.assertEqual(result, RESULT)
        return request

    def test_linked_screenshot_is_passed_to_codex_inside_its_temporary_directory(self):
        png = io.BytesIO()
        Image.new("RGB", (2, 2), "white").save(png, format="PNG")
        brief = {
            **BRIEF,
            "session": {**SESSION, "note": "private note", "metrics": {**SESSION["metrics"], "其他": 123}},
            "local_file": "private-location",
        }

        request = self.run_fixture(brief, screenshot=png.getvalue())

        self.assertEqual(request["payload"], {**BRIEF, "session": SESSION})
        self.assertEqual(request["image"], png.getvalue())
        self.assertEqual(request["images"], [request["image_path"]])
        self.assertEqual(request["image_path"].parent, request["cwd"])
        self.assertFalse(request["cwd"].exists())
        args = request["args"]
        disabled = {args[i + 1] for i, arg in enumerate(args) if arg == "--disable"}
        self.assertTrue({"shell_tool", "unified_exec", "view_image", "browser_use", "computer_use"} <= disabled)
        self.assertIn('web_search="disabled"', args)
        self.assertIn("mcp_servers={}", args)

    def test_linked_text_review_passes_confirmed_data_without_an_image_argument(self):
        request = self.run_fixture({**BRIEF, "session": SESSION})

        self.assertEqual(request["payload"], {**BRIEF, "session": SESSION})
        self.assertNotIn("-i", request["args"])
        self.assertEqual(request["images"], [])

    def test_legacy_text_review_passes_only_the_original_fields(self):
        request = self.run_fixture(BRIEF)

        self.assertEqual(request["payload"], BRIEF)
        self.assertNotIn("-i", request["args"])

    def test_failed_image_review_cleans_the_image_from_disk(self):
        png = io.BytesIO()
        Image.new("RGB", (2, 2), "white").save(png, format="PNG")
        request = self.run_fixture({**BRIEF, "session": SESSION}, screenshot=png.getvalue(), returncode=1)

        self.assertTrue(request["images"])
        self.assertFalse(request["image_path"].exists())

    def test_knowledge_batch_attaches_every_image_once_in_argument_order(self):
        images = (b"first clean fixture", b"second clean fixture", b"third clean fixture")
        seen = []

        def fake_codex(args, *, cwd, input, **kwargs):
            files = [Path(args[i + 1]) for i, flag in enumerate(args) if flag == "-i"]
            self.assertEqual([path.parent for path in files], [cwd] * 3)
            seen.extend(files)
            self.assertEqual([path.read_bytes() for path in files], list(images))
            self.assertEqual(json.loads(input), {"notice": "两处公告的价格不同"})
            prompt = next(arg for arg in args if arg.startswith("developer_instructions="))
            self.assertIn("按顺序", prompt)
            self.assertIn("冲突", prompt)
            self.assertIn("留空", prompt)
            output = Path(args[args.index("--output-last-message") + 1])
            output.write_text(json.dumps({"warnings": ["第一张和第二张的报价不一致"]}), encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, stderr=b"")

        provider = CodexAssistantProvider()
        with patch("workbench.recognition.codex_command", return_value=["fixture-cli"]), \
             patch("workbench.review_agent.codex_command", return_value=["fixture-cli"]), \
             patch("workbench.review_agent.subprocess.run", side_effect=fake_codex) as run:
            self.assertTrue(provider.available("knowledge_images"))
            result = provider.suggest_knowledge_with_images({"notice": "两处公告的价格不同"}, images)
        self.assertEqual(result["warnings"], ["第一张和第二张的报价不一致"])
        self.assertEqual(run.call_count, 1)
        self.assertEqual(len(seen), 3)
        self.assertTrue(all(not path.exists() for path in seen))
