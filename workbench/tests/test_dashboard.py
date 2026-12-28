import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from workbench.dashboard import overview
from workbench.fields import CHINA, Stop


TEST_MARKER = "test-only-marker"


def live(key, day, start, host, *, platform="视频号", account="模拟账号甲", **metrics):
    return dict(actual_key=key, date=day, start=start, host=host, platform=platform,
                account=account, duration="01:30:00", metrics=metrics)


class DashboardTest(unittest.TestCase):
    def setUp(self):
        clock = patch("workbench.dashboard.now", return_value=datetime(2015, 12, 18, tzinfo=CHINA))
        clock.start()
        self.addCleanup(clock.stop)
        self.rows = [
            live("morning", "2015-11-30", "09:00:00", "主播甲", 场观=200, 毛线索=4, 有效线索=1),
            live("unknown", "2015-11-30", "16:00:00", "主播乙", platform="", account="", 场观=800),
            live("douyin", "2015-10-30", "09:00:00", "主播乙", platform="抖音", account="模拟账号乙", 场观=300),
            live("afternoon", "2015-11-30", "14:00:00", "主播甲", 场观=500, 最高在线人数=50, 毛线索=6),
        ]
        self.batch = None
        self.seen = []
        self.reviews = SimpleNamespace(history=SimpleNamespace(snapshot=self.snapshot),
                                       leads=SimpleNamespace(dashboard_counts=self.counts))

    def snapshot(self):
        return dict(updated="2015-12-18 09:10", rows=self.rows, key="mock-id")

    def counts(self, rows):
        self.seen.append(rows)
        return self.batch

    def test_default_month_uses_latest_data_and_lists_current_month(self):
        result = overview(self.reviews, {})
        self.assertEqual(result["month"], "2015-11")
        self.assertEqual(result["months"], ["2015-12", "2015-11", "2015-10"])
        self.assertEqual(result["updated"], "2015-12-18 09:10")
        self.assertEqual(result["leads_updated"], "")
        self.assertEqual([row["actual_key"] for row in result["rows"]], ["unknown", "afternoon", "morning"])
        self.assertEqual(result["total"]["views"], 1_500)
        self.assertEqual(result["total"]["gross"], 10)

    def test_filters_match_exact_values_and_month_options_ignore_other_filters(self):
        filtered = overview(self.reviews, dict(month="2015-11", platform="视频号", host="主播甲", account="模拟账号甲"))
        self.assertEqual([row["actual_key"] for row in filtered["rows"]], ["afternoon", "morning"])
        self.assertEqual(filtered["options"], dict(platform=["视频号", ""], host=sorted(["主播甲", "主播乙"]), account=["模拟账号甲", ""]))
        self.assertEqual(filtered["total"]["views"], 700)
        unknown = overview(self.reviews, dict(month="2015-11", platform="", account=None))
        self.assertEqual([row["actual_key"] for row in unknown["rows"]], ["unknown"])
        missing_names = overview(self.reviews, dict(month="2015-11", host=""))
        self.assertEqual(missing_names["rows"], [])

    def test_company_counts_receive_full_snapshot_and_only_project_public_session_fields(self):
        self.rows[3].update(identity="private-identity", note="private-note")
        self.rows[3]["metrics"]["secret"] = TEST_MARKER
        self.batch = {"updated": "2015-12-18 09:15", "totals": {
            "afternoon": dict(gross=30, yes=10, pending=0, focus=0, weighted=10),
            "douyin": dict(gross=99, yes=99, pending=0, focus=0, weighted=99),
        }}
        result = overview(self.reviews, dict(month="2015-11", host="主播甲"))
        self.assertEqual(len(self.seen), 1)
        self.assertIs(self.seen[0], self.rows)
        self.assertEqual(result["lead_source"], "company")
        self.assertEqual(result["leads_updated"], "2015-12-18 09:15")
        self.assertEqual(result["total"]["gross"], 30)
        self.assertIsNone(result["rows"][1]["gross"])
        self.assertNotIn("key", result)
        self.assertNotIn(TEST_MARKER, str(result))
        self.assertEqual(result["rows"][0], dict(date="2015-11-30", start="14:00:00", host="主播甲",
                                                 account="模拟账号甲", platform="视频号", duration_seconds=5_400,
                                                 actual_key="afternoon", views=500, peak=50, gross=30, yes=10, pending=0))

    def test_explicit_empty_month_and_empty_snapshot_return_zero_sessions(self):
        result = overview(self.reviews, {"month": "2015-09"})
        self.assertEqual(result["month"], "2015-09")
        self.assertIn("2015-09", result["months"])
        self.assertEqual(result["options"], dict(platform=[], host=[], account=[]))
        self.assertEqual(result["total"]["sessions"], 0)
        self.rows = []
        result = overview(self.reviews, {"month": None})
        self.assertEqual(result["month"], "2015-12")
        self.assertEqual(result["months"], ["2015-12"])

    def test_invalid_filters_do_not_enter_the_data_pipeline(self):
        for data in ({"month": "2015-13"}, {"month": "2015-1"}, {"month": True}, {"platform": ["视频号"]}):
            with self.subTest(data=data), self.assertRaises(Stop):
                overview(self.reviews, data)
        self.assertEqual(self.seen, [])
