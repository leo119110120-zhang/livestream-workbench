import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from workbench.fields import CHINA
from workbench.reconciliation import reconcile_days
from workbench.reviews import Reviews
from workbench.schedule import Schedule, ScheduleChanged
from workbench.tests.test_register import ROW, fixture, image
from workbench.today import Today


DAY = "2015-12-13"
SHIFT = {"date": DAY, "host": "主播甲", "start": "09:00:00", "end": "12:00:00"}
AFTERNOON = dict(SHIFT, start="13:00:00", end="16:00:00")
ACTUAL = {
    "id": "rec1", "date": DAY, "host": "主播甲", "start": DAY + " 09:05:00", "end": DAY + " 10:00:00",
    "seconds": 3010, "reason": "", "platform": "视频号", "session": "a" * 64,
}


def at(hour, minute=0):
    return datetime(2015, 12, 13, hour, minute, tzinfo=CHINA)


class TestReconciliation(unittest.TestCase):
    def test_multiple_actuals_in_one_shift_keep_recorded_seconds_and_link_receipt(self):
        second = dict(ACTUAL, id="rec2", start=DAY + " 10:05:00", end=DAY + " 11:30:00",
                      seconds=5020, session="b" * 64)
        receipt = {"id": "local-receipt", "ref": "rec1", "date": DAY, "host": "主播甲",
                   "start": "09:05", "platform": "视频号", "session": "a" * 64}
        days = reconcile_days([SHIFT], [ACTUAL, second], at(16), at(17), receipts=[receipt])
        shift, = days[DAY]["shifts"]
        self.assertEqual(shift["state"], "matched")
        self.assertEqual((shift["planned_seconds"], shift["actual_seconds"], shift["credited_seconds"]),
                         (10800, 8030, 8030))
        self.assertEqual([row["receipt_id"] for row in shift["actuals"]], ["local-receipt", ""])
        self.assertEqual(days[DAY]["extras"], [])

    def test_cross_shift_record_requires_choice_and_is_only_counted_once(self):
        actual = dict(ACTUAL, start=DAY + " 11:00:00", end=DAY + " 14:00:00", seconds=10500)
        initial = reconcile_days([SHIFT, AFTERNOON], [actual], at(17), at(17))[DAY]
        record, = initial["extras"]
        self.assertEqual(record["match"], "ambiguous")
        self.assertEqual(record["credited_seconds"], 10500)
        self.assertEqual([shift["state"] for shift in initial["shifts"]], ["needs_check", "needs_check"])
        choice = initial["shifts"][1]["key"]
        fixed = reconcile_days([SHIFT, AFTERNOON], [actual], at(17), at(17),
                               choices={record["key"]: choice})[DAY]
        self.assertEqual(fixed["extras"], [])
        self.assertEqual([shift["credited_seconds"] for shift in fixed["shifts"]], [None, 10500])
        self.assertEqual(fixed["shifts"][1]["actuals"][0]["choice"], choice)

    def test_stale_snapshot_and_running_shift_do_not_look_like_missing_records(self):
        pending = reconcile_days([SHIFT, AFTERNOON], [], at(11), at(14))[DAY]
        self.assertEqual([row["state"] for row in pending["shifts"]], ["refresh_needed", "in_progress"])
        fresh = reconcile_days([SHIFT, AFTERNOON], [], at(12), at(12))[DAY]
        self.assertEqual([row["state"] for row in fresh["shifts"]], ["pending_actual", "upcoming"])
        self.assertIsNone(fresh["shifts"][0]["credited_seconds"])

    def test_extra_and_excluded_records_preserve_distinct_hours(self):
        extra = dict(ACTUAL, start=DAY + " 08:00:00", end=DAY + " 09:00:00")
        excluded = dict(ACTUAL, id="rec2", reason="测试场次，不计工时")
        records = reconcile_days([SHIFT], [extra, excluded], at(17), at(17))[DAY]["extras"]
        self.assertEqual([(row["match"], row["credited_seconds"]) for row in records],
                         [("outside_time", 3010), ("excluded", 0)])
        self.assertTrue(records[0]["candidates"])
        self.assertFalse(records[1]["candidates"])


class TestReconciliationFlow(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.register = fixture(temporary.name)
        self.schedule = Schedule(self.register)
        self.reviews = Reviews(self.register.store, self.register.assistant)
        self.today = Today(self.register, self.schedule, self.reviews)
        for module in ("schedule", "today", "register", "fields"):
            clock = patch(f"workbench.{module}.now", return_value=at(17))
            clock.start()
            self.addCleanup(clock.stop)
        original = self.schedule.open({"month": "2015-12"})
        saved = self.schedule.save({**original, "shifts": [SHIFT, AFTERNOON]})
        self.workbook = Path(saved["path"])

    def test_today_refresh_and_manual_assignment_share_snapshot_without_rewriting_workbook(self):
        before = self.workbook.read_bytes()
        actual = dict(ACTUAL, start=DAY + " 11:00:00", end=DAY + " 14:00:00", seconds=10500)
        with patch("workbench.schedule.read_actuals", return_value=[actual]):
            work = self.today.refresh({})
        self.assertEqual(work["source"]["state"], "live")
        self.assertEqual(work["totals"]["seconds"], 10500)
        extra, = work["tasks"]["extras"]
        self.assertEqual(extra["match"], "ambiguous")
        view = self.schedule.open({"month": "2015-12"})
        shifts = view["reconciliation"][DAY]["shifts"]
        request = {**{key: view[key] for key in ("month", "revision", "refreshed_at")},
                   "actual_key": extra["key"], "choice": shifts[1]["key"]}
        with self.assertRaises(ScheduleChanged):
            self.schedule.reconcile({**request, "refreshed_at": ""})
        self.schedule.reconcile(request)
        updated = self.today.open()
        self.assertEqual(updated["tasks"]["extras"], [])
        self.assertEqual(updated["tasks"]["shifts"][1]["credited_seconds"], 10500)
        self.assertEqual(updated["totals"]["seconds"], 10500)
        self.assertEqual(self.workbook.read_bytes(), before)
        self.assertEqual(self.register.api.attempts, 0)

    def test_readback_receipt_appears_immediately_and_is_not_duplicated_after_refresh(self):
        self.register.reader = lambda *_: ({**ROW, "date": DAY, "start": "09:05", "duration": "00:42:00"}, [])
        first = self.register.scan(image())["draft"]
        saved = self.register.save({**first, "check": True})
        done = self.register.confirm({**saved["draft"], "ticket": saved["ticket"], "confirmed": True})
        before = self.today.open()
        shift = before["tasks"]["shifts"][0]
        pending, = shift["actuals"]
        self.assertEqual((pending["source"], pending["receipt_id"]), ("receipt", done["id"]))
        self.assertIsNone(shift["credited_seconds"])
        self.assertIsNone(before["totals"])
        fresh = self.today.refresh({})
        actual, = fresh["tasks"]["shifts"][0]["actuals"]
        self.assertEqual((actual["source"], actual["receipt_id"]), ("feishu", done["id"]))
        self.assertEqual(fresh["totals"]["seconds"], 2520)
        self.reviews.save({"session_id": done["id"], "source_type": "notes", "markdown": "本场说明。"})
        reviewed = self.today.open()["tasks"]["shifts"][0]["actuals"][0]
        self.assertTrue(reviewed["review_id"])
        self.assertEqual(self.register.api.attempts, 1)
