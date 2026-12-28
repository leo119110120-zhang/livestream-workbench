from datetime import datetime, time
from hashlib import sha256
from os import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from workbench.schedule_excel import (
    ScheduleConflictError,
    load_month,
    save_month,
)


def windows_permission_error(code):
    error = PermissionError()
    error.winerror = code
    return error


class ScheduleExcelTest(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "直播排班.xlsx"

    def test_new_month_round_trip_and_workbook_formulas(self):
        state = load_month(self.path, "2000-02")
        self.assertFalse(state["exists"])
        self.assertFalse(self.path.exists())
        self.assertTrue(all(value is None for value in state["targets"].values()))
        self.assertEqual(state["shifts"], [])
        self.assertEqual(state["actuals"], [])
        state["targets"]["主播丙"] = 6.5
        state["shifts"] = [
            {"date": "2000-02-29", "host": "主播丙", "start": "09:15:00",
             "end": "10:28:01", "note": "=按通知备班"},
            {"date": "2000-02-29", "host": "主播丙", "start": "11:00:00",
             "end": "11:45:00", "note": ""},
        ]
        state["actuals"] = [
            {"id": "one", "date": "2000-02-12", "host": "主播丙",
             "start": "2000-02-12T09:00:00", "end": "2000-02-12T10:00:00",
             "seconds": 3598, "reason": "", "platform": "视频号", "session": "a" * 64},
            {"id": "two", "date": "2000-02-12", "host": "外部示例",
             "start": "2000-02-12T10:00:00", "end": "2000-02-12T11:00:00",
             "seconds": 3600, "reason": "排除主播"},
        ]
        state["refreshed_at"] = "2000-02-12T17:12:43+08:00"
        state["source"] = "https://example.invalid/live"
        state["source_key"] = "c" * 64
        state["source_kind"] = "bitable"
        revision = save_month(self.path, "2000-02", state)
        result = load_month(self.path, "2000-02")
        self.assertEqual(revision, sha256(self.path.read_bytes()).hexdigest())
        self.assertTrue(result["exists"])
        for key in ("targets", "shifts", "actuals", "refreshed_at", "source", "source_key", "source_kind"):
            self.assertEqual(result[key], state[key])
        workbook = load_workbook(self.path)
        self.addCleanup(workbook.close)
        self.assertEqual(workbook.sheetnames, ["2月排班", "计划班次", "实播明细"])
        self.assertEqual(workbook["2月排班"]["B43"].value, datetime(2000, 2, 29))
        self.assertIn("NOW()", workbook["计划班次"]["H8"].value)
        self.assertIn("B8+F8", workbook["计划班次"]["H8"].value)
        self.assertEqual(workbook["计划班次"]["I8"].data_type, "s")
        self.assertAlmostEqual(workbook["实播明细"]["F9"].value, 3598 / 3600)
        self.assertEqual(workbook["实播明细"]["G9"].value, "计入")
        self.assertEqual(workbook["实播明细"]["G10"].value, "排除主播")
        self.assertEqual(workbook["实播明细"]["B6"].hyperlink.target, state["source"])
        self.assertTrue(any(dimension.hidden for dimension in workbook["实播明细"].column_dimensions.values()))

    def test_legacy_actual_refresh_retains_layout_targets_and_plan_rows(self):
        workbook = Workbook()
        overview = workbook.active
        overview.title = "12月排班"
        overview["B7"] = "主播甲"
        overview["C7"] = 50
        overview["B15"] = datetime(2015, 12, 1)
        overview.freeze_panes = "A15"
        overview.print_title_rows = "$1:$14"
        plan = workbook.create_sheet("计划班次")
        plan["B8"] = datetime(2015, 12, 12)
        plan["D8"] = "上午"
        plan["E8"] = "主播甲"
        plan["E8"].font = Font(bold=True)
        plan["F8"], plan["G8"] = time(9), time(13)
        plan["I8"] = "约 4 小时"
        plan["B9"] = datetime(2015, 12, 13)
        plan["D9"] = "上午"
        actuals = workbook.create_sheet("实播明细")
        actuals["C5"], actuals["D5"] = datetime(2015, 12, 12), "17:15"
        actuals["B6"] = "飞书《直播数据登记》"
        actuals["B6"].hyperlink = "https://example.invalid/source"
        actuals["B9"], actuals["C9"] = datetime(2015, 12, 1), "主播甲"
        actuals["D9"], actuals["E9"] = datetime(2015, 12, 1, 9), datetime(2015, 12, 1, 11)
        actuals["F9"], actuals["G9"], actuals["H9"] = 1.8, "计入", "existing"
        actuals["I8"], actuals["I9"] = "旧版计算", "=F9*60"
        workbook.save(self.path)
        workbook.close()

        state = load_month(self.path, "2015-12")
        self.assertEqual(state["targets"]["主播甲"], 50)
        self.assertEqual(state["refreshed_at"], "2015-12-12T17:15:00+08:00")
        self.assertEqual(state["actuals"][0]["seconds"], 6480)
        self.assertEqual(len(state["shifts"]), 1)
        state["actuals"][0].update(platform="快手", session="b" * 64)
        save_month(self.path, "2015-12", state)
        state = load_month(self.path, "2015-12")
        self.assertEqual(state["actuals"][0].get("platform"), "快手")
        self.assertEqual(state["source"], "https://example.invalid/source")

        workbook = load_workbook(self.path)
        workbook["实播明细"]["D9"] = datetime(2015, 12, 1, 9, 15)
        workbook.save(self.path)
        workbook.close()
        state = load_month(self.path, "2015-12")
        self.assertNotIn("session", state["actuals"][0])
        state["actuals"] = []
        save_month(self.path, "2015-12", state)
        result = load_month(self.path, "2015-12")
        self.assertEqual(result["shifts"], state["shifts"])
        self.assertEqual(result["targets"], state["targets"])
        self.assertEqual(result["actuals"], [])
        workbook = load_workbook(self.path)
        self.addCleanup(workbook.close)
        self.assertEqual(workbook["12月排班"].freeze_panes, "A15")
        self.assertEqual(workbook["12月排班"].print_title_rows, "$1:$14")
        self.assertTrue(workbook["计划班次"]["E8"].font.bold)
        self.assertEqual(workbook["计划班次"]["B9"].value, datetime(2015, 12, 13))
        self.assertEqual(workbook["实播明细"]["B6"].hyperlink.target, "https://example.invalid/source")
        self.assertIsNone(workbook["实播明细"]["H9"].value)
        self.assertEqual(workbook["实播明细"]["I9"].value, "=F9*60")
        self.assertFalse(workbook["实播明细"].column_dimensions["I"].hidden)

    def test_stale_update_preserves_previous_save(self):
        original = load_month(self.path, "2015-12")
        state = load_month(self.path, "2015-12")
        state["targets"]["主播甲"] = 40
        save_month(self.path, "2015-12", state)
        saved = self.path.read_bytes()
        original["targets"]["主播甲"] = 30
        with self.assertRaises(ScheduleConflictError):
            save_month(self.path, "2015-12", original)
        self.assertEqual(self.path.read_bytes(), saved)

    def test_excel_summary_requires_an_actual_snapshot_for_gaps(self):
        state = load_month(self.path, "2015-12")
        state["targets"]["主播甲"] = 50
        save_month(self.path, "2015-12", state)
        workbook = load_workbook(self.path)
        self.addCleanup(workbook.close)
        overview = workbook["12月排班"]
        for cell in ("D7", "E7", "G7"):
            self.assertIn("COUNT('实播明细'!$C$5)=0", overview[cell].value)
        self.assertNotIn("COUNT('实播明细'!$C$5)", overview["F7"].value)
        self.assertIsNone(workbook["实播明细"]["C5"].value)
        self.assertEqual(workbook.calculation.calcMode, "autoNoTable")
        self.assertTrue(workbook.calculation.fullCalcOnLoad)

    def test_failed_replace_keeps_original_and_removes_temporary_file(self):
        state = load_month(self.path, "2015-12")
        state["revision"] = save_month(self.path, "2015-12", state)
        saved = self.path.read_bytes()
        state["targets"]["主播甲"] = 30
        with patch("workbench.schedule_excel.os.replace", side_effect=PermissionError) as attempt:
            with self.assertRaisesRegex(PermissionError, "Excel"):
                save_month(self.path, "2015-12", state)
        attempt.assert_called_once()
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_transient_windows_replace_errors_retry_the_atomic_save(self):
        state = load_month(self.path, "2015-12")
        state["revision"] = save_month(self.path, "2015-12", state)
        for code in (5, 32, 33):
            with self.subTest(winerror=code):
                state["targets"]["主播甲"] = code

                def transient_replace(source, destination):
                    if attempt.call_count == 1:
                        raise windows_permission_error(code)
                    return replace(source, destination)

                with patch("workbench.schedule_excel.os.replace", side_effect=transient_replace) as attempt:
                    state["revision"] = save_month(self.path, "2015-12", state)

                self.assertEqual(attempt.call_count, 2)
                self.assertEqual(load_month(self.path, "2015-12")["targets"]["主播甲"], code)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_excel_save_during_replace_retry_preserves_external_changes(self):
        state = load_month(self.path, "2015-12")
        state["revision"] = save_month(self.path, "2015-12", state)
        state["targets"]["主播甲"] = 30

        def save_in_excel(delay):
            workbook = load_workbook(self.path)
            try:
                workbook["12月排班"]["C7"] = 48
                workbook.save(self.path)
            finally:
                workbook.close()

        with patch("workbench.schedule_excel.os.replace", side_effect=windows_permission_error(5)) as attempt:
            with patch("workbench.schedule_excel.sleep", side_effect=save_in_excel, create=True):
                with self.assertRaises(ScheduleConflictError):
                    save_month(self.path, "2015-12", state)
        attempt.assert_called_once()
        self.assertEqual(load_month(self.path, "2015-12")["targets"]["主播甲"], 48)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_excel_lock_appearing_during_retry_stops_before_the_next_replace(self):
        state = load_month(self.path, "2015-12")
        state["revision"] = save_month(self.path, "2015-12", state)
        saved = self.path.read_bytes()
        marker = self.path.with_name("~$" + self.path.name)
        state["targets"]["主播甲"] = 30

        with patch("workbench.schedule_excel.os.replace", side_effect=windows_permission_error(32)) as attempt:
            with patch("workbench.schedule_excel.sleep", side_effect=lambda delay: marker.touch(), create=True):
                with self.assertRaisesRegex(PermissionError, "Excel"):
                    save_month(self.path, "2015-12", state)
        attempt.assert_called_once()
        self.assertTrue(marker.exists())
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertCountEqual(self.path.parent.iterdir(), [self.path, marker])

    def test_persistent_windows_replace_error_stops_after_short_retries(self):
        state = load_month(self.path, "2015-12")
        state["revision"] = save_month(self.path, "2015-12", state)
        saved = self.path.read_bytes()

        with patch("workbench.schedule_excel.os.replace", side_effect=windows_permission_error(33)) as attempt:
            with patch("workbench.schedule_excel.sleep", create=True) as wait:
                with self.assertRaisesRegex(PermissionError, "Excel"):
                    save_month(self.path, "2015-12", state)
        self.assertGreater(attempt.call_count, 1)
        self.assertLessEqual(attempt.call_count, 5)
        self.assertLessEqual(sum(call.args[0] for call in wait.call_args_list), 1.0)
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
