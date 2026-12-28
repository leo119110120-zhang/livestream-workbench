"""从已绑定的飞书表只读获取排班实播，不保留账号和备注。"""

import re
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from .columns import comparable, parsed_clock, parsed_day, plain
from .feishu import identifier, letter
from .fields import BY_KEY, Stop, clean_text, clock, duration_seconds, excluded_reason
from .schedule_rules import HOSTS

SCHEDULE_FIELDS = ("date", "account", "host", "start", "end", "duration", "note")


def _records(api, plan, columns):
    target = plan.target
    if target.kind == "bitable":
        for item in api._pages(api._base(target) + "/records/search", size=500,
                               body={"field_names": [col.name for col in columns]}):
            if not isinstance(item, dict) or not isinstance(item.get("fields"), dict):
                raise Stop("飞书未返回完整的实播记录，请重新刷新。")
            yield identifier(item.get("record_id")), item["fields"]
        return

    # 电子表格的值接口按范围读取，将相邻的目标列合并为一个范围。
    groups = []
    for index, column in enumerate(plan.columns, 1):
        if column not in columns:
            continue
        if groups and index == groups[-1][0] + len(groups[-1][1]):
            groups[-1][1].append(column.name)
        else:
            groups.append((index, [column.name]))
    for first in range(2, target.rows + 1, 1000):
        last = min(first + 999, target.rows)
        records = {}
        for left, names in groups:
            right = left + len(names) - 1
            for row, cells in enumerate(api._range(target, f"{letter(left)}{first}:{letter(right)}{last}"), first):
                if row > last or (cells is not None and not isinstance(cells, list)):
                    raise Stop("飞书未返回完整的实播记录，请重新刷新。")
                if cells:
                    if len(cells) > len(names):
                        raise Stop("飞书未返回完整的实播记录，请重新刷新。")
                    records.setdefault(row, {}).update(zip(names, cells))
        for row, fields in sorted(records.items()):
            yield str(row), fields


def _day(value):
    day = "" if isinstance(value, bool) else parsed_day(value)
    # 小于 1 的电子表格数值可能只是当天的钟点。
    return day if day >= "2000-01-01" else ""


def _clock(value):
    if isinstance(value, bool):
        return ""
    # 时分之后若还有秒，校验整个钟点，避免把非法秒数截成合法的时分。
    match = re.search(r"(?<!\d)\d+[:：][\d:：]+", plain(value))
    if match:
        try:
            return clock(match[0].replace("：", ":"))
        except Stop:
            return ""
    return parsed_clock(value)


def _hours(value, mode):
    if mode == "formula" and isinstance(value, dict):
        result = value.get("value")
        if value.get("type") != 2 or not isinstance(result, list) or len(result) != 1:
            return None
        value = result[0]
    if mode == "formula" and not isinstance(value, (str, int, float, Decimal)):
        return None
    text = plain(value)
    if "," in text:
        return None
    hours = comparable("duration", text)
    return hours if isinstance(hours, Decimal) and hours.is_finite() else None


def _seconds(value, mode, hours):
    if mode == "clock":
        try:
            return duration_seconds(plain(value))
        except Stop:
            return 0
    if hours is None or not 0 < hours <= 24:
        return 0
    return int((hours * 3600).to_integral_value(rounding=ROUND_HALF_UP))


def _invalid(ref, key):
    return Stop(f"飞书实播记录 {ref} 的「{BY_KEY[key].label}」缺失或无法辨认，请核对后重新刷新。")


def _actual_columns(plan, mode, binding):
    """只核对实播、排除规则和对账用到的列，不修改登记绑定。"""
    if binding is not None:
        if not isinstance(mode, str) or mode != binding.get("mode"):
            raise Stop("请核对已确认的实播时长格式。")
        # 备注或本机模式下，后来新增的平台列不能悄悄改变场次的匹配方式。
        saved = binding.get("columns") or plan.mapped
        fallback = "column" if "platform" in saved else "local"
        platform_mode = binding.get("platform_mode", fallback)
        if platform_mode not in ("column", "note", "local"):
            raise Stop("请核对直播平台的记录方式。")
        plan.platform_mode = platform_mode

    keys = SCHEDULE_FIELDS
    if plan.platform_mode == "column" or (binding is None and plan.problems_by_key.get("platform")):
        keys += ("platform",)
    plan.require_same_columns(binding, keys)
    plan.require_mode(mode)
    return {key: plan.mapped[key] for key in keys}


def read_actuals(api, plan, mode, month, *, binding=None):
    """按直播日期筛月，以飞书存储的实播时长换算秒数。"""
    if not isinstance(month, str):
        raise Stop("实播月份请使用 YYYY-MM 格式。")
    try:
        selected = date.fromisoformat(f"{month}-01")
    except ValueError:
        raise Stop("实播月份请使用 YYYY-MM 格式。") from None
    if month != selected.isoformat()[:7]:
        raise Stop("实播月份请使用 YYYY-MM 格式。")
    try:
        columns = _actual_columns(plan, mode, binding)
    except Stop as error:
        raise Stop(f"实播未刷新。{error}请到「直播登记」的「飞书设置」核对原表。") from None
    seen = set()
    actuals = []
    for ref, fields in _records(api, plan, columns.values()):
        if ref in seen:
            raise Stop("飞书实播记录编号重复，请重新刷新。")
        seen.add(ref)
        row = {key: fields.get(col.name) for key, col in columns.items()}
        day = _day(row["date"])
        if day and day[:7] != month:
            continue
        start_day = _day(row["start"])
        if not plain(row["date"]) and start_day and start_day[:7] != month:
            continue

        labels = {key: plain(row[key]) for key in ("account", "host", "note")}
        host = labels["host"]
        reason = excluded_reason(labels)
        if not reason and host and host not in HOSTS:
            reason = "主播不在排班名单"
        hours = _hours(row["duration"], mode)
        empty_row = not any(plain(row[key]) for key in ("start", "end", "account", "note"))
        duration_text = plain(row["duration"])
        zero_clock = mode == "clock" and re.fullmatch(r"0{1,2}[:：]00(?:[:：]00)?", duration_text)
        if empty_row and (not duration_text or hours == 0 or zero_clock):
            continue

        start_clock, end_clock = _clock(row["start"]), _clock(row["end"])
        seconds = _seconds(row["duration"], mode, hours)
        missing = next((key for key, value in (
            ("date", day), ("host", host), ("start", start_clock), ("end", end_clock), ("duration", seconds),
        ) if not value), None)
        if missing:
            if reason:
                continue
            raise _invalid(ref, missing)

        start = datetime.fromisoformat(f"{start_day or day} {start_clock}")
        end_day = _day(row["end"])
        end = datetime.fromisoformat(f"{end_day or start.date().isoformat()} {end_clock}")
        if not end_day and end < start:
            end += timedelta(days=1)
        actual = {
            "id": ref, "date": day, "host": host, "start": start.isoformat(sep=" "),
            "end": end.isoformat(sep=" "), "seconds": seconds, "reason": reason,
        }
        platform = plan.brief(fields)["platform"] if plan.platform_mode in ("column", "note") else ""
        if platform:
            actual["platform"] = platform
        if (platform or plan.platform_mode == "local") and (not start_day or start_day == day):
            raw_account = row["account"]
            multiple_accounts = columns["account"].kind == "multi" and isinstance(raw_account, list) and len(raw_account) != 1
            if not isinstance(raw_account, bool) and not multiple_accounts:
                try:
                    account = clean_text("account", labels["account"])
                except Stop:
                    account = ""
                if account:
                    actual["session"] = plan.session_key({
                        "date": day, "account": account, "start": start_clock, "platform": platform,
                    })
        actuals.append(actual)
    return actuals
