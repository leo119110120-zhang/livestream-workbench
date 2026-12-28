"""视频号三类单场明细。仅使用本机 CSV 中的指定列，分时原始点只供本地画图。"""

import csv
import io
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from statistics import mean

from .fields import clock, duration_seconds
from .lead_rules import WINDOW_SECONDS

KINDS = {"trend":"分时趋势", "videos":"引流短视频", "audience":"观众画像"}
HEADERS = {
    "trend":{"时间段起","时间段止","平均在线人数","进房人数","离开人数"},
    "videos":{"视频标题","发布时间","引流人次"},
    "audience":{"画像维度","分组","观看人数(接口原值)"},
}
REGIONS = set("北京 天津 上海 重庆 河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 福建 江西 山东 河南 湖北 湖南 广东 海南 四川 贵州 云南 陕西 甘肃 青海 内蒙古 广西 西藏 宁夏 新疆 香港 澳门 台湾 海外 未知 其他".split())


def text(value):
    return unicodedata.normalize("NFKC", str(value)).strip()


def number(value, optional=False):
    raw = text(value)
    if optional and not raw:
        return None
    if not re.fullmatch(r"(?:[0-9]{1,10}|[0-9]{1,3}(?:,[0-9]{3}){1,3})", raw):
        raise ValueError("明细数字格式无效")
    return int(raw.replace(",",""))


def stamp(raw):
    s = text(raw).replace("/", "-")
    if not re.fullmatch(r"20\d\d-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d)?", s):
        raise ValueError
    return datetime.fromisoformat(s)


def percent(n, total):
    if not total or n is None:
        return None
    return str((Decimal(n)*100/total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))+"%"


def legacy_fields(fields, metrics):
    """排除旧模板中的推算列。手工独立报表不按此布局推断。"""
    if not (("评论原文" in fields or "评论标签" in fields) and "短视频引流人次" in metrics):
        return []
    alerts = []
    views = metrics.get("场观")
    if views and metrics.get("进房人数")==views and metrics.get("离开人数")==views-1:
        metrics.pop("进房人数")
        metrics.pop("离开人数")
        alerts.append("总表进房、离开符合旧版推算规则，未作实测值使用。")
    if "短视频引流人次" in metrics and metrics.get("短视频引流人数")==metrics["短视频引流人次"]:
        metrics.pop("短视频引流人数")
        alerts.append("短视频引流只统计人次，去重人数未知。")
    return alerts


def _trend(rows, start, length, notes):
    finish = start + timedelta(seconds=length)
    step = None
    samples = {}
    for r in rows:
        a,b = stamp(r["时间段起"]),stamp(r["时间段止"])
        interval = (b-a).total_seconds()
        if interval not in (60, 300) or (step and step!=interval) or a.second or a in samples:
            raise ValueError
        step = int(interval)
        if a < start-timedelta(seconds=step) or a >= finish+timedelta(seconds=step*2):
            raise ValueError
        samples[a] = [number(r.get(k,""),optional=True) for k in
                      ("平均在线人数","进房人数","离开人数","评论人数(接口原始口径)","评论次数")]
    times = sorted(samples)
    if any((b-a).total_seconds()%step for a,b in zip(times,times[1:])):
        raise ValueError
    # 分钟数据按自然分钟计。落在开播、下播或分段边界的半截分钟不拆分。
    def label(a):
        return ("次日" if a.date()!=start.date() else "") + a.strftime("%H:%M")
    span = timedelta(seconds=step)
    valid = [a for a in times if start<=a and a+span<=finish and any(v is not None for v in samples[a][:3])]
    if not valid:
        raise ValueError
    edge = sum(a<start or a+span>finish for a in times)
    first_complete = start + (times[0]-start)%span
    expected = (finish-first_complete)//span
    gaps = max(0,expected-len(valid))
    if edge:
        notes.append(f"{edge} 个采样区间未完整落入登记时段，未纳入统计。")
    if gaps:
        notes.append(f"分时有 {gaps} 个采样区间缺失，不补零。")
    def peak(column):
        candidates = [a for a in valid if samples[a][column] is not None]
        if not candidates:
            return None
        t = max(candidates, key=lambda x:samples[x][column])
        return {"time":label(t),"value":samples[t][column]}
    groups = defaultdict(list)
    for a in valid:
        index = int((a-start).total_seconds())//WINDOW_SECONDS
        if (a+span-start).total_seconds() <= (index+1)*WINDOW_SECONDS:
            groups[index].append(samples[a])
    windows = []
    for i,bucket in sorted(groups.items()):
        values = {"index":i,"samples":len(bucket)}
        for col, key in enumerate(("online","entry","leave")):
            observed = [p[col] for p in bucket if p[col] is not None]
            if observed:
                values[key] = round(mean(observed),2)
                if len(observed)<len(bucket):
                    values[key+"_n"] = len(observed)
        if all(p[4] is not None for p in bucket) and len(bucket)*step==WINDOW_SECONDS:
            values["comments"] = sum(p[4] for p in bucket)
        windows.append(values)
    series = [[label(a),*samples[a]] for a in valid]
    result = dict(minutes=step//60, used=len(valid), gaps=gaps, online_peak=peak(0), entry_peak=peak(1),
                  leave_peak=peak(2), windows=windows)
    if result["online_peak"]:
        i = next(j for j,p in enumerate(series) if p[0]==result["online_peak"]["time"])
        after = valid[i]+timedelta(minutes=10)
        if after in valid and samples[after][0] is not None:
            result["after10"] = {"time":label(after),"value":samples[after][0]}
    return result, series


def _title(raw):
    title = " ".join(text(raw).split())
    title = re.sub(r"(?i)(?:https?://|www\.)\S+|[\w.+-]+@[\w.-]+|(?:微信号?|vx|电话|手机)\s*[:：]?\s*[\w-]{5,}|(?:\+?\d[ -]?){7,}", "〔已隐藏〕", title)
    return title.replace("|","｜").replace("#","＃")[:90] or "未提供标题"


def _videos(rows, start, notes):
    videos,seen = [],set()
    for r in rows:
        date = stamp(r['发布时间']) if r['发布时间'].strip() else None
        if date and date > start + timedelta(minutes=1):
            raise ValueError
        key = (date,text(r["视频标题"]))
        if key in seen:
            raise ValueError
        seen.add(key)
        pv = number(r["引流人次"])
        exposure = number(r.get("曝光人次(接口原值)",""),optional=True)
        videos.append(dict(title=_title(r["视频标题"]), date=date.isoformat(" ") if date else "",
                           visits=pv, exposure=exposure, seconds=number(r.get("视频时长(秒)",""),optional=True)))
    total = sum(x["visits"] for x in videos)
    exposures = sum(x["exposure"] for x in videos) if all(x["exposure"] is not None for x in videos) else None
    videos.sort(key=lambda x:(-x["visits"],-(x["exposure"] or 0),x["date"]))
    for x in videos:
        x.update(share=percent(x["visits"],total),rate=percent(x["visits"],x["exposure"]))
    positive = [x for x in videos if x["visits"]]
    return dict(visits=total, exposure=exposures, active=len(positive), top=positive[:5]), videos


def _region(s):
    return re.sub(r"(?:省|市|壮族自治区|回族自治区|维吾尔自治区|自治区|特别行政区)$","",s)


def _audience(rows, views, notes):
    groups = defaultdict(dict)
    for r in rows:
        kind,name = text(r["画像维度"]),text(r["分组"])
        if kind not in ("年龄段","性别","省市地域","地域TOP榜","粉丝属性","人群标签","消费价格带","消费偏好品类","购买行为"):
            continue
        if kind in ("省市地域","地域TOP榜"):
            name = _region(name)
            if name not in REGIONS:
                continue
        elif not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9+<>/\-]{1,18}",name) or re.search(r"\d{6}",name):
            continue
        if kind=="年龄段":
            name = {">59":"60岁及以上","<18":"未满18岁"}.get(name,name)
        if name in groups[kind]:
            raise ValueError
        groups[kind][name] = number(r["观看人数(接口原值)"])
    bases = [sum(groups[k].values()) for k in ("年龄段","性别","省市地域","粉丝属性") if k in groups]
    if not views and len(bases)>=2 and len(set(bases))==1:
        views = bases[0]
    if not views or not groups or any(n!=views for n in bases):
        raise ValueError
    if any(n>views for group in groups.values() for n in group.values()):
        raise ValueError
    regions = groups.get("省市地域",{})
    ranking = groups.pop("地域TOP榜",{})
    if regions:
        diff = [k for k in ranking if k in regions and ranking[k]!=regions[k]]
        if diff:
            notes.append("、".join(diff)+"的地域榜与省市明细有差异，采用省市明细。")
    elif ranking:
        groups["地域TOP榜"]=ranking
    def items(g):
        return [dict(name=k,count=n,share=percent(n,views)) for k,n in sorted(g.items(), key=lambda v:-v[1])]
    data = {k:items(v) for k,v in groups.items()}
    result = dict(views=views,groups={k:v[:(8 if k=="省市地域" else 12)] for k,v in data.items()})
    return result,data


def parse(raw, session, day):
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("gb18030")
    reader = csv.reader(io.StringIO(content,newline=""), strict=True)
    header = list(map(text,next(reader,[])))
    keys = [key for key,required in HEADERS.items() if required<=set(header)]
    if len(keys)!=1 or len(set(header))!=len(header) or not {"直播账号","直播开始时间"}<=set(header):
        raise ValueError
    key = keys[0]
    start = datetime.fromisoformat(day+" "+clock(session["start"]))
    rows = []
    for index,cells in enumerate(reader):
        if index>=10000:
            raise ValueError
        if not any(cells):
            continue
        if len(cells)!=len(header):
            raise ValueError
        row = dict(zip(header,cells))
        when = stamp(row["直播开始时间"])
        if (text(row["直播账号"])!=text(session["account"]) or text(row.get("直播平台","视频号"))!="视频号"
                or when.replace(second=0)!=start.replace(second=0)
                or (when.second and start.second and when!=start)):
            if not rows:
                return None
            raise ValueError
        rows.append(row)
    if not rows:
        raise ValueError
    notes = []
    if key=="trend":
        data,preview = _trend(rows,start,duration_seconds(session["duration"]),notes)
    elif key=="videos":
        data,preview = _videos(rows,start,notes)
    else:
        data,preview = _audience(rows,session["metrics"].get("场观"),notes)
    data.update(rows=len(rows),notes=notes)
    return dict(kind=KINDS[key],key=key,named=True,metrics={},detail=data,preview=preview)
