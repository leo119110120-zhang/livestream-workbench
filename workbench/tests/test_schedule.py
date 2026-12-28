import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from workbench.fields import CHINA, Stop
from workbench.schedule import Schedule, ScheduleChanged
from workbench.tests.test_register import fixture


ROWS = [
    {"id": "rec1", "date": "2015-12-11", "host": "主播甲", "start": "2015-12-11 09:00:00",
     "end": "2015-12-11 10:00:00", "seconds": 3600, "reason": ""},
    {"id": "rec2", "date": "2015-12-11", "host": "主播甲", "start": "2015-12-11 11:00:00",
     "end": "2015-12-11 12:00:01", "seconds": 3601, "reason": ""},
    {"id": "rec3", "date": "2015-12-11", "host": "主播甲", "start": "2015-12-11 13:00:00",
     "end": "2015-12-11 15:00:00", "seconds": 7200, "reason": "【不计工时】"},
]
SHIFT = {"date": "2015-12-13", "host": "主播甲", "start": "09:00", "end": "13:00", "note": "上午"}


class TestSchedule(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.register = fixture(self.root / "runtime")
        self.schedule = Schedule(self.register, self.root / "output")
        self.clock = patch("workbench.schedule.now", return_value=datetime(2015, 12, 12, 16, tzinfo=CHINA))
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def save(self, state, shifts=None):
        return self.schedule.save({"month": state["month"], "revision": state["revision"],
                                   "targets": {"主播甲": 10, "主播乙": 0, "主播丙": None, "主播丁": None},
                                   "shifts": [SHIFT] if shifts is None else shifts})

    def test_refresh_keeps_plan_and_uses_actuals_to_recalculate_both_gaps(self):
        month = self.schedule.open({})
        self.assertFalse(month["exists"])
        self.assertIsNone(month["summary"][0]["actual_seconds"])
        saved = self.save(month, [SHIFT, dict(SHIFT, date="2015-12-11"), dict(SHIFT, host="主播乙")])
        self.assertIsNone(saved["summary"][0]["remaining_seconds"])
        self.assertEqual(saved["summary"][0]["planned_seconds"], 14400)
        with patch("workbench.schedule.read_actuals", return_value=ROWS) as read:
            refreshed = self.schedule.refresh(saved)
        read.assert_called_once()
        self.assertEqual(refreshed["actual_count"], 2)
        self.assertEqual(refreshed["daily"][10]["actual"]["主播甲"], 7201)
        self.assertEqual(refreshed["shifts"], saved["shifts"])
        self.assertEqual(refreshed["targets"], saved["targets"])
        self.assertEqual(refreshed["summary"][0]["remaining_seconds"], 28799)
        self.assertEqual(refreshed["summary"][0]["unplanned_seconds"], 14399)
        self.assertEqual(refreshed["summary"][1]["remaining_seconds"], 0)
        self.assertIsNone(refreshed["summary"][2]["remaining_seconds"])
        self.assertFalse(self.register.api.attempts)
        self.assertEqual(self.schedule.open({})["summary"], refreshed["summary"])
        january = self.schedule.open({"month": "2016-01"})
        self.assertFalse(january["exists"])
        self.assertTrue(all(v is None for v in january["targets"].values()))
        self.assertEqual(january["shifts"], [])

    def test_failed_refresh_and_stale_edit_leave_workbook_unchanged(self):
        initial = self.schedule.open({})
        saved = self.save(initial)
        workbook = Path(saved["path"])
        before = workbook.read_bytes()
        with patch("workbench.schedule.read_actuals", side_effect=Stop("飞书读失败")):
            with self.assertRaisesRegex(Stop, "飞书读失败"):
                self.schedule.refresh(saved)
        with self.assertRaisesRegex(Stop, "重新读取"):
            self.save(initial)
        self.assertEqual(workbook.read_bytes(), before)

    def test_rejects_overlapping_anchor_shifts_and_outside_month(self):
        initial = self.schedule.open({})
        with self.assertRaisesRegex(Stop, "重叠"):
            self.save(initial, [SHIFT, dict(SHIFT, start="12:00", end="14:00")])
        with self.assertRaisesRegex(Stop, "所选月份"):
            self.save(initial, [dict(SHIFT, date="2016-01-13")])
        self.assertFalse(self.schedule.open({})["exists"])

    def test_short_command_uses_selected_day_and_keeps_conflict_check_and_undo(self):
        original = self.schedule.open({})
        request = {"month": original["month"], "revision": original["revision"],
                   "selection": "2015-12-13", "message": "主播甲上午9-13"}
        with patch("workbench.schedule.now", return_value=datetime(2015, 12, 13, 16, tzinfo=CHINA)), patch(
            "workbench.schedule_agent.interpret_schedule", return_value={
                "kind": "clarify", "message": "要排在哪一天？", "changes": [],
            },
        ) as interpret:
            result = self.schedule.chat(request)
            self.assertEqual(result["kind"], "updated")
            self.assertEqual(result["changed_dates"], ["2015-12-13"])
            self.assertEqual(self.schedule.open({})["shifts"], [
                dict(SHIFT, start="09:00:00", end="13:00:00", note=""),
            ])
            duplicate = self.schedule.chat({**request, "revision": result["view"]["revision"]})
            self.assertEqual(duplicate["kind"], "clarify")
            self.assertIn("重叠", duplicate["message"])
        interpret.assert_not_called()
        restored = self.schedule.undo({"month": original["month"], "revision": result["view"]["revision"],
                                       "undo_token": result["undo_token"]})
        self.assertEqual(restored["view"]["shifts"], [])

    def test_chat_move_is_saved_and_undo_keeps_other_edits(self):
        previous = self.save(self.schedule.open({}))

        def interpret(context, message, history):
            self.assertEqual(context["selected_date"], "2015-12-13")
            self.assertEqual(message, "把主播甲挪到14日上午，时间不变。")
            self.assertNotIn("note", context["shifts"][0])
            self.assertEqual(history, [{"role": "user", "text": "请核对主播甲的班次"}])
            return {"kind": "edit", "message": "", "changes": [{
                "id": context["shifts"][0]["id"],
                "shift": {"date": "2015-12-14", "host": "主播甲", "start": "09:00", "end": "13:00", "note": None},
            }]}

        with patch("workbench.schedule_agent.interpret_schedule", side_effect=interpret):
            changed = self.schedule.chat({"month": previous["month"], "revision": previous["revision"],
                                          "selection": "2015-12-13", "message": "把主播甲挪到14日上午，时间不变。",
                                          "history": [{"role": "user", "text": "请核对主播甲的班次"},
                                                      {"role": "assistant", "text": "排班备注无需客户姓名。"}]})
        self.assertEqual(changed["kind"], "updated")
        self.assertEqual(changed["changed_dates"], ["2015-12-13", "2015-12-14"])
        self.assertEqual(changed["view"]["shifts"][0]["note"], SHIFT["note"])
        self.assertEqual(self.schedule.open({})["shifts"], changed["view"]["shifts"])
        extra = dict(SHIFT, date="2015-12-16", host="主播乙")
        saved = self.save(changed["view"], [*changed["view"]["shifts"], extra])
        undo = self.schedule.undo({"month": saved["month"], "revision": saved["revision"],
                                   "undo_token": changed["undo_token"]})
        self.assertEqual(undo["kind"], "updated")
        self.assertEqual([s["date"] for s in undo["view"]["shifts"]], ["2015-12-13", "2015-12-16"])
        self.assertEqual(undo["view"]["targets"], previous["targets"])
        with self.assertRaisesRegex(Stop, "撤销"):
            self.schedule.undo({"month": saved["month"], "revision": undo["view"]["revision"],
                                "undo_token": changed["undo_token"]})

    def test_calendar_delete_updates_only_selected_shift_and_can_be_undone(self):
        afternoon = dict(SHIFT, host="主播乙", start="14:00", end="18:00", note="下午")
        saved = self.save(self.schedule.open({}), [SHIFT, afternoon])
        with patch("workbench.schedule.read_actuals", return_value=ROWS):
            original = self.schedule.refresh(saved)
        morning, other_shift = original["shifts"]
        request = {"month": original["month"], "revision": original["revision"],
                   "shift": {key: morning[key] for key in ("date", "host", "start", "end")}}
        with patch.object(self.register.assistant, "interpret_schedule",
                          side_effect=AssertionError("calendar deletion should not call the assistant")):
            deleted = self.schedule.delete(request)
        self.assertEqual(deleted["kind"], "updated")
        self.assertEqual(deleted["changed_dates"], ["2015-12-13"])
        self.assertEqual(deleted["view"]["shifts"], [other_shift])
        self.assertEqual(deleted["view"]["summary"][0]["planned_seconds"], 0)
        self.assertEqual(deleted["view"]["daily"], original["daily"])
        self.assertEqual(deleted["view"]["targets"], original["targets"])
        self.assertEqual(self.schedule.open({})["shifts"], [other_shift])
        with self.assertRaises(ScheduleChanged):
            self.schedule.delete(request)
        restored = self.schedule.undo({"month": original["month"], "revision": deleted["view"]["revision"],
                                       "undo_token": deleted["undo_token"]})
        self.assertEqual(restored["view"]["shifts"], original["shifts"])
        self.assertEqual(self.schedule.open({})["shifts"], original["shifts"])

    def test_calendar_delete_rejects_a_nonmatching_shift_in_the_current_revision(self):
        original = self.save(self.schedule.open({}))
        request = {"month": original["month"], "revision": original["revision"],
                   "shift": dict(SHIFT, end="12:00")}
        with self.assertRaisesRegex(Stop, "找不到"):
            self.schedule.delete(request)
        self.assertEqual(self.schedule.open({})["revision"], original["revision"])

    def test_agent_conflict_or_clarification_leaves_original_workbook(self):
        original = self.save(self.schedule.open({}))
        request = {"month": original["month"], "revision": original["revision"], "message": "再排主播甲上午"}
        with patch("workbench.schedule_agent.interpret_schedule", return_value={
            "kind": "clarify", "message": "要排在哪一天？", "changes": [],
        }):
            self.assertEqual(self.schedule.chat(request)["message"], "要排在哪一天？")
        with patch("workbench.schedule_agent.interpret_schedule", return_value={
            "kind": "edit", "message": "", "changes": [{"id": None, "shift": dict(SHIFT, start="10:00")}],
        }):
            result = self.schedule.chat(request)
        self.assertEqual(result["kind"], "clarify")
        self.assertIn("重叠", result["message"])
        self.assertEqual(self.schedule.open({})["revision"], original["revision"])

    def test_agent_cannot_overwrite_a_workbook_changed_during_interpretation(self):
        original = self.save(self.schedule.open({}))

        def interpret(context, message, history):
            self.save(original, [dict(SHIFT, host="主播乙")])
            return {"kind": "edit", "message": "", "changes": [{"id": context["shifts"][0]["id"], "shift": None}]}

        with patch("workbench.schedule_agent.interpret_schedule", side_effect=interpret):
            with self.assertRaisesRegex(Stop, "重新读取"):
                self.schedule.chat({"month": original["month"], "revision": original["revision"], "message": "取消主播甲上午班"})
        self.assertEqual(self.schedule.open({})["shifts"][0]["host"], "主播乙")

    def test_intervening_removal_invalidates_earlier_undo_if_same_shift_is_recreated(self):
        original = self.save(self.schedule.open({}), [])
        with patch("workbench.schedule_agent.interpret_schedule", return_value={
            "kind": "edit", "message": "", "changes": [{"id": None, "shift": SHIFT}],
        }):
            added = self.schedule.chat({"month": original["month"], "revision": original["revision"],
                                        "message": "13日上午给主播甲加一场"})
        removed = self.save(added["view"], [])
        recreated = self.save(removed)
        with self.assertRaisesRegex(Stop, "无法撤销"):
            self.schedule.undo({"month": recreated["month"], "revision": recreated["revision"],
                                "undo_token": added["undo_token"]})
        self.assertEqual(self.schedule.open({})["shifts"], recreated["shifts"])
