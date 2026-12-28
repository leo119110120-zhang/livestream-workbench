"""只用虚构的来电分布、字幕检验匿名延迟对照。"""
import unittest

from workbench.review_lag import lag_summary


def run(minutes, calls, cues, missing=(), end_seconds=0):
    lines = [(m*60+5, dict(id=m, time="09:29:17", text=cues.get(m, "接着给大家说说")))
             for m in range(minutes) if m not in missing]
    counts = dict(call_minutes=calls, gross=sum(calls.values()))
    return lag_summary(counts, lines, minutes*60 + end_seconds, True)


class LagTest(unittest.TestCase):
    def test_closed_minute_ranges_and_baselines(self):
        calls = {m:1 for m in (20,21,25,26,35,36,50,51)}
        text = run(61, calls, {20:"可以联系管家，看看能不能约上。"})
        self.assertIn("1–5 分钟咨询引导 2/8（25%，全场同档 9%）", text)
        self.assertIn("6–15 分钟咨询引导 2/8（25%，全场同档 22%）", text)
        self.assertIn("16–30 分钟咨询引导 2/4（50%，全场同档 48%）", text)
        self.assertIn("样本少", text)
        for private in ("09:29:17","call_minutes","约上"):
            self.assertNotIn(private, text)

    def test_missing_or_too_short_windows_not_counted_as_zero(self):
        # 开头一条不足五分钟，第二条的前文缺第六分钟，均不计入。
        text = run(15, {4:1,8:2,12:1}, {10:"您可以打电话问"}, missing=(6,))
        self.assertIn("咨询引导 1/1", text)
        self.assertNotIn("6–15 分钟", text)
        self.assertEqual(run(10,{4:2},{}), "")
        self.assertEqual(run(10,{8:2},{},missing=(4,)), "")
        self.assertIn("咨询引导 1/1",run(5,{5:1},{0:"请联系管家"},end_seconds=2))

    def test_same_minute_negative_and_mentions_without_action(self):
        text = run(10,{7:1},{3:"看看贴片",4:"不要联系管家",5:"截图就行",7:"你们可以打电话"})
        self.assertIn("咨询引导 0/1",text)
        self.assertIn("不能证明",text)

    def test_repeated_calls_count_but_do_not_create_spurious_topic(self):
        cues = {m:"先联系管家" for m in range(45)}
        cues[30] += "，再看看房型。"
        text = run(45,{31:10,35:2},cues)
        self.assertIn("咨询引导 12/12", text)
        self.assertIn("频繁", text)
        self.assertNotIn("可回听", text)
        self.assertIn("可回听来电前 1–5 分钟房型 5/5",run(45,{m:1 for m in range(31,36)},cues))

    def test_incomplete_alignment_and_unreconciled_minutes(self):
        lines = [(m*60,dict(text="请打电话")) for m in range(10)]
        counts = dict(call_minutes={7:1},gross=1)
        self.assertEqual(lag_summary(counts, lines, 600, False),"")
        self.assertEqual(lag_summary({**counts,"gross":3}, lines, 600, True),"")
        self.assertEqual(lag_summary({**counts,"call_minutes":{10:1}},lines,600,True),"")
        self.assertEqual(lag_summary(None,lines,600,True),"")
