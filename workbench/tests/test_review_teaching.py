"""教学片段的时点、口径与原话索引。全部使用模拟字幕和曲线。"""

import unittest
from copy import deepcopy

from workbench.review_teaching import teaching_frames
from workbench.transcripts import hms


def wall(s):
    return ("次日" if s>=86400 else "")+hms(s%86400)


def script(*rows, start=36000):
    return [(at, dict(id=i,time=wall(start+at),text=text)) for i,(at,text) in enumerate(rows,1)]


def trend(n, step=1, start=36000):
    return [[wall(start+i*step*60)[:-3],i+1,2*i,3*i,None,None] for i in range(n)]


class TeachingTest(unittest.TestCase):

    def test_cross_midnight_uses_complete_windows_around_speech(self):
        start=23*3600+57*60
        lines=script((203,"截图后先退出直播间"),start=start)
        data=trend(8,start=start)
        data[3][1:4]=[999,999,999]
        frame,=teaching_frames(lines,start,480,data,1)
        self.assertEqual(frame["time"],"次日00:00:23")
        self.assertIn("23:57–次日00:00 与 次日00:01–次日00:04",frame["facts"])
        self.assertIn("在线 2→6，进房 2→10，离开 3→15",frame["facts"])
        self.assertNotIn("999",frame["facts"])

    def test_five_minute_bins_missing_field_and_gap(self):
        lines=script((660,"大家看过来，这段视频有海景"))
        data=trend(5,step=5)
        data[3][2]=None
        frame,=teaching_frames(lines,36000,1500,data,5)
        self.assertIn("5 分钟采样值", frame["facts"])
        self.assertIn("在线 2→4",frame["facts"])
        self.assertIn("进房缺数",frame["facts"])
        self.assertIn("离开 3→9",frame["facts"])
        data.pop(1)
        frame,=teaching_frames(lines,36000,1500,data,5)
        self.assertIn("缺口",frame["facts"])
        self.assertNotIn("→",frame["facts"])

    def test_no_trend_or_clock_neighbors_does_not_fabricate_peak(self):
        lines=script((10,"来，退出直播间"),(200,"截图后退出直播间"))
        frame,=teaching_frames(lines,36000,420,None,None)
        self.assertIn("无法比较",frame["facts"])
        self.assertEqual([x["id"] for x in frame["cues"]],[1])
        frame,=teaching_frames(lines,36000,420,trend(7)[:1],1)
        self.assertIn("缺少等长",frame["facts"])
        self.assertEqual(teaching_frames([],36000,60,[],1),[])

    def test_no_negated_or_unrelated_exit_and_no_fake_interest(self):
        lines=script((5,"先别退出直播间"),(10,"大家不用退出直播间"),
                     (18,"这里并不贵"),(23,"不用担心"),(29,"我也不知道要住多久"),
                     (38,"您先别"),(40,"退出直播间"),(45,"来看看视频号"),
                     (75,"请退出直播间"))
        self.assertEqual(teaching_frames(lines,36000,60,[],1),[])

    def test_temperature_contrast_keeps_both_contexts(self):
        lines=script((10,"房间里可以开暖气"),(115,"室内的温度是二十六度"),
                     (122,"外面就比较冷了"),(124,"记得带手套来"))
        frame,=teaching_frames(lines,36000,180,[],1)
        self.assertEqual(frame["time"],"10:01:55")
        self.assertEqual([x["id"] for x in frame["cues"]],[2,3,4])

    def test_distant_sentences_not_stitched_and_length_bounded(self):
        lines=script((10,"您是哪个城市的"),(330,"请点个关注"),
                     (379,"我们室内温度很暖和"),(400,"看看有哪些插花活动"))
        out=teaching_frames(lines,36000,500,[],1)
        self.assertTrue(all("问城市和求关注" not in f["kind"] for f in out))
        self.assertEqual(len(out[0]["cues"]),1)
        long=script(*[(i,"喜欢毛笔字吗" + "晚"*92) for i in range(15)])
        frame,=teaching_frames(long,36000,60,[],1)
        self.assertLessEqual(sum(len(c["text"]) for c in frame["cues"]),360)
