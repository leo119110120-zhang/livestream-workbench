import json
import unittest

from workbench.dashboard_data import summarize


def session(key, *, day="2015-12-12", start="09:10:00", duration="01:00:00",
            host="主播甲", account="模拟账号甲", platform="视频号", **metrics):
    return {"actual_key": key, "date": day, "start": start, "duration": duration,
            "host": host, "account": account, "platform": platform, "metrics": metrics}


class DashboardSummaryTest(unittest.TestCase):
    def test_totals_and_breakdowns_use_actual_time_and_peak_maximum(self):
        rows = [
            session("a", 场观=1_000, 最高在线人数=70, 新增关注数=4, 净增关注=-2, 评论次数=40),
            session("b", day="2015-12-13", start="09:30:00", duration="02:00:00",
                    host="主播乙", account="模拟账号乙", platform="抖音",
                    场观=400, 最高在线人数=30, 新增关注数=3, 净增关注=3, 评论次数=10),
            session("c", start="14:05:00", duration="00:30:00", 场观=0, 评论次数=0),
        ]
        output = summarize(rows)
        totals = output["total"]
        self.assertEqual(totals["sessions"], 3)
        self.assertEqual(totals["views"], 1_400)
        self.assertEqual(totals["duration_seconds"], 12_600)
        self.assertEqual(totals["avg_views"], 466.67)
        self.assertEqual(totals["peak"], 70)
        self.assertEqual(totals["followers"], 7)
        self.assertEqual(totals["net_followers"], 1)
        self.assertEqual(totals["comments"], 50)
        self.assertEqual(totals["views_per_hour"], 400)
        for dimension, key in (("date", "2015-12-12"), ("host", "主播甲"), ("account", "模拟账号甲"), ("platform", "视频号")):
            self.assertEqual(sum(row["sessions"] for row in output[f"by_{dimension}"]), 3)
            group = next(row for row in output[f"by_{dimension}"] if row["key"] == key)
            self.assertEqual(group["sessions"], 2)
            self.assertEqual(group["views"], 1_000)
            self.assertEqual(group["coverage"]["views"], 2)
            self.assertEqual(group["coverage"]["peak"], 1)
        self.assertEqual([item["key"] for item in output["by_date"]], ["2015-12-12", "2015-12-13"])

    def test_missing_inputs_do_not_reduce_the_rate_denominator_or_become_zero(self):
        rows = [
            session("a", duration="02:00:00", 场观=1_000, 毛线索=10, 有效线索=5),
            session("b", duration="08:00:00", 毛线索=12, 有效线索=0),
            session("c", duration="", 场观=500, 评论人数=6, 净增关注=0),
            session("d", account="", platform="", 场观=True),
        ]
        output = summarize(rows)
        totals = output["total"]
        self.assertEqual(output["lead_source"], "registration")
        self.assertEqual(totals["views"], 1_500)
        self.assertEqual(totals["avg_views"], 750)
        self.assertEqual(totals["gross"], 22)
        self.assertEqual(totals["yes"], 5)
        self.assertEqual(totals["net_followers"], 0)
        self.assertIsNone(totals["comments"])
        self.assertIsNone(totals["pending"])
        self.assertEqual(totals["views_per_hour"], 500)
        self.assertEqual(totals["gross_per_1000_views"], 10)
        self.assertEqual(totals["valid_rate"], 22.73)
        self.assertEqual(totals["coverage"]["views_per_hour"], 1)
        self.assertEqual(totals["coverage"]["gross_per_1000_views"], 1)
        self.assertEqual(totals["coverage"]["valid_rate"], 2)
        self.assertIn("", [row["key"] for row in output["by_account"]])
        self.assertIn("", [row["key"] for row in output["by_platform"]])


    def test_zero_denominators_and_impossible_registration_ratios_are_unknown(self):
        totals = summarize([session("a", 场观=0, 毛线索=0, 有效线索=0),
                            session("b", 毛线索=2, 有效线索=3)])["total"]
        self.assertEqual(totals["views"], 0)
        self.assertEqual(totals["views_per_hour"], 0)
        self.assertEqual(totals["coverage"]["valid_rate"], 1)
        self.assertIsNone(totals["gross_per_1000_views"])
        self.assertIsNone(totals["valid_rate"])

    def test_opening_hour_preserves_unknown_time_and_groups_by_hour(self):
        rows = [session("b", start="14:00:00", 场观=200),
                session("a", start="09:10:00", 场观=200),
                session("d", start="09:59:59", 场观=100),
                session("c", start="")]
        output = summarize(rows)
        self.assertEqual([row["key"] for row in output["by_start_hour"]], ["09:00", "14:00", ""])
        self.assertEqual(output["by_start_hour"][0]["views"], 300)
        self.assertEqual(json.loads(json.dumps(output, allow_nan=False)), output)

    def test_empty_input_has_no_measurements_or_breakdowns(self):
        output = summarize([], {})
        self.assertEqual(output["total"]["sessions"], 0)
        self.assertIsNone(output["total"]["views"])
        self.assertEqual(output["total"]["coverage"]["views"], 0)
        for dimension in ("date", "host", "account", "platform", "start_hour"):
            self.assertEqual(output[f"by_{dimension}"], [])
