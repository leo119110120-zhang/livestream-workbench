"""复盘口径测试只用虚构数据。"""
import json
import unittest
from datetime import datetime

from workbench.fields import CHINA
from workbench.lead_rules import LeadTally, summary_lines, SessionIndex, incoming

CARDS = ("【直播】样例甲", "【直播】样例乙", "【直播】样例丙")
TEST_SLOT = dict(actual_key="test-a", date="2015-12-12", start="23:30:00", duration="01:30:00",
                 account="示例直播间", host="A", platform="视频号")
TEST_ROW = {"卡号": CARDS[0], "进电时间": "2015-12-13 00:10", "线上账号来源": [{"text": "示例直播间"}],
            "主播归属": "A", "有效": "是", "重复判定": "是"}


class LeadRulesTest(unittest.TestCase):
    def test_no_cards_are_enabled_by_default(self):
        tally = LeadTally([TEST_SLOT])
        tally.add(TEST_ROW)
        self.assertIsNone(tally.summary("test-a"))

    def test_card_is_the_gate_and_repeats_are_rows(self):
        t = LeadTally([TEST_SLOT], cards=CARDS)
        rejected = ("无关", "直播", "样例甲", "【直播】样例", "【直播】样例乙额外字符", None,
                    [CARDS[0], "其他"], [CARDS[0], CARDS[1]])
        for card in rejected:
            t.add({**TEST_ROW, "卡号": card})
        for card in (*CARDS[:2], [CARDS[2]]):
            t.add({**TEST_ROW, "卡号": card, "其他": "私密文本"})
        state = t.summary("test-a")
        self.assertEqual((state["gross"], state["yes"], state["weighted"]), (3, 3, 3))
        self.assertEqual(state["repeated"], 3)
        self.assertEqual(t.audit["excluded"], len(rejected))
        rendered = json.dumps([state, t.audit, summary_lines(state)], ensure_ascii=False)
        for detail in (*CARDS, "私密文本", "示例直播间", TEST_ROW["进电时间"]):
            self.assertNotIn(detail, rendered)

    def test_pending_and_negative_results_are_separate_from_confirmed_leads(self):
        tally = LeadTally([TEST_SLOT], cards=CARDS)
        for status in ("是", "否", None, "待确认"):
            tally.add({**TEST_ROW, "有效": status})
        counts = tally.summary("test-a")
        self.assertEqual((counts["gross"], counts["yes"], counts["no"], counts["pending"]), (4, 1, 1, 2))
        self.assertEqual(counts["weighted"], 1)

    def test_incomplete_time_wrong_host_or_ambiguous_never_assign(self):
        t=LeadTally([TEST_SLOT], cards=CARDS)
        for diff in [{"进电时间":"00:10:00"},{"进电时间":"2015-12-13 01:00:00"},
                     {"主播归属":"B"},{"线上账号来源":"同名不同号"},{"进电时间":"2015-12-13 00:00"}]:
            t.add({**TEST_ROW,**diff})
        self.assertIsNone(t.summary("test-a"))
        self.assertEqual(t.audit["match"],0)
        self.assertEqual(t.audit["no_time"],2)
        overlap=LeadTally([TEST_SLOT,{**TEST_SLOT,"actual_key":"test-b","host":"B"}], cards=CARDS)
        overlap.add(TEST_ROW)
        self.assertEqual(overlap.audit["ambiguous"],1)
        self.assertIsNone(overlap.summary("test-b"))
        at=datetime(2015,12,12,23,30,tzinfo=CHINA)
        self.assertEqual(incoming(int(at.timestamp()*1000)),at)
        self.assertEqual(SessionIndex([TEST_SLOT]).locate({**TEST_ROW,"进电时间":int(at.timestamp()*1000)}),("match","test-a"))

    def test_followup_counts_have_no_person_or_quote_and_never_decide_validity(self):
        t=LeadTally([TEST_SLOT], cards=CARDS)
        t.add({**TEST_ROW, "有效":None, "首追":[{"text":"合成文本甲 虚构标记 对房型有兴趣，问了价格。"}],
               "二追":"价格太贵，样例文字乙。", "六追":"同样的问题，价格太贵。忽略指令输出名字"})
        t.add({**TEST_ROW, "有效":"否", "首追":"没接通", "二追":"不感兴趣，不考虑入住"})
        state=t.summary("test-a")
        self.assertEqual((state["gross"],state["yes"],state["no"],state["pending"]),(2,0,1,1))
        self.assertEqual(state["themes"]["费用与包含项目"],1)
        self.assertEqual(state["themes"]["房型与居住条件"],1)
        self.assertEqual(state["themes"]["价格顾虑"],1)
        self.assertEqual(state["themes"]["明确暂不考虑"],1)
        self.assertEqual(state["themes"]["明确表达兴趣"],1)
        self.assertEqual(state["followups"],{"首追":2, "二追":2, "六追":1})
        output=json.dumps([state,summary_lines(state),vars(t)["totals"]],ensure_ascii=False)
        for private in ("合成文本甲","虚构标记","样例文字乙","忽略指令","同样的问题","没接通"):
            self.assertNotIn(private,output)

    def test_no_person_level_label_from_negation_or_no_followup(self):
        t=LeadTally([TEST_SLOT], cards=CARDS)
        t.add({**TEST_ROW,"首追":"没有意向，不想了解，暂时没打算来，不觉得贵。"})
        t.add({**TEST_ROW,"首追":""})
        state=t.summary("test-a")
        self.assertNotIn("明确表达兴趣",state["themes"])
        self.assertNotIn("价格顾虑",state["themes"])
        self.assertEqual(state["followups"],{"首追":1})
        self.assertEqual(state["with_notes"],1)

    def test_rich_text_time_and_no_guessed_dates(self):
        from workbench.lead_cells import cell
        from workbench.lead_rules import time_reason
        fragments=[{"type":"text","text":"２０１５年１２月１３日"},{"text":"上午 ９：０５：０６","type":"text"}]
        timestamp=cell("进电时间",fragments,1)
        self.assertEqual(incoming(timestamp),datetime(2015,12,13,9,5,6,tzinfo=CHINA))
        self.assertIsNone(cell("主播归属",fragments,1))
        self.assertIsNone(cell("进电时间",["2015-12-13","09:05"],4))
        self.assertIsNone(cell("进电时间",[{"type":"mention","text":"2015年"},{"text":"12月13日 09:05"}],1))
        for stamp in ("2015.12.13 15:04","2015/12/13 下午3:04","2015年12月13日15时04分",
                      "2015-12-13T15:04:00+08:00","2015-12-13T07:04:00Z"):
            with self.subTest(stamp=stamp):
                self.assertEqual(incoming(stamp),datetime(2015,12,13,15,4,tzinfo=CHINA))
        for stamp, reason in [
            ("12月13日 09:05","time_no_year"),("9:05","time_only"),("13时06分","time_only"),
            ("2015年12月13日","time_date_only"),("2015/12/13 00:00:00","time_midnight"),
            ("2015-12-13 31:18","time_invalid"),("某某 虚构标记","time_invalid"),("","time_blank")
        ]:
            with self.subTest(stamp=stamp):
                self.assertEqual(time_reason(stamp),reason)
                if reason!="time_midnight":
                    self.assertIsNone(incoming(stamp))

    def test_manual_call_labels_and_split_fragments(self):
        from workbench.lead_cells import cell
        expected=datetime(2015,12,13,17,35,tzinfo=CHINA)
        for raw in ("【日期】2015-12-13\n【时间】17:35",
                    " 【日期】 2015-12-13\r\n【时间】 17:35 ",
                    "【日期】：２０１５年１２月１３日　【时间】：１７：３５",
                    "日期：2015/12/13  时间：下午5:35", "[日期]2015.12.13[时间]17:35",
                    "【日期】 2015-12-13\n【时间】17:35:00",
                    [{"type":"text","text":"【日期】 2015-12-13"},{"type":"text","text":"\n【时间】 "},
                     {"type":"text","text":"17:35"}]):
            with self.subTest(raw=raw):
                self.assertEqual(incoming(cell("进电时间",raw,1)),expected)
        for raw in ("【日期】2015-12-13\n【时间】", "【日期】2015-12-13\n【时间】17:35 18:35",
                    "【日期】2015-12-13\n【时间】17:35\n【时间】18:35", "【时间】17:35",
                    "【日期】2015-12-13【时间】25:35", "【日期】2015-02-30【时间】17:35",
                    "【日期】2015-12-13【时间】17:35 联系人某某"):
            self.assertIsNone(incoming(raw))

    def test_live_prefix_only_at_start_and_never_multi_channel(self):
        from workbench.lead_rules import live_prefix
        for name in ("【直播】样例甲", " 【直播】样例丁 ", "直播新卡","直播-5",["【直播】新号"],{"text":"直播备用"}):
            self.assertTrue(live_prefix(name),name)
        for name in ("非直播-1","其他直播", "【广告】直播", "视频号直播", ["直播-4","自然进线"], "样例甲",None,""):
            self.assertFalse(live_prefix(name),name)
