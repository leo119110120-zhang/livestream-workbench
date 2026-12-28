import tempfile
import unittest

from workbench.columns import MissingMetrics, conflicts
from workbench.fields import METRICS, Stop, normalize
from workbench.recognition import extract_result
from workbench.tests.test_register import ROW, fixture, image


def scan(platform, **metrics):
    return extract_result({
        "one_session": True, "platform": platform, "account": "演示-直播间",
        "duration": "01:00:17", "start": "09:30",
        "metrics": [{"label": name, "value": value} for name, value in metrics.items()],
    })


class TestLabels(unittest.TestCase):
    def test_screenshot_end_alone_does_not_create_a_draft(self):
        with self.assertRaisesRegex(Stop, "没有读出有效数据"):
            extract_result({"one_session": True, "platform": "快手", "end": "11:00:00"})

    def test_only_video_account_is_filled_from_screenshot(self):
        self.assertEqual(scan("视频号")[0]["account"], "演示-直播间")
        for platform in ("抖音", "快手", None):
            with self.subTest(platform=platform):
                row, _ = scan(platform)
                self.assertEqual(row["account"], "")

    def test_audience_count_fills_views_only(self):
        for platform in ("抖音", "快手"):
            with self.subTest(platform=platform):
                row, uncertain = scan(platform, 观众人数="106")
                self.assertEqual({key: row[key] for key in METRICS if row[key]}, {"views": "106"})
                self.assertEqual(uncertain, [])

    def test_watch_minutes_with_explicit_unit_convert_to_seconds(self):
        for label, raw, seconds in (
            ("人均看播时长（分）", "2.9", "174"),
            ("人均看播时长(分钟)", "0", "0"),
            ("人均看播时长", "1.2分钟", "72"),
        ):
            with self.subTest(label=label, raw=raw):
                row, uncertain = scan("快手", **{label: raw})
                self.assertEqual(row["watch"], seconds)
                self.assertEqual(uncertain, [])

    def test_channels_original_metrics_are_not_interchangeable(self):
        row, _ = scan("视频号", 累计观看人数="100", 直播曝光人数="500", 直播曝光次数="1000",
                      评论人数="4", 净增关注="0", 分享直播间人数="0", 最高在线人数="5", 人均观看时长="1分8秒")
        self.assertEqual((row["views"], row["reach"], row["impressions"]), ("100", "500", "1000"))
        self.assertEqual((row["watch"], row["peak"], row["shares"]), ("68", "5", "0"))
        self.assertEqual((row["commenters"], row["net_followers"]), ("4", "0"))
        for key in ["comments", "followers", "host", "end", "control"]:
            self.assertEqual(row[key], "")

    def test_channels_only_uses_registered_watch_metric_in_either_order(self):
        for metrics, expected in (
            ({"人均观看时长": "1 分 48 秒", "人均看播时长": "1分47秒"}, "108"),
            ({"人均看播时长": "1分47秒", "人均观看时长": "1分48秒"}, "108"),
            ({"人均看播时长（分）": "2.9", "人均观看时长（秒）": "0"}, "0"),
            ({"人均看播时长": "1分47秒"}, ""),
            ({"人均看播时长（秒）": "107"}, ""),
            ({"人均看播时长（分）": "1.5"}, ""),
        ):
            with self.subTest(metrics=metrics):
                row, flags = scan("视频号", **metrics)
                self.assertEqual((row["watch"], flags), (expected, []))
                self.assertEqual(row["duration"], "01:00:17")

    def test_watch_conflicts_and_unclear_primary_still_need_review(self):
        for platform, metrics in (
            ("视频号", {"人均观看时长": "1分48秒", "人均观看时长（秒）": "107", "人均看播时长": "1分47秒"}),
            ("视频号", {"人均观看时长": "01:48", "人均看播时长": "1分47秒"}),
            ("快手", {"人均观看时长": "1分48秒", "人均看播时长": "1分47秒"}),
        ):
            with self.subTest(platform=platform, metrics=metrics):
                row, flags = scan(platform, **metrics)
                self.assertEqual((row["watch"], flags), ("", ["watch"]))

    def test_channels_dashboard_prefers_exact_views_and_accepts_wan_exposure(self):
        row, flags = scan("视频号", 累计看播人数="1.0 万", 直播曝光次数="1.6万",
                          累计观看人数="10,200", 直播曝光人数="1.2万")
        self.assertEqual((row["views"], row["impressions"], row["reach"]), ("10200", "1.6万", "1.2万"))
        self.assertCountEqual(flags, ["impressions", "reach"])
        confirmed = normalize({**ROW, **{key: row[key] for key in ("views", "impressions", "reach")}})
        self.assertEqual((confirmed["views"], confirmed["impressions"], confirmed["reach"]),
                         ("10200", "16000", "12000"))

    def test_conflicting_exact_and_abbreviated_values_still_require_review(self):
        row, flags = scan("视频号", 累计观看人数="10,200", 累计看播人数="1.8万", 直播曝光次数="1.6万+")
        self.assertEqual(row["views"], "")
        self.assertEqual(row["impressions"], "")
        self.assertCountEqual(flags, ["views", "impressions"])

    def test_douyin_counts_and_net_change(self):
        row, _ = scan("抖音", 观看人次="900", 观看人数="700", 新增粉丝="6", 净增粉丝="-2",
                      评论次数="37", 分享次数="10", 直播间曝光人数="1000")
        self.assertEqual((row["view_events"], row["views"]), ("900", "700"))
        self.assertEqual((row["followers"], row["net_followers"]), ("6", "-2"))
        self.assertEqual((row["comments"], row["share_events"], row["shares"]), ("37", "10", ""))
        self.assertEqual(normalize({**ROW, "net_followers": "-2"})["net_followers"], "-2")

    def test_kuaishou_ambiguous_values_and_empty_platform(self):
        row, uncertain = scan("快手", 看播人数="1.2万", 人均看播时长="01:08", 最高同时在线人数="17",
                              播放次数="1,231", 观看人次="560", 点赞次数="27")
        self.assertEqual(row["peak"], "17")
        self.assertEqual(row["view_events"], "560")
        self.assertEqual(row["views"], "1.2万")
        self.assertCountEqual(uncertain, ["watch", "views"])
        with self.assertRaisesRegex(Stop, "直播平台"):
            normalize({**ROW, "platform": ""})
        self.assertEqual(scan("其他")[0]["platform"], "")

    def test_disagreeing_duplicate_labels_are_not_summed(self):
        row, flags = scan("视频号", 累计观看人数="97", 累计看播人数="98")
        self.assertEqual(row["views"], "")
        self.assertIn("views", flags)


class TestMapping(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.service = fixture(temp.name, connect=False)
        self.api = self.service.api
        self.target = self.api.targets()[0].key

    def bind(self, platform_mode):
        plan = self.api.plan(self.target)
        self.service.bind({
            "key": self.target, "mode": "precise", "signature": plan.signature,
            "confirmed": True, "platform_mode": platform_mode,
        })
        return self.service._live()[0]

    def test_missing_platform_requires_selection(self):
        with self.assertRaisesRegex(Stop, "没有平台列"):
            self.bind(None)
        plan = self.bind("local")
        row = normalize({**ROW, "platform": "快手", "note": "临时换班"})
        fields = plan.encode(row, "precise")
        self.assertNotIn("平台", fields)
        self.assertEqual(fields["备注"], "临时换班")
        self.assertEqual(fields["直播账号"], ROW["account"])
        self.assertEqual(plan.session_key(row), plan.session_key(normalize(ROW)))

    def test_only_original_watch_column_is_written(self):
        self.api.columns.extend([("人均看播时长", 1), ("人均观看时长", 1)])
        plan = self.bind("local")
        fields = plan.encode(normalize({**ROW, "watch": "108"}), "precise")
        self.assertEqual(fields["人均观看时长"], "108")
        self.assertNotIn("人均看播时长", fields)

    def test_distinct_platforms_do_not_collide_when_storable(self):
        for policy in ("note", "column"):
            if policy == "column":
                self.api.columns.append(("直播平台", 1))
            plan = self.bind(policy)
            row = normalize({**ROW, "note": "换班"})
            other = normalize({**row, "platform": "快手"})
            fields = plan.encode(row, "precise")
            self.assertEqual(fields["直播账号"], ROW["account"])
            self.assertEqual(fields["备注"], "【视频号】换班" if policy == "note" else "换班")
            self.assertNotEqual(plan.session_key(row), plan.session_key(other))
            self.assertEqual(conflicts(plan, other, [("ref", fields)]), ([], []))
            self.assertEqual(len(conflicts(plan, row, [("ref", fields)])[0]), 1)
            old = {k: v for k, v in fields.items() if k not in ("直播平台", "备注")}
            self.assertTrue(conflicts(plan, other, [("ref", old)])[0])

    def test_prefers_platform_column_then_generic_and_verifies_readback(self):
        self.api.columns.extend([("平台", 1), ("视频号-场观", 2), ("场观（快手）", 2), ("抖音评论次数", 2)])
        plan = self.bind("column")
        for platform, column in [("视频号", "视频号-场观"), ("快手", "场观（快手）"), ("抖音", "场观")]:
            row = normalize({**ROW, "platform": platform})
            fields = plan.encode(row, "tenth")
            self.assertEqual(fields["平台"], platform)
            self.assertEqual(fields[column], 1000)
            self.assertEqual(sum("场观" in name for name in fields), 1)
            self.assertTrue(plan.matches(fields, fields))
            self.assertFalse(plan.matches(fields, {**fields, column: 0}))
        with self.assertRaises(MissingMetrics):
            plan.encode(normalize({**ROW, "comments": "3"}), "tenth")

    def test_explicit_skip_is_exact_and_lasts_only_for_one_confirmation(self):
        self.api.columns.append(("评论次数", 2))
        self.bind("note")
        draft = self.service.scan(image())["draft"]
        values = {**draft["values"], "commenters": "4", "net_followers": "0", "followers": ""}
        preview = self.service.save({**draft, "check": True, "values": values})
        self.assertNotIn("ticket", preview)
        self.assertCountEqual(preview["unmatched"], ["commenters", "net_followers"])
        approved = self.service.save({**preview["draft"], "check": True, "skipped": preview["unmatched"]})
        self.assertIn("ticket", approved)
        request = {**approved["draft"], "ticket": approved["ticket"], "confirmed": True}
        with self.assertRaises(Stop):
            self.service.confirm(request)
        self.assertFalse(self.api.attempts)
        checked = self.service.save({**preview["draft"], "check": True, "skipped": preview["unmatched"]})
        self.api.fault = "timeout"
        result = self.service.confirm({**request, "ticket": checked["ticket"], "skipped": checked["skipped"]})
        self.assertEqual(self.service.reconcile(result)["draft"]["state"], "done")
        self.assertNotIn("评论次数", self.api.rows["rec1"])
        self.assertNotIn("新增关注数", self.api.rows["rec1"])

    def test_write_to_matching_columns_preserves_zero(self):
        self.api.columns.extend([("平台", 1), ("评论人数", 2), ("净增关注", 2),
                                 ("直播曝光人数", 2), ("直播曝光次数", 2)])
        plan = self.bind("column")
        fields = plan.encode(normalize({**ROW, "commenters": "4", "net_followers": "0",
                                        "reach": "500", "impressions": "1000", "followers": ""}), "precise")
        self.assertEqual(fields["评论人数"], 4)
        self.assertEqual(fields["净增关注"], 0)
        self.assertEqual(fields["直播曝光人数"], 500)
        self.assertEqual(fields["直播曝光次数"], 1000)
        self.assertNotIn("新增关注数", fields)
