"""实验随可编辑复盘卡保存，下次从同主播、同账号、同平台的最近一场复盘读回。"""
import re

from .columns import digest
from .fields import Stop, clock
from .materials import content
from .review_history import derived

METRIC_UNITS = {
    "每千场观毛线索": "条", "每小时毛线索": "条", "人均观看时长": "秒",
    "每小时场观": "人", "每千场观有效线索": "条", "每千场观折算分": "分",
}
STATES = {"yes":"已执行", "no":"未执行", "unknown":"未确认"}
NUMBER = r"[0-9]{1,10}(?:\.[0-9]{1,2})?"


def measurements(brief, counts=None):
    numbers = derived(brief.get("session",{}))
    if counts and not counts["pending"] and counts["weighted"] is not None and numbers.get("场观",0)>0:
        numbers["每千场观折算分"] = round(counts["weighted"]*1000/numbers["场观"],2)
    return {k:numbers[k] for k in METRIC_UNITS if k in numbers}


def _origin(brief, metric):
    if "线索" not in metric and "折算" not in metric:
        if metric.removeprefix("每小时") in brief.get("export_data",{}).get("added",{}):
            return "视频号报表"
        return "直播登记"
    if brief.get("company_leads"):
        return "公司进电"
    key = "有效线索" if "有效" in metric else "毛线索"
    return "手工汇总" if key in brief.get("supplied",[]) else "直播登记"


def _value(value):
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _target(value):
    text = str(value).strip()
    return float(text) if re.fullmatch(NUMBER,text) else None


def plan_blocks(brief, result):
    plan = result.get("trial")
    if not isinstance(plan,dict):
        plan = {}
    metric = plan.get("metric")
    metrics = brief["measures"]
    action = plan.get("action") or next(iter(result.get("next_steps") or []),"")
    action = " ".join(content(action,1200,"实验动作",optional=True).split())
    if not action:
        return ["## 下场实验","缺少可执行的调整建议。先选定一个动作和一个要观察的指标。"]
    blocks = ["## 下场实验","只改一件事　"+action]
    if metric not in tuple(metrics):
        # 不替模型挑一个可能与动作无关的指标。
        return blocks + ["缺少对应的可比基线。本次只记录建议，暂不判断达标。"]
    base, target = metrics[metric], _target(plan.get("target"))
    if target is None or target <= base:
        return blocks + [f"{metric}当前 {_value(base)} {METRIC_UNITS[metric]}，缺少高于基线的可核对目标。"]
    unit = METRIC_UNITS[metric]
    blocks.append(f"主指标　{metric}\n本场基线　{_value(base)} {unit}\n下场目标　{_value(target)} {unit}\n数据取自　{_origin(brief,metric)}")
    if comparable(brief.get("session",{})):
        blocks.append("目标是本次实验的建议值。保存后，下次复盘同主播、同账号、同平台时可核对执行情况。")
    else:
        blocks.append("未绑定完整场次，请人工对照下场结果。")
    return blocks


def comparable(session):
    return all(session.get(k) for k in ("platform","account","start"))


def section(text, name):
    found = re.search(r"(?m)^## "+re.escape(name)+r"[ \t]*\n([\s\S]*?)(?=^## |\Z)",text)
    return found[1].strip() if found else ""


def parse(text):
    block = section(text,"下场实验")
    fields = {}
    for line in block.splitlines():
        key,sep,value = line.partition("　")
        if sep:
            if key in fields:
                return None
            fields[key] = value.strip()
    action, metric, origin = (fields.get(k) for k in ("只改一件事","主指标","数据取自"))
    if not action or metric not in METRIC_UNITS or origin not in ("公司进电","手工汇总","直播登记","视频号报表"):
        return None
    unit = METRIC_UNITS[metric]
    def read(key):
        value = fields.get(key,"")
        return _target(value[:-1]) if value.endswith(unit) else None
    base, target = read("本场基线"), read("下场目标")
    if base is None or target is None or target <= base:
        return None
    return dict(action=action[:1200],metric=metric,base=base,target=target,origin=origin)


def previous(reviews, card, session, rows):
    """按开播时刻排序，排除同场其他版本。原登记存在时也支持未刷入快照的场次。"""
    bound = comparable(session)
    when = (card["date"],clock(session["start"]) if bound else "")
    by_key = {r["actual_key"]:r for r in rows}
    selected, best = None, None
    for item in reviews._list():
        if item["host"] != card["host"] or item["date"] > when[0]:
            continue
        if best and item["date"] < best[0]:
            break
        if not bound:
            if item["date"] < when[0]:
                selected = item
                break
            continue
        row = by_key.get(item.get("actual_key"))
        if "session_id" in item:
            try:
                receipt = reviews._receipt(item["session_id"])
            except (OSError,Stop):
                continue
            details = receipt.get("review",{})
            row = dict(platform=receipt["platform"],account=details.get("account"),start=receipt["start"])
            if not row["account"]:
                row = reviews._match(receipt, rows)
        if not row or not comparable(row) or row["account"]!=session["account"] or row["platform"]!=session["platform"]:
            continue
        at = (item["date"],clock(row["start"]))
        if at < when and (not best or at>best):
            selected, best = item, at
    if not selected:
        return "",None
    text = reviews.open(selected)["card"]["markdown"]
    old = section(text,"下一场怎么改")[:1000]
    note = selected["date"]+" · "+selected["host"]+"\n"+old if old else ""
    trial = parse(text) if best else None
    if trial:
        trial.update(when=best[0]+" "+best[1][:5],ref=digest([selected["id"],trial]))
    return note,trial


def compare(trial, brief, data):
    status = data.get("trial_status") or "unknown"
    if status not in tuple(STATES):
        raise Stop("请核对上次实验的执行情况。")
    if status != "unknown" and (not trial or data.get("trial_ref")!=trial["ref"]):
        raise Stop("上次实验已变化，请重新选择场次并核对执行情况。")
    if not trial:
        return ""
    metric = trial["metric"]
    current, unit = brief["measures"].get(metric), METRIC_UNITS[metric]
    lines = [f"{trial['when']} · {STATES[status]} · {trial['action']}",
             f"{metric} · 基线 {_value(trial['base'])} {unit} · 目标 {_value(trial['target'])} {unit}"]
    if current is None:
        lines.append("本场缺少同口径数据或有效判定尚未完成，暂不判断达标。")
    elif trial["origin"] != _origin(brief,metric):
        lines.append("两场线索来源不同，暂不比较。")
    elif status != "yes":
        lines.append(f"本场 {_value(current)} {unit}。执行情况为{STATES[status]}，不判定实验结果。")
    else:
        outcome = "达到目标" if current >= trial["target"] else "未达到目标"
        lines.append(f"本场 {_value(current)} {unit}，较基线 {current-trial['base']:+.2f} {unit}，{outcome}。")
        lines.append("单场对比只能作参考，还需核对时段、流量来源和时长变化。")
    return "\n".join(lines)
