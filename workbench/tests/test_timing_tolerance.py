"""只使用合成字幕和虚构场次校验尾差，不读入实际逐字稿。"""

import unittest

from workbench.review_insights import align, archive_blocks
from workbench.transcripts import CUE, Evidence, cues, hms, split_text


def example(duration="03:00:08"):
    return dict(source_type="transcript", session=dict(start="09:00:00", duration=duration))


class TimingToleranceTest(unittest.TestCase):
    def test_three_hour_bracketed_transcript_and_five_second_overrun(self):
        starts = [3 + i * (10812 - 3) // 4701 for i in range(4702)]
        text = "\n".join(f"[{hms(t)}-{hms(t+1)}] " +
                         ("早上好呀" if t == 3 else "下播后咨询管家" if t >= 10808 else "房间采光不错")
                         for t in starts)
        match = CUE.match(text)
        self.assertEqual(text[match.end():].splitlines()[0], "早上好呀")
        self.assertEqual(cues(text)[0], (0, 3, 4))
        self.assertEqual(cues(text)[-1][1:], (10812, 10813))
        pieces = split_text(text)
        self.assertGreater(len(pieces), 1)
        self.assertEqual("".join(pieces), text)
        self.assertEqual(sum(len(cues(piece)) for piece in pieces), 4702)
        self.assertTrue(all(CUE.match(piece) for piece in pieces))
        self.assertEqual(Evidence(text).locate("早上好呀"), "00:00:03")
        brief = example()
        self.assertTrue(align(brief, dict(offset="00:00:00"), text))
        self.assertEqual(brief["alignment_offset"], 0)
        self.assertIn("5 秒", brief["scope"])
        self.assertIn("4,702", brief["coverage"])
        self.assertIn("03:00:13", brief["coverage"])
        self.assertNotIn("超出", brief["coverage"])
        self.assertNotIn("无法对齐", brief["coverage"])
        self.assertEqual(brief["session"]["duration"], "03:00:08")
        self.assertEqual(len(brief["bands"]), 13)
        self.assertEqual(brief["bands"][-1]["time"], "12:00–12:00:08")
        self.assertNotIn("咨询引导", str(brief["bands"]))

    def test_short_overrun_with_offset_clip_without_extra_band(self):
        brief = example("00:15:00")
        text = "[00:00:00 - 00:13:50] 房型\n00:13:50,000 --> 00:14:15,000\n介绍吃住"
        self.assertTrue(align(brief, dict(offset="00:01:00"), text))
        self.assertEqual(brief["alignment_offset"], 60)
        self.assertIn("15 秒", brief["scope"])
        self.assertIn("09:01–09:15", brief["scope"])
        self.assertEqual(len(brief["bands"]), 1)
        self.assertFalse(align(brief, dict(offset="00:01:01"), text))
        self.assertIsNone(brief["alignment_offset"])
        self.assertIn("超出", brief["scope"])
        self.assertEqual(brief["bands"][0]["script"], "无法对齐")

    def test_unknown_zero_reversed_clock_and_missing_in_range_cue(self):
        for text, data in [
            ("[00:00:01-00:15:04] 房型", {}),
            ("[00:15:03-00:15:04] 房型", dict(offset="00:00:00")),
            ("[00:00:02-00:00:01] 房型", dict(offset="00:00:00")),
            ("[00:01:05-00:01:06] 房型\n[00:00:01-00:15:05] 房型", dict(offset="00:00:00")),
        ]:
            with self.subTest(text=text):
                brief = example("00:15:00")
                self.assertFalse(align(brief, data, text))
                self.assertIsNone(brief["alignment_offset"])
                self.assertEqual(brief["bands"][0]["script"], "无法对齐")

    def test_local_alignment_remains_partial_if_edited_or_gap(self):
        brief = example("00:15:00")
        text = "[00:00:00-00:00:12] 房型\n[00:14:30-00:15:05] 交通"
        self.assertFalse(align(brief, dict(offset="00:00:00", edited=True), text))
        self.assertIn("删减", brief["scope"])
        self.assertIn("间隔", brief["scope"])
        self.assertEqual(brief["alignment_offset"], 0)
        self.assertIn("部分原文", brief["bands"][0]["script"])

    def test_archive_uses_same_tail_limit(self):
        brief = example("00:15:00")
        stats = dict(gross=1, yes=1, pending=0)
        align(brief, {}, "", dict(**stats, windows={0:stats}))
        brief.update(quality="", company_leads="")
        saved = "时间戳 00:00:03 至 00:15:05（200 处） · 实播 00:15:00 · 零点对应开播后 00:00:00。"
        self.assertIn("09:00:03–09:15", archive_blocks(brief, saved))
        self.assertNotIn("原稿范围内", archive_blocks(brief, saved.replace("15:05", "15:16")))
