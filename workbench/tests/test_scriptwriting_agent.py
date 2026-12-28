import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.fields import Stop
from workbench.scriptwriting_agent import generate_script


TEST_MARKER = "test-only-marker"


BRIEF = {"format": "opening", "duration": 30, "brief": "欢迎刚进直播间的观众。"}
RESULT = {"title": "示例开场", "text": "欢迎大家来到直播间。"}


class TestScriptwritingAgent(unittest.TestCase):
    def test_sends_only_the_brief_and_uses_an_isolated_cli_session(self):
        workdirs = []

        def run(args, **options):
            self.assertEqual(json.loads(options["input"]), BRIEF)
            self.assertNotIn("FEISHU_APP_SECRET", options["env"])
            self.assertNotIn(TEST_MARKER, " ".join(args))
            self.assertIn("--ephemeral", args)
            self.assertIn("--ignore-user-config", args)
            self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
            disabled = {args[index + 1] for index, arg in enumerate(args) if arg == "--disable"}
            self.assertTrue({"shell_tool", "unified_exec", "apps", "plugins"} <= disabled)
            workdir = options["cwd"]
            self.assertNotEqual(workdir, Path.cwd())
            self.assertEqual(list(workdir.iterdir()), [workdir / "schema.json"])
            schema = json.loads((workdir / "schema.json").read_text(encoding="utf-8"))
            self.assertEqual(set(schema["required"]), {"title", "text"})
            self.assertFalse(schema["additionalProperties"])
            workdirs.append(workdir)
            output = Path(args[args.index("--output-last-message") + 1])
            output.write_text(json.dumps(RESULT, ensure_ascii=False), encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, stderr=b"")

        brief = dict(BRIEF, credential=TEST_MARKER, feishu=TEST_MARKER)
        with patch("workbench.scriptwriting_agent.codex_command", return_value=["fake-codex"]), \
             patch("workbench.scriptwriting_agent.subprocess.run", side_effect=run), \
             patch.dict("os.environ", {"FEISHU_APP_SECRET": TEST_MARKER}):
            self.assertEqual(generate_script(brief), RESULT)
        self.assertTrue(workdirs)
        self.assertFalse(workdirs[0].exists())

    def test_rejects_unusable_model_output(self):
        for raw in (b"not JSON", b'{"title":"x","title":"y","text":"z"}',
                    b'{"title":"x","text":"z","other":"s"}', b'{"title":"x","text":" "}',
                    b'x' * 100_000):
            def run(args, **options):
                (options["cwd"] / "result.json").write_bytes(raw)
                return subprocess.CompletedProcess(args, 0, stderr=b"")

            with self.subTest(raw=raw[:80]), \
                 patch("workbench.scriptwriting_agent.codex_command", return_value=["fake-codex"]), \
                 patch("workbench.scriptwriting_agent.subprocess.run", side_effect=run), \
                 self.assertRaisesRegex(Stop, "话术"):
                generate_script(BRIEF)

    def test_reports_a_missing_cli_and_timeout(self):
        with patch("workbench.scriptwriting_agent.codex_command", return_value=[]), self.assertRaisesRegex(Stop, "智能助手不可用"):
            generate_script(BRIEF)
        with patch("workbench.scriptwriting_agent.codex_command", return_value=["fake-codex"]), \
             patch("workbench.scriptwriting_agent.subprocess.run", side_effect=subprocess.TimeoutExpired("codex", 90)), \
             self.assertRaisesRegex(Stop, "超时"):
            generate_script(BRIEF)

    def test_cli_failure_does_not_expose_raw_diagnostics(self):
        for stderr, message in ((b"401 " + TEST_MARKER.encode(), "登录"),
                                (b"429 " + TEST_MARKER.encode(), "额度"),
                                (b"unexpected " + TEST_MARKER.encode(), "话术")):
            with self.subTest(stderr=stderr), \
                 patch("workbench.scriptwriting_agent.codex_command", return_value=["fake-codex"]), \
                 patch("workbench.scriptwriting_agent.subprocess.run", return_value=subprocess.CompletedProcess(
                     ["fake-codex"], 1, stderr=stderr)), \
                 self.assertRaisesRegex(Stop, message) as error:
                generate_script(BRIEF)
            self.assertNotIn(TEST_MARKER, str(error.exception))
