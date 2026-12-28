import unittest
from unittest.mock import patch

from workbench.review_agent import generate_review
from workbench.review_lesson import lesson_blocks
from workbench.review_coach import coach_blocks


class TeachingTest(unittest.TestCase):
    def setUp(self):
        self.cues = [dict(id=k,time=f"10:11:{k:02}",text=t) for k,t in
                     [(1,"您是不是喜欢写毛笔字"),(2,"我带您看看"),(4,"这边是活动室")]]
        self.frame = dict(anchor=2, kind="从一人到全场", time="10:11:02", facts="进房增加。", cues=self.cues)
        self.brief = dict(host="甲", date="2015-12-17", teaching_frames=[self.frame],
                          stage="synthesis", source_type="transcript", text="摘要")
        self.ans = dict(anchor=2,first=1,last=2,keep="说到了他的爱好。",gap="也问问大家。",
                        say="大家平时练什么字？",bridge="先看这一张桌子。")

    def blocks(self, **override):
        return "\n".join(lesson_blocks(self.brief,dict(teaching=[{**self.ans,**override}])))

    def test_real_quote_before_advice(self):
        out = self.blocks(quote="虚构引文",time="12:00",facts="虚构曲线")
        self.assertIn("> 主播 10:11:01「您是不是喜欢写毛笔字 / 我带您看看」",out)
        self.assertIn("10:11:02 · 从一人到全场",out)
        self.assertNotIn("虚构",out)
        self.assertLess(out.index("我带您看看"),out.index("值得保留"))
        self.assertIn("数据变化：进房增加。",out)

    def test_no_crossing_gaps_or_invented_cues(self):
        for bad in [dict(anchor=3),dict(first=0),dict(first=True),dict(last=4),dict(last=1),
                    dict(say="退出直播间找管家报名"),dict(bridge="去退出直播间联系管家"),dict(keep="",gap="")]:
            self.assertFalse(self.blocks(**bad))
        self.assertEqual(lesson_blocks(self.brief,{}),[])

    def test_schema_only_when_frames_present(self):
        with patch("workbench.review_agent._invoke",side_effect=RuntimeError) as mock:
            for stage,include in [("synthesis",True),("full",True),("part",False)]:
                with self.assertRaises(RuntimeError):
                    generate_review({**self.brief,"stage":stage})
                payload,_,schema,_=mock.call_args.args
                self.assertEqual("teaching_frames" in payload,include)
                self.assertEqual("teaching" in schema["properties"],include)

    def test_review_can_quote_exit_but_never_recommend_it(self):
        frame = {**self.frame,"goal":"收尾","task":"invite",
                 "cues":[dict(id=2,time="10:11:02",text="退出直播间")]}
        out = coach_blocks({"coach_frames":[frame]},dict(scenes=[dict(task="invite",cue=2,
                           say="大家退出直播间直接报名。",bridge="退出去吧。")]))
        self.assertIn("> 主播 10:11:02　退出直播间",out)
        self.assertFalse(any("退出" in s for s in out if not s.startswith(">")))
        self.assertTrue(any(s.startswith("我会这样说") for s in out))
