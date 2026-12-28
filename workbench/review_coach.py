"""按直播进程挑练习片段。数字来自当场样本，原话从对应时段的字幕选取。"""
import re
from statistics import mean

from .fields import clock
from .materials import content
from .review_lag import CONTACT, NEGATIVE, THEMES
from .transcripts import hms, seconds


TASKS = {
    "opening": "开场先让人停下",
    "rush": "进人时让新观众接上话",
    "question": "接一句评论，带回主线",
    "reset": "人少下来，换个看点",
    "invite": "讲完一轮，再带咨询",
}
HANDOFF = re.compile(r"退出直播间|截[个下张]?图|找.{0,3}管家|联[系络]|咨询管家|打电话|拨打|报个?名|红色.{0,7}数字|贴片|留资|领券")
QUESTION = re.compile(r"价格|多少|为什么|几位|几个人|住多久|您想|怎么|贵|评论|公屏|打个|打在|有没有|您看")
DEMO = re.compile(r"看看|带您|给您看|飘窗|房型|两室|小碗菜|三餐|卧室|总价|接站|退休|行李")


def _time(s):
    return ("次日" if s>=86400 else "") + hms(s%86400)[:5 if s%60==0 else 8]


def _stamp(wall):
    return seconds(clock(wall.removeprefix("次日")))+86400*wall.startswith("次日")


def _facts(samples, lo, hi, step):
    rows = [samples[t] for t in sorted(samples) if lo<=t and t+step*60<=hi]
    parts = []
    if rows:
        online = [r[0] for r in rows]
        if None not in online:
            if len(online)<=5 and (len(rows)*step*60 == hi-lo):
                parts.append("在线快照 " + " → ".join(map(str,online)))
            else:
                parts.append(f"在线快照均值 {mean(online):.1f} 人")
        for k,name in ((1,"进房"),(2,"离开")):
            if all(r[k] is not None for r in rows):
                unit = "每分钟" if step==1 else f"每 {step} 分钟"
                parts.append(f"{unit}平均{name} {round(mean(r[k] for r in rows),1):g} 人")
        if parts:
            missing = "" if len(rows)*step*60==hi-lo else f"（仅有 {len(rows)} 个 {step} 分钟采样）"
            return f"{_time(lo)}–{_time(hi)}，" + "，".join(parts)+missing+"。"
    return f"{_time(lo)}–{_time(hi)} 有对应原稿，缺少这一段的完整流量采样。"


def _pick(lines, lo, hi, task):
    """按发言时刻分散抽样，避免一长串碎字幕挤掉重点。"""
    slots = {}
    for t, item in lines:
        if not lo<=t<hi:
            continue
        words = item["text"]
        kind = ("invite" if HANDOFF.search(words) else "ask" if QUESTION.search(words)
                else "show" if DEMO.search(words) else "other")
        score = min(26,len(words))
        if kind != "other":
            score += 20
        if (task in ("opening","rush","invite") and kind=="invite") or (task=="question" and kind=="ask"):
            score += 16
        if re.search(r"报个名|退出直播间|为什么|多少钱|几个人|打个明白|嫌贵|太贵|住多长|[千百].{0,5}[十百]|[0-9]{3,6}元", words):
            score += 25
        key = (t-lo)//30, kind
        if key not in slots or score>slots[key][0]:
            slots[key] = score, item
    best = sorted(slots.values(), key=lambda row:-row[0])[:15]
    chosen = {item["id"]:item for _,item in best}
    # 追问和回答经常被拆成几条字幕，抽到问句也带上紧邻的回答。
    if task=="question":
        until = -1
        for t, item in lines:
            if not lo<=t<hi:
                continue
            if item["id"] in chosen:
                if QUESTION.search(item["text"]):
                    until = t+12
            elif t<=until and len(chosen)<30:
                chosen[item["id"]] = item
    return sorted(chosen.values(),key=lambda c:c["id"])


def _invitation(lines, samples, step, start, length, events):
    """通过先前的实质讲解和咨询动作找一轮收尾，不以评论或进电为触发条件。"""
    avoid = [(e["minute"]*60-60,(e["minute"]+max(e["span"],6))*60) for e in events
             if e["kind"] != "评论集中"]
    candidates = {}
    for t,item in lines:
        text = item["text"]
        if t<300 or t>length-30 or any(lo<=t<hi for lo,hi in avoid):
            continue
        invited = any(not NEGATIVE.search(text[:match.start()]) for match in CONTACT.finditer(text))
        minute = t//60
        candidates[minute] = max(candidates.get(minute,(False,0)),(invited,t))
    # 每分钟至多看一处，同一引导不因断句重复计分。
    topics = {}
    for t,item in lines:
        topics.setdefault(t//60,set()).update(k for k,rx in THEMES.items() if rx.search(item["text"]))
    ranked = []
    for m,(invited,t) in candidates.items():
        seen = set().union(*(topics.get(i,set()) for i in range(m-3,m)))
        if len(seen)<2:
            continue
        lo = (m-3)*60
        hi = min((m+1)*60,length)
        entries = [samples[at][1] for at in sorted(samples)
                   if start+lo<=at and at+step*60<=start+hi and samples[at][1] is not None]
        # 即使没有匹配到咨询口令，也可以用讲完吃住和费用的平稳时段练收尾。
        if not invited and (len(entries)<4 or "费用" not in seen or not ({"房型","餐饮"} & seen)
                            or max(entries)-min(entries)>max(2,mean(entries)*.4)):
            continue
        # 一轮展示之后正好又涌进新人时，也要把计划中的提示让给新一轮展示。
        if entries and step==1:
            following = samples.get(start+hi)
            if following and following[1] is not None and following[1]>=max(5,1.5*mean(entries)):
                continue
        if len(entries)>=3 and (mean(entries[-2:]) >= max(5,1.5*mean(entries[:-2]))
                                or entries[-1] >= max(5,1.5*mean(entries[:-1]))):
            continue
        ranked.append((invited,len(seen), "费用" in seen, -t, lo, hi))
    if ranked:
        return max(ranked)[-2:]


def coach_frames(events, lines, start, length, series, step):
    samples = {_stamp(wall):values for wall,*values in series}
    frames = []
    def add(task,lo,hi,facts=None):
        lo,hi = max(0,lo),min(length,hi)
        cues = _pick(lines,lo,hi,task)
        if not cues:
            return False
        frames.append(dict(task=task,time=_time(start+lo),goal=TASKS[task],
                           facts=facts or _facts(samples,start+lo,start+hi,step),cues=cues))
        return True
    # 从第一分钟分析开场，即使没有达到“突增”阈值也有开场任务。
    add("opening",0,max(3,step)*60)
    for task,kinds in (("rush",("进房突增","在线起势","高峰承接")),("question",("评论集中",)),("reset",("在线回落",))):
        candidates = [e for e in events if e["kind"] in kinds]
        if task=="question":
            candidates.sort(key=lambda e:("费用" not in e["facts"] and "住期" not in e["facts"], -e["minute"]))
        else:
            candidates.sort(key=lambda e:kinds.index(e["kind"]))
        for e in candidates:
            lo = _stamp(e["time"])-start
            if lo<120 and frames:
                continue
            facts = e["facts"].split("。随后")[0].rstrip("。")+"。"
            if e["kind"]=="高峰承接":
                facts = facts.split("。")[0]+"。"
            if add(task,lo,lo+e["span"]*60,facts):
                if task=="rush" and e["kind"]!="进房突增":
                    frames[-1]["goal"] = "在线升高时留住观众"
                break
    segment = _invitation(lines,samples,step,start,length,events)
    if segment:
        add("invite",*segment)
    return sorted(frames,key=lambda f:_stamp(f["time"]))


# 兼容仍会照搬上次分工的助手。只处理新建议，逐字稿、历史卡片和手工编辑保留原文。
_EXTERNAL_CUE = re.compile(r"场控|助播|耳返|举牌|提词器|(?:闹钟|定时|弹窗)提醒|(?:让|请|等)(?:旁边的)?(?:同事|搭档|运营).{0,6}(?:提醒|示意|记录|报数)")


def solo_advice(value):
    return "".join(sentence for sentence in re.split(r"(?<=[。！？])",value)
                   if not _EXTERNAL_CUE.search(sentence)).strip()


def spoken_example(value):
    """旧材料可能教人退出直播间，只能作为回看原话，不带到下次示范。"""
    if re.search(r"(?:退[出掉]?|离开|关掉|划[出走])(?:这个|咱们的?|一下|当前的?)?直播间|退出去|退出[后再]", value):
        return ""
    return solo_advice(value)


def _line(item,key):
    value = item.get(key)
    if not isinstance(value,str):
        return ""
    return solo_advice(" ".join(content(value,1200,"主播建议",optional=True).split()))


def _solicits(text):
    return any(not re.search(r"先别|先不|不用|不要|不急|暂缓|暂停|推迟|停下|不让|不催|不提|留到|延后|往后|放下|收起|跳过|撤掉|停掉|不再|不说|不带|不教",
                             text[max(0,m.start()-10):m.start()])
               and not re.match(r".{0,4}(?:往后|先停|暂停|推迟|延后|放后|先放|留到)",text[m.end():])
               for m in HANDOFF.finditer(text))


def coach_blocks(brief, coach):
    """卡片时间、任务、数字、字幕由程序回填，模型负责指导动作与示范。"""
    frames = brief.get("coach_frames", [])
    if not frames or not isinstance(coach,dict) or not isinstance(coach.get("scenes"),list):
        return []
    choices = {s["task"]:s for s in coach["scenes"] if isinstance(s,dict) and isinstance(s.get("task"),str)}
    out = []
    for key,label in (("focus","这场先改"),("cycle","一轮怎么播")):
        if value:=_line(coach,key):
            out.append(label+"　"+value)
    for frame in frames:
        task = frame["task"]
        row = choices.get(task,{})
        cue = next((c for c in frame["cues"] if type(row.get("cue")) is int and c["id"]==row["cue"]),None)
        if not cue:
            continue
        saying = _line(row,"say")
        if not saying:
            continue
        if task=="invite" and not spoken_example(saying):
            saying = "如果您已确定出行日期，可以先核实房型、总价和取消条件。我再带您看一下房间的细节。"
        elif task!="invite" and (_solicits(saying) or not spoken_example(saying)):
            # 禁止在开场或进人时把观众往外带。给主播一条能接回内容的备用说法。
            saying = {
                "opening":"如果是您来选，您最关心哪些条件？我先用这张实拍图讲讲房间的布局。",
                "rush":"刚进来的朋友，您更关心住宿还是出行？先从大家都用得上的房间布局说起。",
                "question":"这个问题咱们分两步看。先看包含哪些服务，再看哪些需要另行确认。",
                "reset":"换个角度，咱们按入住的顺序来看。先从进门这一步说起。",
            }[task]
        out.extend([f"### {frame['time']} · {frame['goal']}", "当时数据　"+frame["facts"],
                    f"> 主播 {cue['time']}　{cue['text']}"])
        for key,label in (("observed","你当时"),("move","换我来播"),("say","我会这样说"),("bridge","接下来")):
            value = saying if key=="say" else _line(row,key)
            if key in ("move","bridge") and ((task!="invite" and _solicits(value)) or (value and not spoken_example(value))):
                value = ("我先拿出这一轮要讲的实拍图，边指给大家看边讲一个具体细节。" if key=="move"
                         else "顺着眼前的展示往下讲，没人接话也照走。把这一轮讲透，再按计划收尾。")
            if value:
                out.append(label+"　"+value)
    if not any(value.startswith("### ") for value in out):
        return []
    practice = []
    for key,label in (("solo","独播动作"),("check","下播后看")):
        if value:=_line(coach,key):
            practice.append(label+"　"+value)
    if practice:
        out.extend(["### 下一场怎么练",*practice])
    return out
