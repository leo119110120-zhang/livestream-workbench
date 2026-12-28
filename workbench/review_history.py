"""只读获取飞书直播登记。原备注、飞书 ID、凭据和其他客户数据不进入统计文件或模型。"""

import json
import re
import threading
from collections import Counter
from datetime import date
from statistics import median

from .columns import digest, plain
from .fields import METRICS, PLATFORMS, Stop, excluded_reason, now, duration_seconds, abbreviated_count
from .local import write_json
from .reconciliation import local_time
from .schedule_feishu import _clock, _day, _hours, _records, _seconds, SCHEDULE_FIELDS
from .schedule_rules import HOSTS
from .transcripts import hms, seconds


def _metric(key, val):
    if isinstance(val, bool):
        return
    text = plain(val).replace(",", "").strip()
    if "万" in text:
        counted = abbreviated_count(key, text)
        return counted[1] if counted else None
    if key == "watch":
        tag = re.fullmatch(r"(?:(\d+)分(?:钟)?)?(\d+)秒", text)
        if tag:
            return 60 * int(tag[1] or 0) + int(tag[2])
        if re.fullmatch(r"(?:(?:\d+):)?\d{1,2}:[0-5]\d", text):
            parts = [int(n) for n in text.split(":")]
            return parts[-1] + 60*parts[-2] + (3600*parts[0] if len(parts) == 3 else 0)
    if re.fullmatch(r"-?\d{1,12}(?:\.0+)?", text):
        n = int(text.split(".")[0])
        if n >= 0 or key == "net_followers":
            return n


def _read_rows(reg):
    bound = reg.store.bound()
    if not bound:
        raise Stop("请先在直播登记里绑定飞书原表。")
    plan = reg.api.plan(bound["key"])
    try:
        plan.require_compatible_binding(bound, reg.store)
        plan.require_mode(bound["mode"])
        plan.choose_platform_mode(bound.get("platform_mode"))
    except Stop as error:
        raise Stop(f"{error}已暂停读取，保留上次实播快照。请在「直播登记」的「飞书设置」中核对原表。") from None
    base = {k: v for k, v in plan.mapped.items() if k in (*SCHEDULE_FIELDS, "platform") or k in METRICS}
    cols = list(base.values())
    for mapping in plan.scoped.values():
        cols.extend(mapping.values())
    valid = next((c for c in plan.columns if c.name == "有效线索" and c.kind in ("number","sheet")), None)
    if valid:
        cols.append(valid)
    rows, seen, candidates = [], set(), []
    for ref, fields in _records(reg.api, plan, cols):
        if ref in seen:
            raise Stop("飞书行重复，保留上次复盘数据。")
        seen.add(ref)
        raw = {k: fields.get(col.name) for k, col in base.items()}
        labels = {key: plain(raw.get(key)) for key in ("account","note","host")}
        if excluded_reason(labels) or labels["host"] not in HOSTS:
            continue
        day = _day(raw["date"])
        start = _clock(raw["start"])
        length = _seconds(raw["duration"], bound["mode"], _hours(raw["duration"],bound["mode"]))
        if not day or day > now().date().isoformat() or not start or not length:
            continue
        explicit = plan.brief(fields)["platform"] if plan.platform_mode in ("column","note") else ""
        hints = [p for p in PLATFORMS if p in labels["note"] or p in labels["account"]]
        platform = explicit or (hints[0] if len(hints) == 1 else "")
        scoped = plan.scoped.get(platform,{})
        metrics = {}
        for key, field in METRICS.items():
            cell = fields.get(scoped[key].name) if key in scoped else raw.get(key)
            val = _metric(key,cell)
            if val is not None:
                metrics[field.label] = val
        if valid:
            value = _metric("leads",fields.get(valid.name))
            if value is not None:
                metrics["有效线索"] = value
        entry = {"date":day,"start":start,"host":labels["host"],"account":labels["account"],
                 "duration":hms(length),"platform":platform,"inferred":bool(platform and not explicit),
                 "metrics":metrics}
        start_day = _day(raw["start"]) or day
        at = local_time(start_day, start)
        session = ""
        if start_day == day and entry["account"] and (explicit or plan.platform_mode == "local"):
            session = plan.session_key(entry)
        candidates.append((entry,at,ref,session))
    sessions = Counter(key for _,_,_,key in candidates if key)
    for entry,at,ref,session in candidates:
        identity = session if ref.isdecimal() and session and sessions[session] == 1 else ref
        entry["identity"] = digest(identity)
        entry["actual_key"] = digest(["actual",entry["date"],entry["host"],at.isoformat(),identity])
        rows.append(entry)
    return sorted(rows,key=lambda r:(r["date"],r["start"]),reverse=True)


def derived(session):
    metrics = dict(session.get("metrics",{}))
    try:
        length = duration_seconds(session.get("duration",""))
    except Stop:
        length = 0
    for key in ("场观", "毛线索", "有效线索"):
        if length and key in metrics:
            metrics["每小时"+key] = round(metrics[key]*3600/length,2)
    for key in ("毛线索","有效线索"):
        if metrics.get("场观",0)>0 and key in metrics:
            metrics["每千场观"+key] = round(1000*metrics[key]/metrics["场观"],2)
    if metrics.get("毛线索",0)>0 and "有效线索" in metrics and metrics["有效线索"] <= metrics["毛线索"]:
        metrics["有效线索占比"] = round(100*metrics["有效线索"]/metrics["毛线索"],2)
    return metrics


def _describe(label, rows, current):
    if not rows:
        return label + " · 暂无可比场次"
    parts = []
    for name in ("每小时场观","人均观看时长","最高在线人数","每千场观毛线索","每千场观有效线索","场观"):
        sample = [r[name] for r in rows if name in r]
        if sample and name in current:
            middle = median(sample)
            pct = f" {100*(current[name]/middle-1):+.1f}%" if middle and len(sample)>=3 else ""
            n = f"（{len(sample)} 场）" if len(sample)!=len(rows) else ""
            parts.append(f"{name} {middle:g}{n}{pct}")
    return f"{label} · {len(rows)} 场 · " + ("，".join(parts) or "缺少共同指标")


class History:
    def __init__(self, store, register=None):
        self.path = store.root / "review-data" / "live.json"
        self.register = register
        self.lock = threading.Lock()

    def snapshot(self):
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf8"))
                if self.register and saved["key"] == (self.register.store.bound() or {}).get("key"):
                    return saved
            except (OSError,KeyError,ValueError,TypeError):
                pass
        return {"rows":[],"updated":""}

    def sessions(self):
        return self.snapshot()["rows"]

    def refresh(self, data):
        if not self.register or not self.lock.acquire(False):
            raise Stop("请稍后再刷新复盘数据。")
        try:
            with self.register.lock:
                rows = _read_rows(self.register)
                key = self.register.store.bound()["key"]
            if not rows:
                raise Stop("没有可用的实播记录，原有快照已保留。")
            updated = now().strftime("%Y-%m-%d %H:%M")
            write_json(self.path,{"key":key,"rows":rows,"updated":updated})
            return {"updated":updated,"count":len(rows)}
        except (OSError,ValueError,KeyError,TypeError) as exc:
            raise Stop("读取或保存历史失败，已保留上次快照。") from exc
        finally:
            self.lock.release()

    def compare(self, session):
        values = derived(session)
        # 只格式化本机计算的数字，报表自带的「粉丝占比」等字段已包含百分号。
        lines = [" · ".join(f"{k} {v:g}" + ("%" if k=="有效线索占比" else "")
                            for k,v in values.items() if k.startswith("每") or k=="有效线索占比")]
        platform = session.get("platform")
        if not session.get("date") or not platform:
            return "\n".join(filter(None,lines+["平台未确认，暂不跨平台比较。"]))
        snapshot = self.snapshot()
        if not snapshot["updated"]:
            return "\n".join(filter(None,lines+["尚无飞书历史快照，可在复盘页刷新。"]))
        day = date.fromisoformat(session["date"])
        pool = []
        for r in snapshot["rows"]:
            age = (day-date.fromisoformat(r["date"])).days
            if 1 <= age <= 30 and r["platform"] == platform:
                pool.append((r,age,derived(r)))
        lines.append(f"飞书 {snapshot['updated']} · 同平台前 7 / 30 天，不含直播当日。下列为中位数及本场相对变化，少于 3 场只列参考值。")
        if any(x["inferred"] for x,_,_ in pool) or session.get("inferred"):
            lines.append("部分平台按账号或备注中唯一的平台名称识别，需核对。")
        if session.get("account"):
            for n in (7,30):
                lines.append(_describe(f"同账号 {n} 天",[m for x,a,m in pool
                             if x["account"]==session["account"] and a<=n],values))
        if session.get("host"):
            lines.append(_describe("同主播 30 天",[m for x,_,m in pool if x["host"]==session["host"]],values))
        if session.get("start") and session.get("duration"):
            start = seconds(session["start"])
            def near_start(value):
                gap = abs(seconds(value) - start)
                return min(gap, 86400 - gap) <= 7200
            length = duration_seconds(session["duration"])
            near = [m for x,_,m in pool if near_start(x["start"])
                    and .5 <= duration_seconds(x["duration"])/length <= 1.5]
            lines.append(_describe("团队 30 天（开播相差 ≤2 小时，时长为本场的 50%–150%）",near,values))
            efficient = [x for x in near if "每小时场观" in x]
            if len(efficient)>=3:
                best = max(efficient,key=lambda x:x["每小时场观"])
                lines.append(f"团队相近场次最高每小时场观 {best['每小时场观']:g}，只作流量参考。")
        return "\n\n".join(filter(None,lines))
