"""公司直播进电口径。单条明细仅用于本机归属和计数，输出无客户明细。"""
import os
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from .columns import plain
from .fields import CHINA, duration_seconds

# 卡号是完整的飞书选项，前导零和序号均有意义。拒绝模糊匹配和多选。
LIVE_CARDS = ()  # 用户在本机选择直播渠道后才统计。
FOCUS_REGION = os.environ.get("LIVESTREAM_REGION", "").strip()
WINDOW_SECONDS = 15 * 60


def live_prefix(value):
    label = scalar(value)
    return (isinstance(label,str) and 1 < len(label.strip()) <= 200 and
            label.strip().startswith(("直播","【直播")) and not re.search(r"[\x00-\x1f]",label.strip()))


def live_card(value, cards=LIVE_CARDS):
    label = scalar(value)
    if isinstance(label,str) and label.strip() in cards:
        return label.strip()
    return None


def scalar(value):
    if isinstance(value,dict):
        if "value" in value:
            return scalar(value["value"])
        return value.get("text","")
    if isinstance(value,list):
        return scalar(value[0]) if len(value)==1 else ""
    return value


def normalized(value):
    return unicodedata.normalize("NFKC",plain(scalar(value))).strip().casefold()


def stamp_text(value):
    text = normalized(value).replace("\u200b","").replace("\ufeff","").strip()
    # 私域手填常见两行【日期】和【时间】。每种标签只移除一次，剩余内容必须整体符合单个时间。
    text = re.sub(r"^(?:【\s*日期\s*】|\[\s*日期\s*\]|日期\s*:)\s*:?\s*","",text,count=1)
    text = re.sub(r"(?:【\s*时间\s*】|\[\s*时间\s*\]|时间\s*:)\s*:?\s*"," ",text,count=1)
    text = text.replace("/", "-").replace("年","-").replace("月","-").replace("日"," ")
    text = re.sub(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})\b",r"\1-\2-\3",text)
    text = re.sub(r"\s*([:-])\s*",r"\1",text)
    text = re.sub(r"(\d{1,2})[点时]\s*(\d{1,2})分(?:\s*(\d{1,2})秒)?",
                  lambda m:f"{m[1]}:{int(m[2]):02d}:{int(m[3] or 0):02d}",text)
    return " ".join(text.split())


CLOCK = r"(上午|下午|早上|晚上|中午|凌晨)?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?"


def incoming(value):
    text = stamp_text(value)
    if not text:
        return None
    if re.fullmatch(r"\d{13}",text) and 946656000000 <= int(text) <= 4133952000000:
        return datetime.fromtimestamp(int(text)/1000, CHINA)
    if re.fullmatch(r"\d{4}-\d\d-\d\d[ t]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:z|[+-]\d\d:\d\d)",text):
        try:
            return datetime.fromisoformat(text.upper()).astimezone(CHINA)
        except (ValueError,OverflowError):
            return None
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})[ t]+"+CLOCK,text)
    if match:
        period, hour = match[4], int(match[5])
        if period:
            if hour > 12:
                return None
            if period in ("下午","晚上","中午") and hour < 12:
                if period=="中午" and hour not in (1,2):
                    return None
                hour += 12
            elif period in ("上午","早上","凌晨") and hour == 12:
                hour = 0
        try:
            return datetime(int(match[1]),int(match[2]),int(match[3]),hour,int(match[6]),
                            int(match[7] or 0),tzinfo=CHINA)
        except ValueError:
            return None
    return None


def time_reason(value):
    text = stamp_text(value)
    if not text:
        return "time_blank"
    moment = incoming(value)
    if moment:
        return None if moment.hour or moment.minute or moment.second else "time_midnight"
    if re.fullmatch(CLOCK,text):
        return "time_only"
    if re.fullmatch(r"\d{1,2}-\d{1,2}\s+"+CLOCK,text):
        return "time_no_year"
    if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}",text):
        return "time_date_only"
    return "time_invalid"


class SessionIndex:
    def __init__(self, sessions, accounts=()):
        self.index = defaultdict(list)
        self.starts = {}
        for s in sessions:
            if not s.get("account") or not s.get("host"):
                continue
            start = datetime.fromisoformat(s["date"]+"T"+s["start"]).replace(tzinfo=CHINA)
            self.starts[s.get("actual_key")] = start
            end = start + timedelta(seconds=duration_seconds(s["duration"]))
            account = normalized(s["account"])
            labels = {account}
            for pair in accounts:
                if s.get("platform") == pair["platform"]:
                    names = {normalized(pair["account"]), normalized(pair["source"])}
                    if account in names:
                        labels.update(names)
            for label in labels:
                self.index[label].append((start, end, normalized(s["host"]), s.get("actual_key")))

    def windows(self, item):
        moment = incoming(item.get("进电时间"))
        if not moment or not (moment.hour or moment.minute or moment.second):
            return "no_time", []
        group = self.index.get(normalized(item.get("线上账号来源")))
        if not group:
            return "no_account", []
        windows = [(h, key) for a,b,h,key in group if a <= moment < b]
        return "", windows

    def locate(self, item, personnel=None):
        reason, windows = self.windows(item)
        if reason:
            return reason, None
        host = normalized(item.get("主播归属"))
        if not host:
            return "no_host", None
        if not windows:
            return "out_of_slot", None
        if len(windows) != 1:
            return "ambiguous", None
        if personnel is not None:
            host = personnel.resolve(item["主播归属"], *windows[0])
        if windows[0][0] != host:
            return "conflict", None
        return "match", windows[0][1]


def age_group(value):
    m = re.fullmatch(r"([1-9]\d{0,2})(?:\.0+)?\s*岁?", normalized(value))
    if not m or int(m[1]) > 120:
        return "未识别"
    age = int(m[1])
    for limit, name in [(50, "50岁以下"), (60,"50–59岁"), (70,"60–69岁"), (80,"70–79岁")]:
        if age < limit:
            return name
    return "80岁及以上"


def region(value):
    area = normalized(value)
    if FOCUS_REGION and normalized(FOCUS_REGION) in area:
        return "focus"
    if not area or re.search("未知|未识别|未查询|不详|无归属|暂无|待定|不明|保密|其他地区不明", area):
        return "unknown_region"
    if re.search("北京|天津|河北|山西|内蒙古|辽宁|吉林|黑龙江|上海|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|广东|广西|海南|重庆|四川|贵州|云南|西藏|陕西|甘肃|青海|宁夏|新疆|台湾|香港|澳门|其他地区|外地", area):
        return "other"
    return "unknown_region"


FOLLOWUPS = ("首追","二追","三追","四追","五追","六追")
# 原文永远不作为结果中的键或值。没有命中时不补写意图，不串起个人的跟进轨迹。
THEMES = {
    "费用与包含项目": r"价格|费用|价位|报价|多少钱|怎么收费|包[含吃住]|月租|预算|押金|优惠|太贵|收费标准",
    "房型与居住条件": r"房型|房间|几居|几室|独卫|套房|单间|楼层|电梯|朝向|公寓|床位|暖气|供暖",
    "餐饮与日常服务": r"餐食|食堂|伙食|三餐|做饭|饮食|吃饭|洗衣|保洁|生活服务",
    "交通与接送": r"交通|接送|班车|大巴|高铁|火车|车程|车站|怎么去|发车|自驾|接站",
    "位置与周边": r"位置|地址|周边|配套|距海|离海|海边|离[哪市]|超市|景点",
    "时间与居住周期": r"什么时候|几月份?|哪天|住多久|住几天|住几个月|短住|长住|过冬|避暑|入住时间|入住日期",
    "价格顾虑": r"太贵|有点贵|价格偏高|价格高了|超出预算|超预算|接受不了.{0,3}(?:价格|价位)|嫌贵|负担不起",
    "出行顾虑": r"路途远|太远|路程长|路上时间长|交通不便|出行不便|不方便出行|不方便过去",
    "需与家人商量": r"(?:问|商量|跟|和|等).{0,4}(?:孩子|家人|子女|老伴|儿子|女儿).{0,5}(?:意见|商量|决定|沟通|确认|回复)|先问(?:孩子|家人|老伴)|回家商量",
    "明确暂不考虑": r"不感兴趣|没[有啥]?意向|暂无意向|无意向|不考虑|不想了解|没兴趣|没有兴趣|不打算来|暂不考虑",
    "明确表达兴趣": r"(?<![没不无未否])(?:有意向|感兴趣|有兴趣|想详细了解|打算去看看|想去看|想去体验|想来体验|想去考察|想来考察)",
    "主动索取资料": r"(?:想要|要求|索要|让发|请发|要发|要看|要个).{0,5}(?:资料|视频|图片|照片|价目表|介绍|房型图)",
    "未接通或无法联系": r"未接通|没接通|无人接听|未接听|无人接|挂断|联系不上|无法接通|打不通|关机|停机|空号",
}


def note_themes(text):
    return {topic for topic, pattern in THEMES.items() if re.search(pattern,text)}


def _value_counts(counts):
    """整场与分时采用相同口径。仅已判有效的线索计分。"""
    values = {k:counts[k] for k in ("gross","yes","no","pending","focus","other","unknown_region")}
    values["weighted"] = counts["yes"]
    return values


class LeadTally:
    """按飞书记录计数。调用方处理分页重复 ID，这里不按客户或电话去重。"""
    def __init__(self, sessions, cards=LIVE_CARDS, accounts=()):
        self.index = SessionIndex(sessions, accounts)
        self.cards = cards
        self.audit = Counter()
        self.totals = defaultdict(Counter)
        self.windows = defaultdict(lambda: defaultdict(Counter))
        self.call_minutes = defaultdict(Counter)
        self.ages = defaultdict(Counter)
        self.followups = defaultdict(Counter)
        self.topics = defaultdict(Counter)

    def add(self, row, *, empty_time_reason=None, personnel=None):
        self.audit["rows"] += 1
        card = live_card(row.get("卡号"), self.cards)
        if card is None:
            self.audit["excluded"] += 1
            if not normalized(row.get("卡号")):
                self.audit["no_card"] += 1
            return
        self.audit["live"] += 1
        self.audit[f"card_{self.cards.index(card)+1}"] += 1
        reason, key = self.index.locate(row, personnel)
        self.audit[reason] += 1
        if reason == "no_time":
            self.audit[empty_time_reason or time_reason(row.get("进电时间"))] += 1
        if reason != "match" or not key:
            return
        counts = self.totals[key]
        verdict = normalized(row.get("有效"))
        # 分钟只保留进电条数，供本机回看前文。有效与地域价值只按 15 分钟及整场汇总。
        delta = incoming(row.get("进电时间")) - self.index.starts[key]
        elapsed = int(delta.total_seconds())
        self.call_minutes[key][elapsed // 60] += 1
        bucket = self.windows[key][elapsed // WINDOW_SECONDS]
        status = {"是":"yes", "否":"no"}.get(verdict, "pending")
        area = region(row.get("手机号归属地")) if status == "yes" else None
        for total in (counts, bucket):
            total["gross"] += 1
            total[status] += 1
            if area:
                total[area] += 1
        if "重复判定" in row:
            tag = normalized(row["重复判定"])
            if tag in ("重复","是","重复客户"):
                counts["repeated"] += 1
            elif tag not in ("不重复","否","未重复","非重复"):
                counts["unknown_repeat"] += 1
            counts["repeat_field"] += 1
        if "年龄" in row:
            self.ages[key][age_group(row["年龄"])] += 1
        topics = set()
        recorded = False
        for field in FOLLOWUPS:
            if field not in row:
                continue
            note = plain(row[field])
            filled = bool(note and note not in ("-","—","暂无","无","未跟进","/"))
            self.followups[key][field] += int(filled)
            if filled:
                recorded = True
                topics.update(note_themes(note))
        if recorded:
            counts["with_notes"] += 1
            self.topics[key].update(topics)

    def summary(self, key):
        c = self.totals.get(key)
        if not c:
            return None
        stats = _value_counts(c)
        stats["windows"] = {i: {k:b[k] for k in ("gross","yes","pending")}
                            for i,b in self.windows[key].items()}
        # 仅本机复盘使用，不写入基础时间轴或对外汇总文案。
        stats["value_windows"] = {i:_value_counts(b) for i,b in sorted(self.windows[key].items())}
        stats["call_minutes"] = dict(sorted(self.call_minutes[key].items()))
        if c["repeat_field"]:
            stats.update(repeated=c["repeated"], unknown_repeat=c["unknown_repeat"])
        if key in self.ages:
            stats["ages"] = dict(self.ages[key])
        if key in self.followups:
            stats.update(followups=dict(self.followups[key]),with_notes=c["with_notes"],
                         themes={k:self.topics[key][k] for k in THEMES if self.topics[key][k]})
        return stats


def summary_lines(s):
    """同时供本机核对、复盘正文和模型参考，只拼接固定标签及程序计算的数值。"""
    lines = [f"已匹配毛线索 {s['gross']} 条 · 已判有效 {s['yes']} 条 · 已判无效 {s['no']} 条 · 待判定 {s['pending']} 条",
             f"每条有效线索计 1 分，当前 {s['weighted']} 分。"]
    if FOCUS_REGION:
        lines.append(f"已判有效中，关注地区 {s['focus']} 条，其他地区 {s['other']} 条，归属地待核实 {s['unknown_region']} 条。")
    if s["pending"]:
        lines.append("待判定不计入无效。请在更新后再评估转化。")
    if "repeated" in s:
        lines.append(f"标记重复 {s['repeated']} 条，标记待核实 {s['unknown_repeat']} 条。重复进电照常计入。")
    if s.get("ages"):
        lines.append("进电年龄分布 · " + " · ".join(f"{k} {n} 条" for k,n in sorted(s["ages"].items())))
    if s.get("followups"):
        lines.append(f"有跟进记录 {s['with_notes']} 条 · " + " · ".join(f"{k} {n}" for k,n in s["followups"].items()))
        if s["themes"]:
            lines.append("跟进主题（本机关键词统计，同条进电同一主题只计一次） · " +
                         " · ".join(f"{k} {n} 条" for k,n in s["themes"].items()))
        else:
            lines.append("未提取到可汇总的跟进主题。")
    return "\n".join(lines)
