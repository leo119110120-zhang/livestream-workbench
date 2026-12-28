import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.fields import Stop
from workbench.schedule_agent import interpret_schedule


TEST_MARKER = "test-only-marker"


SHIFT = {"date": "2015-12-13", "host": "主播甲", "start": "09:00:00", "end": "13:00:00", "note": ""}
CONTEXT = {
    "month": "2015-12", "today": "2015-12-12", "now": "2015-12-12T16:00:00+08:00",
    "selected_date": "2015-12-15", "hosts": ["主播甲", "主播乙"],
    "shifts": [dict(SHIFT, id="shift-a")],
    "summary": [{"host": "主播甲", "unplanned_seconds": 3600}],
}


class TestScheduleAgent(unittest.TestCase):
    def respond(self, result, *, context=CONTEXT, message="明天安排主播甲下午班", history=()):
        def run(args, **options):
            prompt = options["input"].decode("utf-8")
            self.assertIn(message, prompt)
            self.assertNotIn(TEST_MARKER, prompt)
            self.assertNotIn("FEISHU_APP_SECRET", options["env"])
            self.assertIn("--ephemeral", args)
            self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
            self.assertIn("--ignore-user-config", args)
            self.assertTrue(options["cwd"].is_absolute())
            self.assertNotEqual(options["cwd"], Path.cwd())
            if history:
                self.assertIn(history[-1]["content"], prompt)
            output = Path(args[args.index("--output-last-message") + 1])
            output.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            return subprocess.CompletedProcess(args, 0)

        with patch("workbench.schedule_agent.codex_command", return_value=["fake-codex"]), \
             patch("workbench.schedule_agent.subprocess.run", side_effect=run), \
             patch.dict("os.environ", {"FEISHU_APP_SECRET": TEST_MARKER}):
            return interpret_schedule(context, message, list(history))

    def test_returns_valid_edit_without_sending_unrelated_fields(self):
        edit = {"id": None, "shift": dict(SHIFT, start="14:00", end="18:00", note=None)}
        result = {"kind": "edit", "message": "安排主播甲下午班。", "changes": [edit]}
        context = dict(CONTEXT, path=TEST_MARKER, credential=TEST_MARKER)
        context["summary"] = [dict(CONTEXT["summary"][0], internal=TEST_MARKER)]
        context["shifts"] = [dict(CONTEXT["shifts"][0], note=TEST_MARKER, source=TEST_MARKER)]
        history = [{"role": "assistant", "content": "请问排上午还是下午？"}]
        actual = self.respond(result, context=context, history=history)
        self.assertEqual(actual["kind"], "edit")
        self.assertEqual(actual["changes"], [dict(edit, shift=dict(SHIFT, start="14:00:00", end="18:00:00", note=None))])

    def test_preserves_clarification_without_changes(self):
        result = {"kind": "clarify", "message": "请问要排哪位主播？", "changes": []}
        self.assertEqual(self.respond(result), result)

    def test_rejects_invalid_results(self):
        for result in (
            {"kind": "edit", "message": "取消。", "changes": [{"id": "other", "shift": None}]},
            {"kind": "edit", "message": "取消。", "changes": [{"id": None, "shift": None}]},
            {"kind": "edit", "message": "取消。", "changes": [{"id": "shift-a", "shift": None}] * 2},
            {"kind": "edit", "message": "新增。", "changes": [{"id": None, "shift": dict(SHIFT, host="未知主播")}]},
            {"kind": "edit", "message": "新增。", "changes": [{"id": None, "shift": dict(SHIFT, date="2015-12-32")}]},
            {"kind": "edit", "message": "新增。", "changes": [{"id": None, "shift": dict(SHIFT, end="09:00")}]},
            {"kind": "edit", "message": "新增。", "changes": [{"id": None, "shift": dict(SHIFT, note="=1+1")}]},
            {"kind": "edit", "message": "新增。", "changes": []},
            {"kind": "info", "message": "排班情况。", "changes": [{"id": "shift-a", "shift": None}]},
        ):
            with self.subTest(result=result), self.assertRaises(Stop):
                self.respond(result)

    def test_asks_a_question_when_proposed_edit_overlaps_existing_shift(self):
        edit = {"id": None, "shift": dict(SHIFT, start="12:00", end="14:00")}
        result = self.respond({"kind": "edit", "message": "新增。", "changes": [edit]})
        self.assertEqual(result["kind"], "clarify")
        self.assertIn("重叠", result["message"])
        self.assertEqual(result["changes"], [])

    def test_checks_overlaps_after_all_edits_take_effect(self):
        changes = [{"id": "shift-a", "shift": dict(SHIFT, start="12:00:00", end="14:00:00", note=None)}]
        result = {"kind": "edit", "message": "调到中午十二点。", "changes": changes}
        self.assertEqual(self.respond(result), result)

    def test_asks_to_switch_month_when_date_is_outside_current_month(self):
        edit = {"id": None, "shift": dict(SHIFT, date="2016-01-02")}
        result = self.respond({"kind": "edit", "message": "新增。", "changes": [edit]})
        self.assertEqual(result["kind"], "clarify")
        self.assertIn("2016-01", result["message"])
        self.assertEqual(result["changes"], [])

    def test_reports_missing_cli_and_timeouts_without_guessing_an_edit(self):
        with patch("workbench.schedule_agent.codex_command", return_value=[]), self.assertRaisesRegex(Stop, "智能助手不可用"):
            interpret_schedule(CONTEXT, "明天安排主播甲下午班", [])
        with patch("workbench.schedule_agent.codex_command", return_value=["fake-codex"]), \
             patch("workbench.schedule_agent.subprocess.run", side_effect=subprocess.TimeoutExpired("codex", 60)), \
             self.assertRaisesRegex(Stop, "超时"):
            interpret_schedule(CONTEXT, "明天安排主播甲下午班", [])
