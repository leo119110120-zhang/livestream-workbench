"""把流量转折、进电分布和同时段的原话放到同一份复盘里。"""

import re
from collections import Counter

from .fields import clock, duration_seconds
from .lead_rules import WINDOW_SECONDS
from .review_lag import lag_summary
from .review_coach import coach_frames, spoken_example
from .review_teaching import teaching_frames
from .materials import content
from .transcripts import CUE, seconds, hms


# 只索引可能的咨询动作。命中不表示已经讲清楚，更不是某句促成了一通电话。
GUIDE = re.compile(r"截[个下张]?图|找.{0,3}管家|联系.{0,4}管家|问.{0,2}管家|给.{0,3}管家打|打电话|拨打|报个?名|红色.{0,7}数字|贴片")
ASK = re.compile(r"评论区|打个|公屏|打出来|想.{0,6}来|几个人|几位|多久|住多长|哪个城市|几月|几天|多少钱|怎么|有没有|为什么|为啥|是不是|没听清")
PRODUCT = re.compile(r"住|套房|房型|房间|价格|费用|三餐|吃什么|接站|高铁|月租|活动|包含|合适|不方便")
# 逐字稿中的称呼只作语境，不将疑似昵称选为报告引文。
ADDRESS = re.compile(r"[\u4e00-\u9fff]{2,6}(?:姐姐|哥哥|阿姨|老师)(?:啊|是|吧|呀|好|您|你|想|$)|欢迎.{1,12}来到咱|[0-9]{7,}")


def _wall(t):
    return ("次日" if t >= 86400 else "") + hms(t % 86400)


def _event_time(label):
    # 报表时间是北京时间的时和分，和字幕的分秒写法不同。
    return seconds(clock(label.removeprefix("次日"))) + 86400 * label.startswith("次日")


def _utterances(text, offset, start, length):
    marks = list(CUE.finditer(text))
    for j, mark in enumerate(marks):
        stamp = seconds(mark["start"])
        at = stamp + offset
        if not 0 <= at < length:
            continue
        end = marks[j+1].start() if j+1 < len(marks) else len(text)
        words = re.sub(r"\n\s*\d+\s*$", "", text[mark.end():end])
        words = " ".join(words.split())[:100]
        if len(words) < 3 or ADDRESS.search(words):
            continue
        yield at, dict(id=j+1, time=_wall(start+at), text=words)


def _nearby(lines, event, start):
    """分层选句，防止长稿汇总丢掉正好在转折前后的内容。"""
    moment = event["time"]
    anchor = _event_time(moment) - start
    span = event["span"]
    before = 30 if span == 15 else 3
    after = 10 if event["kind"] == "进房突增" else span
    lo, hi = anchor - before*60, anchor + after*60
    # 每个自然分钟优先收录一个产品信息、一个咨询动作和一个问题，保留不同分钟的上下文。
    candidates = {}
    for t, item in lines:
        if not lo <= t < hi:
            continue
        s = item["text"]
        role = "引导" if GUIDE.search(s) else "提问" if ASK.search(s) else "讲解"
        if len(s) < 6 and role == "讲解":
            continue
        score = min(len(s), 22) + 10*bool(PRODUCT.search(s)) + 6*bool(ASK.search(s))
        concerns = re.findall(r"为啥|为什么|几个人|您是想|没听清|报个名|住多长|怎么收|接不接|太贵|月份人数|哪个城市|住多久|多少钱",s)
        score += min(2,len(set(concerns)))*25
        if re.search(r"价格.{0,6}(?:不说|贵|多少)|(?:嫌|太)贵|一[个]?月.{0,6}[千百]|住半年|不明白怎么|[几多]少钱", s):
            score += 25
        if event["kind"] == "评论集中" and role == "提问":
            score += 25
        if span == 15 and role == "引导":
            score += 20
        key = ((t-anchor)//60, role)
        if key not in candidates or candidates[key][0] < score:
            candidates[key] = score, item
    chosen, per_minute = [], Counter()
    for (m, _), (_, item) in sorted(candidates.items(), key=lambda kv:-kv[1][0]):
        # 较早的几轮按 3 分钟抽一句引导和一句讲解，限制长稿的上下文开销。
        key = (m//3, GUIDE.search(item["text"]) is not None) if m < -5 else m
        if per_minute[key] < (1 if m < -5 else 3):
            chosen.append(item)
            per_minute[key] += 1
    return sorted(chosen, key=lambda x:x["id"])


def _tops(bands, key):
    high = max((b.get(key) or 0 for b in bands), default=0)
    return [b for b in bands if b.get(key)==high] if high else []


def _periods(rows):
    return "、".join(b["time"] for b in rows[:3]) + (f"等 {len(rows)} 段" if len(rows)>3 else "")


def _lead_events(brief, counts, lines):
    bands = brief["bands"]
    if not counts or not bands or "gross" not in bands[0]:
        return []
    values = counts.get("value_windows", {})
    weighted = (counts.get("weighted") is not None and
                all(values.get(b["index"], {}).get("yes",0)==b["yes"] for b in bands) and
                all(w.get("weighted") is not None for w in values.values()) and
                sum(w["weighted"] for w in values.values()) == counts["weighted"])
    if weighted:
        for b in bands:
            b["points"] = values.get(b["index"], {}).get("weighted",0)
    yes = _tops(bands, "yes")
    best = _tops(bands, "points") if weighted else []
    calls = _tops(bands, "gross")
    detail = [f"来电 {counts['gross']} 条，已判有效 {counts['yes']} 条，待判 {counts['pending']} 条。"]
    if yes:
        detail.append("已判有效最多的是 " + _periods(yes) + f"（每段 {yes[0]['yes']} 条）。")
    if best:
        detail.append(("上述时段" if best == yes else _periods(best)) +
                      f"有效线索得分最高，每段 {best[0]['points']} 分。整场 {counts['weighted']} 分。"
                      "每条有效线索计 1 分。")
    elif yes:
        detail.append("缺完整的分时折分依据，仅比较已判有效条数。")
    if not yes:
        detail.append("目前没有已判有效的来电，不能把进电最多当作质量最高。")
    if counts["pending"]:
        detail.append("待判结果可能改变排序，暂不计算最终有效率。")
    step = brief.get("export_data",{}).get("trend",{}).get("minutes")
    full = [b for b in bands if step and b.get("traffic",{}).get("samples",0)*step == 15
            and b["traffic"].get("online") is not None and "online_n" not in b["traffic"]]
    if full:
        busy = max(full,key=lambda b:b["traffic"]["online"])
        if busy not in yes and busy["traffic"]["online"] > 0:
            detail.append(f"完整时段中 {busy['time']} 在线均值最高（{busy['traffic']['online']:g} 人），"
                          f"匹配 {busy['gross']} 条来电，已判有效 {busy['yes']} 条，待判 {busy['pending']} 条。")
    brief["lag"] = lag_summary(counts, lines, duration_seconds(brief["session"]["duration"]), brief.get("continuous"))
    brief["lead_readout"] = "".join(detail)
    # 最多挑两个窗口，保留有效数与折分排序不同的情况。并列时其余在 readout 中说明。
    selected = list(dict.fromkeys(b["index"] for b in (best[:1]+yes+best or calls)))[:2]
    events = []
    for i in selected:
        b = bands[i]
        value = f"，已判有效折算 {b['points']} 分" if weighted else ""
        online = b.get("traffic",{}).get("online")
        sample = f"，在线均值 {online:g}" if online is not None else ""
        events.append(dict(time=b["time"].split("–")[0],minute=i*WINDOW_SECONDS//60,span=15,
            kind="有效来电" if yes else "来电集中" if b["gross"]>1 else "来电待核对",
            facts=f"{b['time']} 来电 {b['gross']} 条，已判有效 {b['yes']} 条，待判 {b['pending']} 条{value}{sample}。",
            judgement="从此前一到两轮的展示和咨询提示看起。进电时间晚于观看的情况很常见，同段内先后未知。"))
    return events


def prepare_moments(brief, counts):
    session = brief.get("session",{})
    events = brief.pop("_events", [])
    series = brief.pop("_coach_samples", [])
    bands = brief["bands"]
    if not bands:
        return
    start = seconds(clock(session["start"]))
    length = duration_seconds(session["duration"])
    offset = brief.get("alignment_offset")
    lines = list(_utterances(brief["text"], offset, start, length)) if offset is not None else []
    leads = _lead_events(brief, counts, lines)
    trend = brief.get("export_data",{}).get("trend",{})
    peak = trend.get("online_peak")
    if peak and peak["value"] > 0:
        t = peak["time"]
        minute = (_event_time(t)-start)//60
        i = minute*60//WINDOW_SECONDS
        if i < len(bands):
            b = bands[i]
            facts = f"{t} 在线快照最高 {peak['value']} 人"
            if trend.get("after10"):
                facts += f"，10 分钟后 {trend['after10']['value']} 人"
            if "gross" in b:
                facts += f"。{b['time']} 来电 {b['gross']} 条，已判有效 {b['yes']} 条，待判 {b['pending']} 条"
            events.append(dict(time=t,minute=minute,span=5,kind="高峰承接",facts=facts+"。",
                judgement="回看新观众进房后有没有立刻能看懂的展示和能接话的问题。两次在线快照不代表同一批人的留存。"))
    # 分时评论只有标签时，准确说明覆盖，不把缺失条目补零。
    stats = brief.get("export_data",{}).get("discussion",{})
    total = session.get("metrics",{}).get("评论次数")
    if stats and total is not None and stats["timed"] != total:
        brief["comment_scope"] = f"平台共 {total} 次评论，仅 {stats['timed']} 条有可用时间，分时只看可定位部分。"
    if lines:
        lessons = teaching_frames(lines, start, length, series, trend.get("minutes",1))
        if lessons:
            brief["teaching_frames"] = lessons
        frames = coach_frames(events, lines, start, length, series, trend.get("minutes",1))
        if frames:
            brief["coach_frames"] = frames
    if not events and not leads:
        return
    # 给关键类型优先留位置，重复波峰只留时间相隔足够远的第二处。
    groups = {}
    for event in events:
        groups.setdefault(event["kind"], []).append(event)
    priority = [group[0] for group in groups.values()] + leads + [e for group in groups.values() for e in group[1:]]
    picked = sorted(priority[:8], key=lambda e:e["minute"])
    for i, event in enumerate(picked,1):
        event["id"] = i
        event["cues"] = _nearby(lines,event,start)
    brief["moments"] = picked


def _safe(item, key, limit=250):
    value = item.get(key)
    if not isinstance(value,str):
        return ""
    return " ".join(content(value[:limit],limit,"关键时刻",optional=True).split())


def moment_blocks(brief, result):
    """时点、事实、引文由本地索引给出。模型只能从该事件提供的句子中选。"""
    rows = result.get("diagnoses")
    answers = {r["event"]:r for r in rows if isinstance(r,dict) and type(r.get("event")) is int} if isinstance(rows,list) else {}
    out = []
    if brief.get("moments"):
        out += ["## 关键时刻"]
        if brief.get("comment_scope"):
            out.append(brief["comment_scope"])
        for event in brief["moments"]:
            answer = answers.get(event["id"], {})
            target = answer.get("cue")
            cue = next((x for x in event["cues"] if type(target) is int and x["id"]==target), None)
            title = _safe(answer,"title",15) if cue else ""
            out += [f"### {event['time']} · {title or event['kind']}", "数据变化　"+event["facts"]]
            if cue:
                out.append(f"> 主播 {cue['time']}　{cue['text']}")
            else:
                out.append("这段缺少可核对的主播引文，暂不归因于话术。")
            if event["kind"] in ("高峰承接","有效来电","来电集中","来电待核对") and not (cue and GUIDE.search(cue["text"])):
                # 来电按 15 分钟分段，优先选窗口前已出现的引导，绝不把段内任一句标成来电前。
                guides = [x for x in event["cues"] if GUIDE.search(x["text"])]
                if guides:
                    anchor = _event_time(event["time"])
                    prior = [x for x in guides if _event_time(x["time"])<anchor]
                    guide = prior[-1] if prior and event["span"]==15 else min(guides,key=lambda x:abs(_event_time(x["time"])-anchor))
                    out.append(f"> 咨询提示 {guide['time']}　{guide['text']}")
            judgement = _safe(answer,"reading") if cue else ""
            out.append("运营判断　"+(judgement or event["judgement"]))
            if cue:
                for key, label in (("alternative","另一种解释"),("rewrite","下次这样说")):
                    value = _safe(answer,key)
                    if key == "rewrite":
                        value = spoken_example(value)
                    if value:
                        out.append(label+"　"+value)
    if brief.get("lag"):
        out += ["## 来电前讲了什么", brief["lag"]]
    if brief.get("lead_readout"):
        out += ["## 来电质量", brief["lead_readout"]]
        insight = _safe(result,"quality_insight",500)
        if insight:
            out.append(insight)
    return out
