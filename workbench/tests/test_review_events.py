"""自然流关键时刻只使用脱敏的分钟序列，测试不读本机报表。"""

import unittest
from copy import deepcopy

from workbench.review_events import detect


def trend(*windows, step=1, hour=9, minute=0):
    rows = []
    for values in windows:
        for _ in range(5 // step):
            t = hour*60 + minute + len(rows)*step
            time = ("次日" if t >= 1440 else "") + f"{t//60%24:02}:{t%60:02}"
            rows.append([time, *values, *([None] * (5-len(values)))])
    return {"detail":{"minutes":step}, "preview":rows}


def event(data, kind, *args, **kwargs):
    return next(e for e in detect(data, *args, **kwargs) if e["kind"] == kind)


class EventsTest(unittest.TestCase):
    def test_rise_has_adjacent_before_during_after_without_unique_viewers(self):
        data = trend([6,5,5], [19,20,10], [18,6,6])
        snapshot = deepcopy(data)
        x = event(data, "进房突增", start="09:00:00")
        self.assertEqual((x["time"], x["minute"], x["span"]), ("09:05", 5, 5))
        self.assertIn("进房 5→20", x["facts"])
        self.assertIn("随后 5 分钟在线均值 18", x["facts"])
        self.assertIn("承接迹象", x["judgement"])
        self.assertNotIn("留存率", str(x))
        self.assertEqual(snapshot, data)

    def test_unheld_spike_and_incomplete_tail(self):
        data = trend([8,4,4], [9,15,13], [7,6,8])
        self.assertIn("没有明显抬升", event(data, "进房突增")["judgement"])
        data["preview"].pop()
        self.assertIn("暂不能判断", event(data, "进房突增")["judgement"])
        back = trend([8,4,4], [18,15,13], [7,6,8])
        self.assertIn("回吐", event(back, "进房突增")["judgement"])

    def test_fall_has_four_distinct_diagnoses(self):
        for after, reason in (([12,7,8],"优先核查流量来源"), ([12,18,23],"优先回听转场"),
                              ([12,7,23],"同时出现"), ([12,7,None],"暂不能判断")):
            data = trend([25,18,16], after)
            self.assertIn(reason,event(data,"在线回落")["judgement"])

    def test_early_online_growth_without_reach_jump(self):
        data = trend([6,9,9], [17,10,8], [22,20,18], [26,25,25])
        first, second = detect(data)
        self.assertEqual([first["kind"], second["kind"]], ["在线起势", "进房突增"])
        self.assertEqual([first["minute"],second["minute"]], [5,10])
        self.assertIn("后续进房也在高位", second["judgement"])

    def test_missing_segment_not_zero_and_low_volume_no_signal(self):
        data = trend([9,1,2],[17,21,20])
        data["preview"].pop(3)
        self.assertEqual(detect(data), [])
        self.assertEqual(detect(None), [])
        self.assertEqual(detect(trend([0,0,0], [2,2,1], [0,0,1]), {"09:07":2}), [])

    def test_next_day_gap_offset_and_five_minute_units(self):
        data = trend([5,1,2], [18,21,12], [19,8,9], hour=23, minute=55, step=5)
        x = event(data, "进房突增", start="23:50:30")
        self.assertEqual((x["time"],x["minute"]),("次日00:00",9))
        self.assertIn("每 5 分钟", x["facts"])
        self.assertIn("进房 1→21", x["facts"])

    def test_timed_comments_priority_distinct_from_people(self):
        data = trend([9,6,1,0,0], [9,6,1,4,8])
        x = event(data, "评论集中", {"09:03":1, "09:06":4, "09:07":2})
        self.assertIn("可定位评论条数 1→6", x["facts"])
        self.assertIn("可能不全", x["judgement"])
        self.assertEqual(x["minute"],6)
        self.assertIn("评论条数 0→24", event(data,"评论集中")["facts"])
        for row in data["preview"]:
            row[5] = None
        x = event(data, "评论集中")
        self.assertIn("评论人数均值 0→4", x["facts"])
        self.assertNotIn("条数", x["facts"])

    def test_comments_without_trend_can_still_be_located(self):
        comments = {"23:58":1, "次日00:00":4,"次日00:01":3}
        x = event(None, "评论集中", comments, start="23:55", duration="00:10:00")
        self.assertEqual(x["minute"],5)
        self.assertIn("条数 1→7", x["facts"])
        self.assertIn("缺少同段进房", x["judgement"])
        self.assertEqual(detect(None,comments), [])

    def test_overlapping_events_limited_and_in_order(self):
        data = trend(*([[8,5,5], [17,5,5], [27,20,17], [10,5,5]] * 4))
        items = detect(data, {"09:18":6, "09:43":9})
        self.assertEqual(len(items), 6)
        self.assertEqual(items, sorted(items, key=lambda e:e["minute"]))
        self.assertEqual(len({e["kind"] for e in items}), 4)
        for i, a in enumerate(items):
            for b in items[i+1:]:
                if a["kind"] == b["kind"]:
                    self.assertGreaterEqual(b["minute"]-a["minute"],15)
