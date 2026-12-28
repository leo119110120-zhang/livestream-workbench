"""以当月 Excel 为排班来源，飞书接口只读实播。"""

import calendar
import math
import re
import secrets
import threading
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .fields import CHINA, Stop, clean_text, clock, now
from .local import read_json, write_json
from .reconciliation import RECONCILIATION_KEY, local_time, reconcile_days
from .schedule_excel import ScheduleConflictError, ScheduleWorkbookError, load_month, save_month
from .schedule_feishu import read_actuals
from .schedule_rules import HOSTS
from .schedule_voice import voice_available


SHIFT_FIELDS = ("date", "host", "start", "end")
RANGE_CLOCK = r"(?:[01]?[0-9]|2[0-3])(?::[0-5][0-9](?::[0-5][0-9])?)?"
SELECTED_SHIFT = re.compile(
    rf"({'|'.join(map(re.escape, HOSTS))})\s*(上午|早上|下午)?\s*"
    rf"({RANGE_CLOCK})\s*[-–—~至到]\s*({RANGE_CLOCK})[。.]?"
)


class ScheduleChanged(Stop):
    """The reviewed month's Excel version is no longer current."""


@dataclass(frozen=True)
class ActualSnapshot:
    timestamp: datetime
    rows: list
    source: str
    source_key: str
    source_kind: str


def output_dir(store):
    return store.root / "schedule"


def month_value(value):
    if value is None:
        return now().strftime("%Y-%m")
    if not isinstance(value, str) or not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", value):
        raise Stop("请选择有效的排班月份。")
    return value


def seconds_at(value):
    hour, minute, second = map(int, value.split(":"))
    return hour * 3600 + minute * 60 + second


def month_days(month):
    year, number = map(int, month.split("-"))
    return [f"{month}-{day:02}" for day in range(1, calendar.monthrange(year, number)[1] + 1)]


def clean_targets(values, month):
    if not isinstance(values, dict) or set(values) != set(HOSTS):
        raise Stop("请填写所选月份的主播工时目标。无固定目标可留空。")
    maximum = 24 * len(month_days(month))
    for host, value in values.items():
        if value is None:
            continue
        if type(value) not in (int, float) or not 0 <= value <= maximum or not math.isfinite(value):
            raise Stop(f"请核对「{host}」的月目标小时数。")
    return {host: values[host] for host in HOSTS}


def clean_shifts(values, month):
    if not isinstance(values, list) or len(values) > 500:
        raise Stop("请核对当月班次数量。最多保存 500 个班次。")
    valid_dates = set(month_days(month))
    shifts = []
    for index, value in enumerate(values, 1):
        if not isinstance(value, dict):
            raise Stop(f"请核对第 {index} 个班次。")
        day, host = value.get("date"), value.get("host")
        if not isinstance(day, str) or day not in valid_dates:
            raise Stop(f"第 {index} 个班次的日期须在所选月份。")
        if host not in HOSTS:
            raise Stop(f"请选择第 {index} 个班次的主播。")
        try:
            start = clock(clean_text("start", value.get("start")))
            end = clock(clean_text("end", value.get("end")))
        except Stop as error:
            raise Stop(f"第 {index} 个班次。{error}") from None
        if end <= start:
            raise Stop(f"第 {index} 个班次结束时间须晚于当天开始时间。")
        note = clean_text("note", value.get("note"))
        shifts.append({"date": day, "host": host, "start": start, "end": end, "note": note})
    shifts.sort(key=lambda row: (row["date"], row["start"], row["host"]))
    end_by_host_day = {}
    for shift in shifts:
        key = shift["host"], shift["date"]
        if shift["start"] < end_by_host_day.get(key, ""):
            raise Stop(f"{shift['date']}「{shift['host']}」的班次有重叠，请调整起止时间。")
        end_by_host_day[key] = shift["end"]
    return shifts


def chat_text(value, maximum=1200):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise Stop(f"请输入有效的排班指令，最多 {maximum} 个字符。")
    text = value.strip()
    normalized = unicodedata.normalize("NFKC", text)
    if re.search(r"1[3-9][0-9]{9}|wxid_|客户姓名|手机号码", normalized, re.I):
        raise Stop("排班助手只需主播姓名和班次，请先移除客户资料。")
    if re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]", text):
        raise Stop("排班指令包含无法读取的字符。")
    return text


def chat_history(values):
    if not isinstance(values, list):
        raise Stop("排班对话格式不正确，请刷新页面。")
    history = []
    for item in values[-8:]:
        if not isinstance(item, dict) or item.get("role") not in ("user", "assistant"):
            raise Stop("排班对话格式不正确，请刷新页面。")
        try:
            text = chat_text(item.get("text"))
        except Stop:
            continue
        history.append({"role": item["role"], "text": text})
    return history


def selected_shift(day, message):
    """识别单独发来的主播和明确钟点范围，日期取日历已选日。"""
    match = SELECTED_SHIFT.fullmatch(unicodedata.normalize("NFKC", message))
    if not match:
        return None
    host, period, first, last = match.groups()
    start, end = (clock(value if ":" in value else value + ":00") for value in (first, last))
    if (end <= start or (period in ("上午", "早上") and start >= "12:00:00")
            or (period == "下午" and start < "12:00:00")):
        return None
    return {"date": day, "host": host, "start": start, "end": end, "note": ""}


def shift_keys(shifts):
    return {tuple(row[key] for key in (*SHIFT_FIELDS, "note")): row for row in shifts}


def clock_label(value):
    return value.removesuffix(":00")


def slot_label(row):
    return f"{int(row['date'][5:7])}月{int(row['date'][8:10])}日 {clock_label(row['start'])}–{clock_label(row['end'])}"


def shift_duration(row):
    seconds = seconds_at(row["end"]) - seconds_at(row["start"])
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return " ".join(f"{amount} {unit}" for amount, unit in ((hours, "小时"), (minutes, "分"), (seconds, "秒"))
                    if amount)


def change_message(changes):
    if len(changes) != 1:
        lines = [change_message([change]) for change in changes[:3]]
        return "\n".join([f"已更新 {len(changes)} 个班次。", *lines])
    before, after = changes[0]
    if not after:
        return f"已取消{before['host']} {slot_label(before)}的班次。"
    duration = shift_duration(after)
    if before and before["host"] == after["host"]:
        if all(before[key] == after[key] for key in ("date", "start", "end")):
            return f"已更新{after['host']} {slot_label(after)}的班次备注。"
        return f"已将{after['host']}的班次调到 {slot_label(after)}，共 {duration}。"
    if before:
        return (f"已把 {slot_label(before)} 的班次从{before['host']}改为{after['host']}，"
                f"安排在 {slot_label(after)}，共 {duration}。")
    return f"已安排{after['host']} {slot_label(after)}开播，共 {duration}。"


def apply_proposal(index, changes, month):
    if not isinstance(changes, list) or not 1 <= len(changes) <= 200:
        raise Stop("请说明要新增、调整或取消哪些班次。")
    untouched = index.copy()
    updated = []
    details = []
    for change in changes:
        if not isinstance(change, dict):
            raise Stop("请重新说明要调整的班次。")
        shift_id, shift = change.get("id"), change.get("shift")
        before = None
        if shift_id is not None:
            if not isinstance(shift_id, str) or shift_id not in untouched:
                raise Stop("找不到对应的原班次，请说明主播、日期和时间。")
            before = untouched.pop(shift_id)
        if shift is None:
            if before is None:
                raise Stop("请说明要取消哪个主播的哪一天班次。")
            details.append((before, None))
            continue
        if not isinstance(shift, dict):
            raise Stop("请说明调整后的主播、日期和起止时间。")
        if shift.get("note") is None:
            shift = {**shift, "note": before["note"] if before else ""}
        after, = clean_shifts([shift], month)
        updated.append(after)
        if after != before:
            details.append((before, after))
    return clean_shifts([*untouched.values(), *updated], month), details


class Schedule:
    def __init__(self, register, folder=None):
        self.register = register
        self.folder = Path(folder) if folder is not None else output_dir(register.store)
        self.lock = threading.Lock()
        self.agent_lock = threading.Lock()
        self.undo_changes = {}
        self.today_snapshot = None

    def _path(self, month):
        return self.folder / f"直播排班-{month[:4]}年{int(month[5:])}月.xlsx"

    def _load(self, month):
        try:
            return load_month(self._path(month), month)
        except (ScheduleWorkbookError, OSError) as error:
            if isinstance(error, ScheduleWorkbookError):
                raise Stop(str(error)) from None
            raise Stop("无法打开当月排班 Excel。请检查文件权限。") from None

    def _current(self, month, requested):
        state = self._load(month)
        if requested != state["revision"]:
            raise ScheduleChanged("排班表已在其他页面或 Excel 中修改，请重新读取后再操作。")
        return state

    def _commit(self, month, state):
        try:
            state["revision"] = save_month(self._path(month), month, state)
        except ScheduleConflictError:
            raise ScheduleChanged("排班表已在其他页面或 Excel 中修改，请重新读取后再操作。") from None
        except PermissionError:
            raise Stop("排班 Excel 正被占用或无法保存。请关闭 Excel 中的当月文件后重试。") from None
        except ScheduleWorkbookError as error:
            raise Stop(str(error)) from None
        except OSError:
            raise Stop("未能保存当月排班 Excel。请检查文件夹权限后重试。") from None
        state["exists"] = True

    def _choices_path(self, month):
        return self.register.store.root / "reconciliation" / f"{month}.json"

    def _choices(self, month):
        path = self._choices_path(month)
        choices = read_json(path) if path.is_file() else {}
        if not isinstance(choices, dict):
            raise Stop("无法读取本月对账记录。")
        return choices

    def _snapshot(self, month, state):
        store = self.register.store
        source = store.original()
        key = (store.bound() or {}).get("key", "")
        recent = self.today_snapshot
        if recent and (recent.timestamp.strftime("%Y-%m") != month
                       or recent.source != source or recent.source_key != key):
            recent = None
        timestamp = local_time(month + "-01", state.get("refreshed_at"))
        if not timestamp or (source and state.get("source") and state["source"] != source):
            return recent
        if key and state.get("source_key") and state["source_key"] != key:
            return recent
        if recent and recent.timestamp >= timestamp:
            return recent
        return ActualSnapshot(timestamp, state["actuals"], state.get("source", ""),
                              state.get("source_key", ""), state.get("source_kind", ""))

    def _read_actuals(self, month):
        with self.register.lock:
            binding = self.register.store.bound()
            if not isinstance(binding, dict) or not binding.get("key"):
                raise Stop("请先在「直播登记」的「飞书设置」确认原表，再刷新实播。")
            api = self.register.api
            plan = api.plan(binding["key"])
            rows = read_actuals(api, plan, binding.get("mode"), month, binding=binding)
            snapshot = ActualSnapshot(now().replace(microsecond=0), rows, self.register.store.original(),
                                      plan.target.key, plan.target.kind)
        day = snapshot.timestamp.date().isoformat()
        if any(row["date"] > day and not row["reason"] for row in rows):
            raise Stop("飞书有实播记录的日期晚于今天，请先核对直播日期。")
        return snapshot

    def refresh_today(self, day):
        with self.lock:
            snapshot = self._read_actuals(day[:7])
            if snapshot.timestamp.date().isoformat() != day:
                raise Stop("已过零点，请重新刷新今日实播。")
            self.today_snapshot = snapshot
            return snapshot

    def _view(self, month, state):
        at = now()
        snapshot = self._snapshot(month, state)
        refreshed = snapshot.timestamp.isoformat(timespec="seconds") if snapshot else ""
        cutoff = refreshed[:10]
        actuals = [row for row in snapshot.rows if row["date"] <= cutoff] if snapshot else []
        with self.register.lock:
            receipts = [row for row in self.register.store.all() if row["state"] == "done"
                        and row["date"].startswith(month)]
        reconciliation = reconcile_days(state["shifts"], actuals, snapshot.timestamp if snapshot else None, at,
                                        choices=self._choices(month), receipts=receipts)
        daily = {day: dict.fromkeys(HOSTS, 0) for day in month_days(month)}
        total = dict.fromkeys(HOSTS, 0)
        count = 0
        for row in actuals:
            if row["seconds"] > 0 and not row["reason"] and row["host"] in HOSTS and row["date"] in daily:
                daily[row["date"]][row["host"]] += row["seconds"]
                total[row["host"]] += row["seconds"]
                count += 1
        planned = dict.fromkeys(HOSTS, 0)
        for row in state["shifts"]:
            start_at = datetime.fromisoformat(f"{row['date']}T{row['start']}").replace(tzinfo=CHINA)
            if start_at >= at:
                planned[row["host"]] += seconds_at(row["end"]) - seconds_at(row["start"])
        summary = []
        for host in HOSTS:
            target = state["targets"][host]
            remaining = None
            if refreshed and target is not None:
                target_seconds = int((Decimal(str(target)) * 3600).quantize(Decimal(1), rounding=ROUND_HALF_UP))
                remaining = max(0, target_seconds - total[host])
            summary.append({
                "host": host, "target_hours": target, "actual_seconds": total[host] if refreshed else None,
                "planned_seconds": planned[host], "remaining_seconds": remaining,
                "unplanned_seconds": max(0, remaining - planned[host]) if remaining is not None else None,
            })
        # 尚未到来的日期不显示为实播 0。实播快照可早于计算剩余班次的当前时间。
        return {
            "month": month, "today": at.date().isoformat(), "refreshed_at": refreshed,
            "revision": state["revision"], "exists": state["exists"], "path": str(self._path(month)),
            "targets": state["targets"], "shifts": state["shifts"], "summary": summary,
            "daily": [{"date": day, "actual": counts} for day, counts in daily.items() if day <= cutoff],
            "actual_count": count, "voice_available": voice_available(), "reconciliation": reconciliation,
        }

    def open(self, data):
        month = month_value(data.get("month"))
        with self.lock:
            return self._view(month, self._load(month))

    def refresh(self, data):
        month = month_value(data.get("month"))
        with self.lock:
            state = self._current(month, data.get("revision"))
            snapshot = self._read_actuals(month)
            state.update(actuals=snapshot.rows, source=snapshot.source, source_key=snapshot.source_key,
                         source_kind=snapshot.source_kind, refreshed_at=snapshot.timestamp.isoformat(timespec="seconds"))
            self._commit(month, state)
            if self.today_snapshot and self.today_snapshot.timestamp.strftime("%Y-%m") == month:
                self.today_snapshot = None
            return self._view(month, state)

    def reconcile(self, data):
        month = month_value(data.get("month"))
        key, choice = data.get("actual_key"), data.get("choice")
        if not isinstance(key, str) or not RECONCILIATION_KEY.fullmatch(key) or "choice" not in data:
            raise Stop("请先选择要核对的实播记录。")
        with self.lock:
            state = self._current(month, data.get("revision"))
            view = self._view(month, state)
            if data.get("refreshed_at") != view["refreshed_at"]:
                raise ScheduleChanged("实播快照已更新，请重新读取本月再核对。")
            for day in view["reconciliation"].values():
                actuals = [*day["extras"], *(row for shift in day["shifts"] for row in shift["actuals"])]
                actual = next((row for row in actuals if row["key"] == key), None)
                if actual:
                    break
            else:
                raise Stop("找不到这条实播记录，请重新读取本月。")
            if actual["match"] == "excluded":
                raise Stop("这条实播未计入实播工时。")
            if choice not in (None, "unplanned") and not any(slot["key"] == choice for slot in actual["candidates"]):
                raise Stop("需选择同日同主播的班次。")
            choices = self._choices(month)
            if choice is None:
                choices.pop(key, None)
            else:
                choices[key] = choice
            try:
                write_json(self._choices_path(month), choices)
            except OSError:
                raise Stop("无法保存本机对账结果，请检查文件夹权限。") from None
            return self._view(month, state)

    def save(self, data):
        month = month_value(data.get("month"))
        targets = clean_targets(data.get("targets"), month)
        shifts = clean_shifts(data.get("shifts"), month)
        with self.lock:
            state = self._current(month, data.get("revision"))
            if state["exists"] and targets == state["targets"] and shifts == state["shifts"]:
                return self._view(month, state)
            touched = shift_keys(state["shifts"]).keys() ^ shift_keys(shifts).keys()
            state.update(targets=targets, shifts=shifts)
            self._commit(month, state)
            self._forget_undos(month, touched)
            return self._view(month, state)

    def _forget_undos(self, month, touched):
        for token, (token_month, removed, added) in list(self.undo_changes.items()):
            if month == token_month and touched & (removed.keys() | added.keys()):
                self.undo_changes.pop(token)

    def _update_shifts(self, month, state, shifts, message):
        before, after = shift_keys(state["shifts"]), shift_keys(shifts)
        removed = {key: row for key, row in before.items() if key not in after}
        added = {key: row for key, row in after.items() if key not in before}
        changed_dates = sorted({row["date"] for row in (*removed.values(), *added.values())})
        state["shifts"] = shifts
        self._commit(month, state)
        self._forget_undos(month, removed.keys() | added.keys())
        token = secrets.token_urlsafe(18)
        self.undo_changes[token] = (month, removed, added)
        if len(self.undo_changes) > 24:
            self.undo_changes.pop(next(iter(self.undo_changes)))
        return {
            "kind": "updated", "message": message, "view": self._view(month, state),
            "changed_dates": changed_dates, "undo_token": token,
        }

    def delete(self, data):
        month = month_value(data.get("month"))
        value = data.get("shift")
        if not isinstance(value, dict):
            raise Stop("请在日历上选择要删除的班次。")
        selected, = clean_shifts([{field: value.get(field) for field in SHIFT_FIELDS}], month)
        with self.lock:
            state = self._current(month, data.get("revision"))
            matches = [index for index, row in enumerate(state["shifts"])
                       if all(row[field] == selected[field] for field in SHIFT_FIELDS)]
            if not matches:
                raise Stop("找不到对应的原班次，请重新读取本月排班。")
            if len(matches) > 1:
                raise Stop("排班 Excel 有重复的班次，请先核对日历中这一班的原记录。")
            shifts = state["shifts"].copy()
            removed = shifts.pop(matches[0])
            message = f"已删除{removed['host']} {slot_label(removed)}的班次。"
            return self._update_shifts(month, state, shifts, message)

    def chat(self, data):
        month = month_value(data.get("month"))
        message = chat_text(data.get("message"))
        history = chat_history(data.get("history", []))
        selection = data.get("selection") or None
        if selection is not None and selection not in month_days(month):
            raise Stop("请先在当前月份选择日期。")
        with self.lock:
            state = self._current(month, data.get("revision"))
            index = {f"s{i}": row for i, row in enumerate(state["shifts"], 1)}
            at = now()
            context = {
                "month": month, "today": at.date().isoformat(), "now": at.isoformat(timespec="seconds"),
                "selected_date": selection, "hosts": HOSTS, "summary": self._view(month, state)["summary"],
                "shifts": [{"id": key, **{field: row[field] for field in SHIFT_FIELDS}}
                           for key, row in index.items()],
            }

        if not self.agent_lock.acquire(blocking=False):
            raise Stop("排班助手正在处理上一条指令，请稍后再发。")
        try:
            shift = selected_shift(selection, message) if selection and not history else None
            if shift:
                proposal = {"kind": "edit", "changes": [{"id": None, "shift": shift}]}
            else:
                proposal = self.register.assistant.interpret_schedule(context, message, history)
        finally:
            self.agent_lock.release()

        with self.lock:
            state = self._current(month, data.get("revision"))
            if proposal["kind"] in ("clarify", "info"):
                return {"kind": proposal["kind"], "message": proposal["message"], "view": self._view(month, state)}
            if proposal["kind"] != "edit":
                raise Stop("排班助手的回复没有可识别的操作，请重试。")
            try:
                shifts, details = apply_proposal(index, proposal["changes"], month)
            except Stop as error:
                return {"kind": "clarify", "message": str(error), "view": self._view(month, state)}
            if shifts == state["shifts"]:
                return {"kind": "info", "message": "日历已是这个安排。", "view": self._view(month, state)}
            return self._update_shifts(month, state, shifts, change_message(details))

    def undo(self, data):
        month = month_value(data.get("month"))
        token = data.get("undo_token")
        with self.lock:
            state = self._current(month, data.get("revision"))
            undo = self.undo_changes.get(token) if isinstance(token, str) else None
            if undo is None or undo[0] != month:
                raise Stop("这项排班改动已无法撤销，请核对当前日历。")
            _, removed, added = undo
            current = shift_keys(state["shifts"])
            if not added.keys() <= current.keys() or removed.keys() & current.keys():
                raise Stop("相关班次已再次修改，请核对当前日历后再调整。")
            try:
                state["shifts"] = clean_shifts([*(row for key, row in current.items() if key not in added),
                                                *removed.values()], month)
            except Stop as error:
                raise Stop(f"撤销后会和当前排班冲突。{error}") from None
            self._commit(month, state)
            self._forget_undos(month, removed.keys() | added.keys())
            return {
                "kind": "updated", "message": "已撤销这次修改。", "view": self._view(month, state),
                "changed_dates": sorted({row["date"] for row in (*removed.values(), *added.values())}),
            }
