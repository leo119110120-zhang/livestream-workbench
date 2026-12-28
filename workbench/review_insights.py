"""按本场时钟联看原稿、截图及匿名进电。所有比率在本机计算。"""
import re
from collections import Counter, defaultdict

from .fields import Stop, clock, duration_seconds
from .lead_rules import WINDOW_SECONDS
from .materials import content
from .transcripts import TAIL_TOLERANCE_SECONDS, cues, hms, seconds, timeline

# 只定位关键词，不根据关键词认定主播已回答、报价准确或促成进电。
TOPICS = {
    "咨询引导": r"贴片|屏幕上|打电话|拨打|打过来|联系我们|联系管家|咨询管家|留下电话",
    "费用": r"多少钱|价格|费用|收费|报价|包吃包住|[0-9一二三四五六七八九十百千]+[元块]",
    "房型": r"房型|几居|房间|单间|套房|独卫|电梯",
    "吃住服务": r"三餐|餐厅|食堂|伙食|保洁|吃饭|洗衣",
    "交通": r"接送|班车|发车|接站|大巴|高铁",
    "位置": r"地址|位置|距海|离海|周边",
    "互动": r"评论区|公屏|扣个|打个[一1]|有问题",
}
TRENDS = ("上升", "回落", "平稳", "高位", "低位", "波动", "看不清")
CHARTS = ("登记大屏", "数据大屏", "渠道流量")


def _wall(s):
    label = hms(s % 86400)
    return ("次日" if s >= 86400 else "") + (label[:5] if not s % 60 else label)


def band_label(start, index, length):
    lo = index * WINDOW_SECONDS
    return _wall(start+lo)+"–"+_wall(start+min(length,lo+WINDOW_SECONDS))


def _coverage(marks, length, offset, cut, notes, start):
    """连续时间戳之间估计可定位跨度。长空档不参与，单个时间点不外推时长。"""
    if notes:
        return "场次说明只能核对记录的内容，不能还原主播原话。", False, []
    tag = "已标记删减稿。" if cut else ""
    if not marks:
        return tag + "没有可定位的时间戳，只分析已提供的文字。", False, []
    if any(a > b for _, a, b in marks) or any(x[1] > y[1] for x,y in zip(marks,marks[1:])):
        return tag + "计时有倒退或重置，无法对应直播时段。", False, []
    if not length:
        return tag + "缺实播时长，无法核对整场覆盖范围。", False, []
    if offset is None:
        return tag + "请确认字幕起点。暂时只分析原文，不能和进电、曲线对齐。", False, []
    overrun = max(b for _, _, b in marks) + offset - length
    if overrun > TAIL_TOLERANCE_SECONDS or marks[0][1] + offset >= length:
        return tag + "时间戳超出实播范围，请核对计时起点。", False, []
    if overrun > 0:
        tag += f"字幕末尾多 {overrun} 秒，在 {TAIL_TOLERANCE_SECONDS} 秒容差内，只对齐到下播。"
    ranges = []
    for _, a, b in marks:
        a, b = a + offset, b + offset
        # 只截断跨下播点的字幕区间。完整落在下播后的话不归给最后一分钟。
        if a > length:
            break
        if not ranges or a - ranges[-1][1] >= 300:
            ranges.append([a, min(b, length)])
        else:
            ranges[-1][1] = min(max(ranges[-1][1], b), length)
    first, last = ranges[0][0], ranges[-1][1]
    span = sum(b-a for a,b in ranges)
    partial = cut or first > 60 or last+60 < length or len(ranges) > 1 or not span
    scope = "仅评价有原文的片段。" if partial else "时间戳基本贯穿实播，仍可能有删句。"
    message = f"{tag}{scope}可定位跨度约 {span/length:.1%}，不代表发言占比。"
    if start is not None:
        message += f"首末时间 {_wall(start+first)}–{_wall(start+last)}。"
    if first > 60:
        message += f"开头 {hms(first)} 缺少时间戳。"
    if len(ranges)>1:
        message += f"中间 {len(ranges)-1} 处间隔达 5 分钟，已从跨度中扣除。"
    if last+60 < length:
        message += f"尾段 {hms(length-last)} 没有原文可定位。"
    return message, not partial, ranges


def _topics(text, marks, offset, length):
    labels, first, anchors = defaultdict(Counter), {}, Counter()
    for j,(pos,stamp,_) in enumerate(marks):
        at = stamp + offset
        if at >= length:
            break
        i = at // WINDOW_SECONDS
        anchors[i] += 1
        line = text[pos:marks[j+1][0] if j+1 < len(marks) else len(text)]
        for label, pattern in TOPICS.items():
            if re.search(pattern, line):
                labels[i][label] += 1
                first.setdefault((i,label), stamp)
    return {i: "、".join(f"{label} {hms(first[i,label])}" for label,_ in labels[i].most_common(2))
            for i in anchors}


def align(brief, data, text, counts=None):
    session = brief.get("session", {})
    notes = brief["source_type"] == "notes"
    zero = None if notes else data.get("offset")
    if zero and (not isinstance(zero,str) or not re.fullmatch(r"[0-9]{1,2}:[0-5][0-9]:[0-5][0-9]",zero)):
        raise Stop("请用 时:分:秒 填写字幕零点相对开播的时间。")
    offset = seconds(zero) if zero else None
    duration = session.get("duration","")
    try:
        length = duration_seconds(duration)
    except Stop:
        length = 0
    start = seconds(clock(session["start"])) if session.get("start") else None
    marks = [] if notes else cues(text)
    scope, continuous, ranges = _coverage(marks,length,offset,data.get("edited") is True,notes,start)
    # 有局部可定位的原稿即可核对该段，不能据此假设删减稿覆盖整场。
    brief["alignment_offset"] = offset if ranges and start is not None else None
    brief["scope"] = scope
    brief["coverage"] = scope if notes else scope + "\n" + timeline(text, duration, offset)
    brief["bands"] = []
    if not length or start is None:
        return continuous
    buckets = (counts or {}).get("windows")
    if buckets and (max(buckets)*WINDOW_SECONDS >= length or
                    any(sum(x[k] for x in buckets.values()) != counts[k] for k in ("gross","yes","pending"))):
        # 登记回执的精确时长和飞书时长可能不同，不能让末段进电悄悄消失。
        buckets = None
    topics = _topics(text,marks,offset,length) if ranges else {}
    discussion = brief.get("export_data",{}).get("discussion",{})
    comments = {x["index"]:x for x in discussion.get("windows",())}
    trend = brief.get("export_data",{}).get("trend",{})
    intervals = {x["index"]:x for x in trend.get("windows",())}
    for i,lo in enumerate(range(0,length,WINDOW_SECONDS)):
        hi = min(length,lo+WINDOW_SECONDS)
        overlap = sum(max(0,min(b,hi)-max(a,lo)) for a,b in ranges)
        if not ranges:
            anchor = "无逐字稿" if notes or not text else "无法对齐"
        elif i not in topics and not overlap:
            anchor = "缺原文"
        else:
            anchor = "有时间戳" if overlap >= (hi-lo)*.95 else "部分原文"
            if topics.get(i):
                anchor += " · " + topics[i]
        row = dict(index=i, time=band_label(start,i,length), script=anchor)
        if i in intervals:
            row["traffic"] = {k:v for k,v in intervals[i].items() if k not in ("index","comments")}
            if not discussion and "comments" in intervals[i]:
                row["comment_count"] = intervals[i]["comments"]
                row["comment_topics"] = {}
        if i in comments:
            row.update(comment_count=comments[i]["count"], comment_topics=comments[i]["topics"])
        if buckets is not None:
            row.update(buckets.get(i,dict(gross=0,yes=0,pending=0)))
        brief["bands"].append(row)
    return continuous


def quality(counts, views):
    yes, weight = counts["yes"], counts["weighted"]
    lines = []
    if yes and counts.get("focus"):
        lines.append(f"关注地区占已判有效的 {counts['focus']/yes:.1%}。归属地按手机号统计。")
    if views and views > 0:
        line = f"每千场观目前有 {1000*counts['gross']/views:.2f} 条进电、{1000*yes/views:.2f} 条已判有效"
        lines.append(line + (f"，折算 {1000*weight/views:.2f} 分。" if weight is not None else "。"))
    if counts["pending"]:
        lines.append(f"仍有 {counts['pending']} 条待判，以上为当前进度，判定完成后再比较。")
    ages = counts.get("ages",{})
    known = sum(ages.values()) - ages.get("未识别",0)
    if known:
        older = ages.get("70–79岁",0) + ages.get("80岁及以上",0)
        lines.append(f"年龄可识别的 {known} 条进电中，70 岁及以上 {older} 条（{older/known:.1%}）。"
                     "按来电记录统计，和平台观众画像分开看。")
    return "\n".join(lines)


def _line(item, key, limit=500):
    value = item.get(key) if isinstance(item,dict) else None
    if not isinstance(value,str):
        return ""
    return " ".join(content(value,limit,"专项分析",optional=True).split())


def _directions(brief, result):
    trends = {}
    allowed = set(brief["image_labels"]).intersection(CHARTS)
    rows = result.get("traffic", [])
    if not allowed or not isinstance(rows,list):
        return trends
    for item in rows:
        if not isinstance(item,dict) or item.get("source") not in tuple(allowed):
            continue
        index = item.get("index")
        if type(index) is not int or not 0 <= index < len(brief["bands"]):
            continue
        if item.get("time") != brief["bands"][index]["time"]:
            continue
        for key, label in (("online","在线"), ("entry","进房")):
            direction = item.get(key)
            if direction in TRENDS[:-1]:
                trends.setdefault(index,{})[label] = direction
    return {i:"、".join(k+v for k,v in row.items()) for i,row in trends.items()}


def time_blocks(brief, result):
    bands = brief["bands"]
    if not bands:
        return []
    trend = brief.get("export_data",{}).get("trend")
    directions = {} if trend else _directions(brief,result)
    have_calls = "gross" in bands[0]
    most = max(b.get("comment_count",0) for b in bands)
    if not (trend or directions or have_calls or most or any(" · " in b["script"] for b in bands)):
        return []
    lead = []
    if trend:
        peaks = [f"{p['time']} {name} {p['value']} 人" for key,name in
                 (("entry_peak","进房最高"),("online_peak","在线最高"),("after10","在线"))
                 if (p:=trend.get(key))]
        if peaks:
            lead.append("分时明细中，"+"，".join(peaks)+"。")
    if have_calls:
        top = sorted((b for b in bands if b["gross"]),key=lambda b:(-b["gross"],-b["yes"]))
        if top:
            peak = top[0]["gross"]
            focus = [b for b in top if b["gross"]==peak]
            label = "、".join(b["time"] for b in focus[:3])
            if len(focus)>3:
                label += f" 等 {len(focus)} 个时段"
            if brief.get("lead_readout"):
                lead.append("来电按首次进电时间分组，可能晚于观看和咨询引导。同段不能确定先后。")
            else:
                lead.append(f"优先回看 {label}，{'每段' if len(focus)>1 else ''}匹配 {peak} 条进电。来电可能滞后，建议从前一段看起。")
            missing = sum(b["gross"] for b in bands if b["script"] in ("缺原文","无法对齐","无逐字稿"))
            if missing:
                lead.append(f"{missing}/{sum(b['gross'] for b in bands)} 条进电落在没有可对齐原文的时段，无法判断对应话术。")
    else:
        lead.append("本次没有可分时的公司进电数据，整场汇总无法分配到具体时段。")
    if most:
        peaks = [b["time"] for b in bands if b.get("comment_count")==most]
        times = "、".join(peaks[:3]) + (f" 等 {len(peaks)} 个时段" if len(peaks)>3 else "")
        lead.append(f"报表中可定位的评论在 {times} 最多，{'每段' if len(peaks)>1 else ''}共 {most} 条。")
    detail = "曲线取自本场截图，只标能辨认的走势。" if directions else "缺少可辨认的分时曲线。"
    if trend:
        step = trend["minutes"]
        detail = (f"使用 {trend['used']} 个完整的 {step} 分钟采样。在线为快照均值，进房和离开为每个采样区间的均值，"
                  "同一观众可能跨区间重复出现。")
    detail += "按开播后每 15 分钟汇总，末段按实际时长。同期变化不能证明因果。关键词后是原稿定位。横线表示缺少依据，进电列的 0 表示该段未匹配到来电。"
    heading = "分时均值及评论" if trend else ("曲线及评论" if most else "曲线")
    rows = [f"| 直播时段 | {heading} | 进电 | 有效 | 待判 | 原稿关键词 |", "|---|---|---:|---:|---:|---|"]
    for b in bands:
        signals = [directions.get(b["index"])]
        if "traffic" in b:
            sample = b["traffic"]
            signals.extend(f"{name} {sample[key]:g}" for key,name in
                           (("online","在线"),("entry","进房"),("leave","离开")) if key in sample)
        if "comment_count" in b:
            signals.extend([f"评论 {b['comment_count']} 条","、".join(list(b["comment_topics"])[:2])])
        if b.get("points"):
            signals.append(f"有效折算 {b['points']} 分")
        values = [b["time"], " · ".join(filter(None,signals)) or "—",
                  *(str(b.get(k,"—")) for k in ("gross","yes","pending")),b["script"]]
        rows.append("| " + " | ".join(values) + " |")
    return ["## 重点回看", "\n".join(lead), "## 分时对照", "\n".join(rows), detail]


def archive_blocks(brief, markdown):
    """旧卡只有原稿首末时间，保守标出范围外时段。补充视图不写入旧卡。"""
    if not brief["bands"] or "gross" not in brief["bands"][0]:
        return ""
    bands = [dict(b,script="无原稿定位") for b in brief["bands"]]
    note = "取自最新同步，仅在本页核对，不改旧卡，也不加入助手对话。"
    saved = re.search(r"(?m)^时间戳 (\d{2}:\d{2}:\d{2}) 至 (\d{2}:\d{2}:\d{2})（[^\n]*?"
                      r"零点对应开播后 (\d{2}:\d{2}:\d{2})。",markdown)
    if saved and not any(x in saved[0] for x in ("倒退","超过","无法对齐")):
        a,b,offset = map(seconds,saved.groups())
        first, last = a+offset, b+offset
        length = duration_seconds(brief["session"]["duration"])
        if 0 <= first < length and first < last <= length + TAIL_TOLERANCE_SECONDS:
            last = min(last, length)
            for i,row in enumerate(bands):
                row["script"] = ("原稿范围内" if first < (i+1)*WINDOW_SECONDS and last >= i*WINDOW_SECONDS else "缺原文")
            start = seconds(clock(brief["session"]["start"]))
            note += f"\n旧稿首末时间 {_wall(start+first)}–{_wall(start+last)}，跨度上限 {(last-first)/length:.1%}。范围内可能仍有删减。"
            if last+60 < length:
                note += f"尾段 {hms(length-last)} 无法核对口播。"
    return "\n\n".join(["## 旧场次核对",note,
                         *time_blocks({"bands":bands,"image_labels":[],"export_data":brief.get("export_data",{})},{}),
                         "## 客户质量与地域价值",brief["quality"],brief["company_leads"]])


def _number(item, key):
    raw = _line(item,key)
    if re.fullmatch(r"(?:[0-9]{1,10}|[0-9]{1,3}(?:[,，][0-9]{3}){1,3})",raw):
        return int(raw.replace(",","").replace("，",""))


def video_blocks(brief, result):
    detail = brief.get("export_data",{}).get("videos")
    if detail:
        lines = ["## 短视频专项",f"明细中 {detail['rows']} 条视频，{detail['active']} 条有引流，合计 {detail['visits']} 人次。"]
        if not detail["top"]:
            return lines+["本份明细未记录到引流人次。"]
        for i,video in enumerate(detail["top"],1):
            title = video["title"].split("＃")[0].strip() or video["title"]
            line = f"{i}. {title}　{video['date']}　引流 {video['visits']} 人次，占 {video['share']}"
            if video["exposure"] is not None:
                line += f"，曝光 {video['exposure']} 人次"
            if video["rate"]:
                line += f"，引流人次与曝光人次之比 {video['rate']}"
            lines.append(line)
        lines.append("占比的分母为本份短视频明细的总引流人次。无法据此确定去重人数、全场渠道占比或来电来源。")
        for key,label in (("angle","值得复用的切入点"),("handoff","进房后怎么接"),("shoot","下一条怎么拍"),("verify","拍完看什么")):
            value = _line(result.get("video"),key)
            if value:
                lines.append(label+"　"+value)
        return lines
    if "引流短视频" not in brief["image_labels"]:
        imported = brief.get("export_data",{}).get("added",{})
        numbers = [f"{k} {imported[k]}" for k in ("引流短视频数","短视频引流人数","短视频引流人次","渠道占比_短视频","渠道占比_引流短视频")
                   if k in imported]
        if numbers:
            return ["## 短视频专项", "视频号报表　" + " · ".join(numbers),
                    "暂时只有渠道汇总。需有单条视频的标题和同口径引流数据，才能判断哪条值得复拍。"]
        return ["## 短视频专项","未附引流短视频截图。可补上本场视频排行、引流量和标题，再判断哪条值得复拍。"]
    video = result.get("video")
    if not isinstance(video,dict):
        video = {}
    lines = []
    title = _line(video,"title")
    if title:
        lines.append("重点视频　" + title)
    count, total = _number(video,"count"), _number(video,"total")
    unit, base = video.get("unit"), video.get("total_unit")
    if count is not None and unit in ("人次","次","人"):
        lines.append(f"单条引流 {count:,} {unit}")
    if total is not None and base in ("人次","次","人"):
        lines.append(f"短视频渠道引流 {total:,} {base}")
    if (title and count is not None and total and count <= total and unit == base and unit in ("人次","次")
            and video.get("comparable") is True):
        share = count/total
        lines.append(f"该条占本场短视频渠道引流的 {share:.2%}。分母只含短视频渠道，无法据此分配进电。")
        if share >= .8:
            lines.append("至少八成引流集中在一条视频，建议保留原片作对照，另拍一条测试能否复现。")
    else:
        lines.append("单条与渠道总量未能核实为同场、同口径的可加次数，暂不算占比。")
    for key,label in (("evidence","截图依据"),("angle","值得复用的切入点"),("handoff","进房后怎么接"),
                      ("shoot","下一条怎么拍"),("verify","拍完看什么")):
        value = _line(video,key)
        if value:
            lines.append(label+"　"+value)
    if not title:
        lines.append("标题或内容看不清，请补原视频或清晰标题核对选题。")
    return ["## 短视频专项", *lines]
