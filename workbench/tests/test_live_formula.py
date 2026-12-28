"""模拟原表的公式、单选和旧账号；不访问飞书，也不载入本机应用配置。"""

import tempfile
import unittest

from workbench.columns import parsed_clock, parsed_day
from workbench.fields import Stop
from workbench.tests.test_register import MemoryAPI, ROW, fixture, image


SESSION = {**ROW, "start": "11:08", "end": "12:08:17", "duration": "01:00:17", "watch": "65"}
OTHER_NAME = {
    "直播日期": ROW["date"], "直播账号": "另一演示号", "主播": "主播乙",
    "开始时间": "11:08:00", "结束时间": "12:08:00", "实际直播时长": {"type": 2, "value": [1]},
    "场观": 1000, "最高在线人数": 10, "人均观看时长": [{"text": "65"}],
}


class FormulaAPI(MemoryAPI):
    def __init__(self):
        super().__init__()
        self.columns[2] = ("直播账号", 3)
        self.columns[7] = ("实际直播时长", 20)
        self.columns.append(("人均观看时长", 1))
        self.result_type = 2
        self.ready = True
        start, end = "bitable::$table[tbl].$field[fld5]", "bitable::$table[tbl].$field[fld6]"
        self.expression = (
            f"DAYS({end}, {start}) * 24 + (HOUR({end}) - HOUR({start})) + "
            f"(MINUTE({end}) - MINUTE({start})) / 60 + (SECOND({end}) - SECOND({start})) / 3600"
        )

    def _request(self, method, path, **kwargs):
        result = super()._request(method, path, **kwargs)
        if path.endswith("/fields"):
            result["items"][2]["property"] = {"options": [{"name": ROW["account"]}, {"name": "另一演示号"}]}
            result["items"][7]["property"] = {
                "type": {"data_type": self.result_type}, "formatter": "0.0", "formula_expression": self.expression,
            }
        if path.endswith("/records") and method == "POST" and self.ready:
            row = self.rows[result["record"]["record_id"]]
            row["实际直播时长"] = round((row["结束时间"] - row["开始时间"]) / 3600000, 14)
        return result


class TestLiveFormula(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = fixture(temp.name, connect=False)
        self.api = self.app.client = FormulaAPI()
        self.key = self.api.targets()[0].key
        self.plan = self.app.inspect({"key": self.key})
        self.binding = {"key": self.key, "mode": "formula", "confirmed": True,
                        "platform_mode": "note", "signature": self.plan["signature"]}
        self.app.bind(self.binding)
        self.draft = self.app.scan(image())["draft"]

    def preview(self, **changes):
        result = self.app.save({**self.draft, "values": {**SESSION, **changes}, "check": True})
        self.draft = result["draft"]
        return result

    def submit(self, check, **flags):
        return self.app.confirm({**self.draft, "ticket": check["ticket"], "confirmed": True, **flags})

    def test_formula_is_read_only_and_seconds_survive_round_trip(self):
        self.assertEqual(self.plan["types"]["duration"], "formula")
        self.assertNotIn("bitable::", str(self.app.status()))
        with self.assertRaisesRegex(Stop, "公式"):
            self.app.bind({**self.binding, "mode": "tenth"})
        check = self.preview()
        self.assertTrue(check["computed_duration"])
        self.assertEqual(check["written_duration"], "01:00:17")
        self.assertEqual(self.api.attempts, 0)
        self.assertEqual(self.submit(check)["state"], "done")
        sent, = [body["fields"] for _, path, _, body in self.api.calls if path.endswith("/records")]
        self.assertNotIn("星期", sent)
        self.assertNotIn("实际直播时长", sent)
        self.assertEqual(parsed_clock(sent["结束时间"]), "12:08:17")
        self.assertEqual(sent["直播账号"], SESSION["account"])
        self.assertEqual(sent["备注"], "【视频号】")

    def test_formula_derives_end_even_when_blank_or_stale(self):
        for end in ("", "12:08", "12:09:17"):
            result = self.preview(end=end)
            self.assertIn("ticket", result)
            self.assertEqual(result["draft"]["values"]["end"], "12:08:17")
        result = self.preview(duration="")
        self.assertIn("实际直播时长", result["blocked"])
        self.assertNotIn("ticket", result)
        self.assertEqual(result["draft"]["values"]["end"], "")
        self.assertEqual(self.api.attempts, 0)

    def test_cross_midnight(self):
        result = self.preview(start="23:45:05", end="00:45:22")
        self.assertTrue(result["overnight"])
        self.assertEqual(self.submit(result)["state"], "done")
        self.assertEqual(parsed_day(self.api.rows["rec1"]["结束时间"]), "2015-01-10")

    def test_unknown_or_changed_formula_stops_before_writing(self):
        check = self.preview()
        original = self.api.expression
        self.api.expression = original.replace("3600", "60")
        with self.assertRaisesRegex(Stop, "表头"):
            self.submit(check)
        for expr, kind in [(self.api.expression, 2), (original.replace("fld6", "fld4"), 2),
                           (original, 1), ("", 2)]:
            self.api.expression, self.api.result_type = expr, kind
            plan = self.app.inspect({"key": self.key})
            self.assertTrue(plan["problems"])
            with self.assertRaisesRegex(Stop, "未核实的公式"):
                self.app.bind({**self.binding, "signature": plan["signature"]})
        self.assertEqual(self.api.attempts, 0)

    def test_formula_missing_or_rounded_keeps_pending_then_only_reads(self):
        self.api.ready = False
        pending = self.submit(self.preview())
        self.assertEqual(pending["state"], "pending")
        row = self.api.rows["rec1"]
        row["实际直播时长"] = 1.0
        with self.assertRaisesRegex(Stop, "公式时长"):
            self.app.reconcile(pending)
        row["实际直播时长"] = {"type": 2, "value": [3617 / 3600]}
        self.assertEqual(self.app.reconcile(pending)["draft"]["state"], "done")
        self.assertEqual(self.api.attempts, 1)

    def test_zero_formula_placeholders_vs_incomplete_real_session(self):
        zero = {"实际直播时长": {"type": 2, "value": [0]}}
        self.api.rows = {"blank": zero, "reserved": {**zero, "主播": "主播甲"}}
        self.assertIn("ticket", self.preview())
        for partial in [{"场观": 0}, {"开始时间": "11:08"}, {"直播账号": SESSION["account"]},
                        {"直播日期": SESSION["date"], "主播": "主播甲"}, {"实际直播时长": 1}]:
            self.api.rows["partial"] = {**zero, **partial}
            self.assertIn("blocked", self.preview())

    def test_matching_metrics_warn_before_host_end_or_skip_decision(self):
        self.api.rows["other"] = OTHER_NAME.copy()
        result = self.preview(host="", end="", commenters="4")
        self.assertTrue(result["similar"][0]["same_metrics"])
        self.assertNotIn("ticket", result)
        self.assertEqual(result["draft"]["values"]["end"], "12:08:17")
        self.assertFalse(result["draft"]["values"]["host"])
        self.assertTrue(self.preview(commenters="4")["similar"])
        with self.assertRaisesRegex(Stop, "相近"):
            self.submit(self.preview())
        self.assertEqual(self.api.attempts, 0)
        columns = next(body["field_names"] for _, path, _, body in self.api.calls if path.endswith("/records/search"))
        self.assertTrue({"场观", "最高在线人数", "人均观看时长"}.issubset(columns))
        self.assertNotIn("有效线索", columns)
        self.api.rows["other"]["直播账号"] = SESSION["account"]
        self.assertTrue(self.preview(host="", end="")["duplicate"])

    def test_partial_coincidence_or_known_other_platform_is_not_the_same_session(self):
        for change in [{"备注": "【快手】"}, {"人均观看时长": "66"}, {"场观": None}, {"开始时间": "11:09"}]:
            self.api.rows["other"] = {**OTHER_NAME, **change}
            self.assertEqual(self.preview(host="", end="")["similar"], [])
        self.api.rows["other"] = {**OTHER_NAME, "最高在线人数": 0}
        self.assertEqual(self.preview(peak="0")["similar"], [])
