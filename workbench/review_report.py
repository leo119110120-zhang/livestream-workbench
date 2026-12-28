"""把模型建议、可核验原句与本地计算的事实分开输出。"""

from .fields import Stop
from .materials import content
from .transcripts import Evidence, compact, cues, hms
from .review_insights import time_blocks, video_blocks
from .review_trials import plan_blocks
from .review_moments import moment_blocks
from .review_coach import coach_blocks, solo_advice, spoken_example
from .review_lesson import lesson_blocks

MAX_MARKDOWN = 120_000
FINDINGS = {"price": "报价", "rule": "直播规范", "wording": "话术", "overlap": "重复片段"}
DIMENSIONS = {
    "performance": ("整体表现", "本场目标、每小时效率、同口径历史、上次动作落实情况"),
    "acquisition": ("流量获取", "曝光人数和次数、有效进房率、渠道、引流短视频和开播时段"),
    "curve": ("流量曲线", "峰谷、进离场、对应讲解，仅用可对齐的时间证据"),
    "retention": ("留人能力", "人均观看、平均和最高在线、开场留人、每轮新客承接"),
    "structure": ("话术结构", "开场、循环节奏、问答、转场、重复或空档"),
    "value": ("产品价值", "房型、吃住玩、服务与信任，是否回应客人顾虑"),
    "needs": ("客户需求", "画像、真实问题、价格与同行人数、异议及未解需求"),
    "interaction": ("评论互动", "互动人数和次数分开，答疑及时性、追问和反馈"),
    "leads": ("留资转化", "贴片咨询引导时机和步骤、毛线索、有效线索、每千场观效率"),
    "visual": ("画面与展示", "贴片、字幕、画面遮挡和主播能独自完成的展示动作，单帧不代表全程"),
    "policy": ("业务口径", "直播当日有效价格、活动条件、接待边界和直播规范"),
    "highlights": ("优秀片段", "可复用的原话、好在哪里、适用场景"),
}


def _line(value, limit=1200):
    return " ".join(content(value, limit, "复盘内容", optional=True).split())


def _verified(result, source, comparison):
    if not isinstance(result, dict) or not all(isinstance(result.get(k), list) for k in ("findings", "next_steps")):
        raise Stop("智能助手未返回可读取的复盘结果，请重试。")
    out = {"summary": content(result.get("summary"), 1800, "复盘摘要"),
           "next_steps": [s for x in result["next_steps"][:3] if (s:=solo_advice(_line(x)))],
           "findings": [], "highlights": [], "dimensions":[]}
    for group, limit, keys in (("findings", 12, ("observation","suggestion")),
                               ("highlights", 4, ("why","use")), ("dimensions",12,("analysis",))):
        candidates = result.get(group, [])
        if not isinstance(candidates, list):
            raise Stop("复盘项目格式有误，请重试。")
        for x in candidates[:limit]:
            if not isinstance(x, dict):
                continue
            quote = _line(x.get("quote"), 400)
            time = source.locate(quote)
            if time is None and (quote or group != "dimensions"):
                continue
            item = {k:_line(x.get(k)) for k in keys}
            if group == "dimensions":
                if x.get("key") not in DIMENSIONS:
                    continue
                item["key"] = x["key"]
            elif group == "findings":
                kind = x.get("kind")
                if kind not in FINDINGS:
                    continue
                if kind == "overlap":
                    if len(compact(quote)) < 24 or compact(quote) not in comparison:
                        continue
                    item["observation"] = "逐字片段也出现在对照材料里，是否属于照搬由人工核对。"
                item["kind"] = kind
            out[group].append({**item, "quote":quote, "time":time or ""})
    return out


def part_summary(text, result, comparison, number, total):
    checked = _verified(result, Evidence(text), compact(comparison))
    marks = cues(text)
    span = f"{hms(marks[0][1])} 至 {hms(marks[-1][2])}" if marks else "无时间戳"
    # Limit synthesis size while keeping a verifiable extract from each part.
    checked.update(segment=f"第 {number}/{total} 段 · {span} · {len(text):,} 字")
    checked["summary"] = checked["summary"][:800]
    for group in ("findings","highlights"):
        checked[group] = [{k:(v if k == "quote" else v[:200]) for k,v in x.items()} for x in checked[group][:3]]
    return {k:checked[k] for k in ("segment","summary","findings","highlights")}


def _quote(item, is_notes):
    if not item["quote"]:
        return []
    marker = "场次说明" if is_notes else "原稿"
    if item["time"]:
        marker += " " + item["time"]
    return [f"> {marker}　{item['quote']}"]


def render(brief, result, parts):
    checked = _verified(result, Evidence(brief["text"]), compact(brief["comparison"]))
    notes = brief["source_type"] == "notes"
    blocks = ["## 本场概况", checked["summary"]]
    if not brief.get("continuous"):
        blocks.append(brief["scope"])
    blocks += moment_blocks(brief,result)
    if brief["outcome"]:
        blocks += ["## 上场实验结果",brief["outcome"]]
    plan = result.get("trial")
    if isinstance(plan,dict) and isinstance(plan.get("action"),str):
        action = solo_advice(plan["action"])
        plan = dict(plan,action=action) if action else {}
    blocks += plan_blocks(brief,dict(result,trial=plan,next_steps=checked["next_steps"]))
    blocks += time_blocks(brief,result)
    blocks += video_blocks(brief,result)
    session = brief.get("session", {})
    if session:
        identity = [session["platform"], session["account"], session["start"] + " 开播" if session["start"] else "",
                    "实际直播时长 " + session["duration"] if session["duration"] else ""]
        if any(identity):
            blocks.extend(["## 登记场次", " · ".join(filter(None, identity))])
    elif brief.get("actual_start"):
        blocks.extend(["## 飞书实播", brief["actual_start"] + " 开播"])
    metrics = session.get("metrics", {})
    supplied = brief["supplied"]
    exports = brief.get("export_data", {})
    company = brief.get("company_leads")
    registered = {k:v for k,v in metrics.items() if k not in supplied and k not in exports.get("added",{}) and
                  not (company and k in ("毛线索","有效线索"))}
    if registered:
        blocks += ["## 登记数据", " · ".join(f"{k} {v}" + (" 秒" if k == "人均观看时长" else "")
                                          for k,v in registered.items())]
    if exports:
        blocks += ["## 视频号报表", "来源　" + "、".join(exports["sources"])]
        if exports["added"]:
            blocks.append("补充　" + " · ".join(f"{k} {v}" + (" 秒" if k=="人均观看时长" else "")
                                               for k,v in exports["added"].items()))
        if exports["conflicts"]:
            blocks.append("差异　" + "\n".join(exports["conflicts"]))
        elif not exports["added"] and not any(k in exports for k in ("trend","videos","audience","notes")):
            blocks.append("报表指标与登记一致。")
        if exports.get("notes"):
            blocks.append("核对说明　"+"".join(exports["notes"]))
        stats = exports.get("discussion")
        if stats:
            line = f"评论明细　共 {stats['count']} 条，其中 {stats['timed']} 条能定位到直播时段。"
            if stats["topics"]:
                line += "按关键词统计，" + "、".join(f"{k} {n} 条" for k,n in stats["topics"].items())
                line += "。一条评论可涉及多个主题，条数不能当作人数。"
            blocks.append(line)
        audience = exports.get("audience")
        if audience:
            blocks += ["## 观众画像",f"本场共 {audience['views']} 名观众。不同维度描述同一批人，不跨维度累加。"]
            for name in ("年龄段","省市地域","地域TOP榜","性别","粉丝属性","人群标签"):
                group = audience["groups"].get(name)
                if group:
                    label = name if len(group)<=5 else name+"前五"
                    blocks.append(label+"　"+"、".join(f"{x['name']} {x['count']} 人（{x['share']}）" for x in group[:5]))
            blocks.append("观众所在地区和来电手机号归属地分别统计，平台消费标签不能用于判定线索价值。")
    if supplied:
        blocks += ["## 人工补充", " · ".join(f"{k} {metrics[k]}" for k in supplied)]
    missing = [k for k in ("毛线索","有效线索") if k not in metrics]
    if company:
        blocks += ["## 客户质量与地域价值", brief["quality"]]
        insight = _line(result.get("quality_insight"))
        if insight and not brief.get("lead_readout"):
            blocks.append(insight)
        blocks += ["## 公司线索汇总", company]
    elif missing:
        blocks.append("、".join(missing) + "未登记，暂不计算缺少依据的转化指标。")
    if not company:
        blocks += ["## 客户质量与地域价值","本场未采用公司进电汇总，无法按地区折算。平台画像仅描述观众。"]
    blocks.extend(["## 运营对比", brief["history"], "## 下一场怎么改",
                   "\n".join(f"{i}. {s}" for i,s in enumerate(checked["next_steps"],1)) or "资料不足，请先补充本场目标及对应指标。"])
    if brief["previous"] and not brief["outcome"]:
        blocks.extend(["## 上次行动回看", brief["previous"]])
    blocks.append("## 逐项复盘")
    analyses = {x["key"]:x for x in checked["dimensions"]}
    for number,(key,(title,scope)) in enumerate(DIMENSIONS.items(),1):
        item = analyses.get(key)
        if brief.get("moments") and not (item and item["analysis"] or key == "highlights" and checked["highlights"]):
            continue
        blocks.append(f"### {number:02}  {title}")
        if item and item["analysis"]:
            blocks.extend([item["analysis"], *_quote(item,notes)])
        elif key != "highlights" or not checked["highlights"]:
            blocks.append("暂缺可核实结论。可核对" + scope + "。")
    for item in checked["highlights"]:
        blocks.extend([*_quote(item,notes), item["why"] + "　" + item["use"]])
    blocks.append("## 逐句核对")
    for index,item in enumerate(checked["findings"],1):
        blocks.extend([f"### {index}. {FINDINGS[item['kind']]}", *_quote(item,notes),
                       item["observation"], "建议　" + item["suggestion"]])
    if not checked["findings"]:
        blocks.append("所提供的材料中未定位到可逐句标注的问题。")
    if not brief["comparison"]:
        blocks.append("未提供其他主播对照稿，未核对跨稿重复。")
    if parts:
        blocks += ["## 分段记录","以下按原稿顺序整理，只核对各段文字。截图与线索在汇总时统一分析。"]
        for part in parts:
            blocks.extend(["### " + part["segment"], part["summary"]])
    blocks += ["## 资料与依据", brief["coverage"]]
    if notes:
        blocks.append("依据场次说明整理，无法还原主播原话。")
    if brief.get("goal"):
        blocks.append("本场重点　" + brief["goal"])
    blocks.append("随附材料　" + "、".join(brief["image_labels"] + (["评论记录"] if brief["comments"] else []) or ["未附图或评论"]))
    blocks.append(f"按 {brief['date']} 的业务知识库核对。初始参考未经生效日确认，活动和例外请人工核实。")
    for row in brief["knowledge"]["items"]:
        period = (row["start"] or "初始参考") + (" 至 " + row["end"] if row["end"] else "")
        prices = "，".join(f"{x['label']} {x['amount']} 元" for x in row["offers"])
        blocks.append(f"- {row['category']} · {row['title']} v{row['version']} · {period}" + (f" · {prices}" if prices else ""))
    blocks.extend(lesson_blocks(brief, result))
    blocks.append("## 主播改进卡")
    blocks.append(f"{brief['host']} · {brief['date']}")
    if not brief.get("continuous"):
        blocks.append(brief["scope"])
    coach = result.get("coach") or {}
    if exercises := coach_blocks(brief, coach):
        blocks.extend(exercises)
        return content("\n\n".join(blocks), MAX_MARKDOWN, "复盘卡正文")
    extra = []
    for key,label in (("keep","继续保持"),("improve","优先调整"),("example","试说一句"),("check","下播后看")):
        value = solo_advice(_line(coach.get(key))) if isinstance(coach,dict) else ""
        if key == "example":
            value = spoken_example(value)
        if value:
            extra.append(f"### {label}\n{value}")
    blocks.extend(extra or checked["next_steps"] or ["暂缺建议。"])
    return content("\n\n".join(blocks), MAX_MARKDOWN, "复盘卡正文")
