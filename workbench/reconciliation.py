"""按同日、同主播与时间区间对照计划班次和飞书实播。"""

import re
from collections import Counter, defaultdict
from datetime import date, datetime, time

from .columns import digest
from .fields import CHINA
from .schedule_rules import HOSTS


RECONCILIATION_KEY = re.compile(r"[0-9a-f]{64}")


def local_time(day, value):
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = (datetime.fromisoformat(value) if len(value) > 8
                  else datetime.combine(date.fromisoformat(day), time.fromisoformat(value)))
    except ValueError:
        return None
    return moment.astimezone(CHINA) if moment.tzinfo else moment.replace(tzinfo=CHINA)


def _clock(moment):
    return moment.strftime("%H:%M:%S") if moment else ""


def _unique_key(parts, seen):
    key = digest(parts)
    seen[key] += 1
    return digest([key, seen[key]]) if seen[key] > 1 else key


def _receipt_id(row, start, receipts, session_is_unique):
    if row.get("receipt_id"):
        return row["receipt_id"]
    eligible = [receipt for receipt in receipts.get((row["date"], row["host"], _clock(start)[:5]), ())
                if not row.get("platform") or row["platform"] == receipt["platform"]]
    session = row.get("session")
    if session and session_is_unique:
        exact = [receipt for receipt in eligible if receipt.get("session") == session]
        if len(exact) == 1:
            return exact[0]["id"]
    ref = row["id"]
    if ref and not ref.isdecimal():
        exact = [receipt for receipt in eligible if receipt.get("ref") == ref]
        if len(exact) == 1:
            return exact[0]["id"]
    return ""


def _shift_state(shift, start, end, refreshed, at, flagged):
    if flagged and at >= start:
        return "needs_check"
    if shift["actuals"]:
        return "matched"
    if at < start:
        return "upcoming"
    if at < end:
        return "in_progress"
    return "pending_actual" if refreshed and refreshed >= end else "refresh_needed"


def reconcile_days(shifts, actuals, refreshed, at, *, choices=None, receipts=()):
    """每条实播至多归到一个班次。计入工时沿用实播口径。"""
    choices = choices or {}
    days = defaultdict(lambda: {"shifts": [], "extras": []})
    slots = defaultdict(list)
    shift_keys = Counter()
    for shift in shifts:
        day, host = shift["date"], shift["host"]
        start, end = (local_time(day, shift[field]) for field in ("start", "end"))
        if not start or not end or end <= start:
            continue
        key = _unique_key(["shift", day, host, _clock(start), _clock(end)], shift_keys)
        slot = {"key": key, "date": day, "host": host, "start": _clock(start), "end": _clock(end),
                "planned_seconds": int((end - start).total_seconds()), "actuals": []}
        days[day]["shifts"].append(slot)
        slots[day, host].append((slot, start, end))

    actual_keys = Counter()
    sessions = Counter(row.get("session") for row in actuals)
    receipt_index = defaultdict(list)
    for receipt in receipts:
        minute = _clock(local_time(receipt["date"], receipt["start"]))[:5]
        receipt_index[receipt["date"], receipt["host"], minute].append(receipt)
    flagged = set()
    for row in actuals:
        day, host, ref = row["date"], row["host"], row["id"]
        start, end = (local_time(day, row[field]) for field in ("start", "end"))
        unique_session = sessions[row.get("session")] == 1
        identity = row["session"] if ref.isdecimal() and row.get("session") and unique_session else ref
        key = _unique_key(["actual", day, host, start.isoformat() if start else "", identity], actual_keys)
        seconds = row["seconds"] if row["seconds"] > 0 else None
        source = row.get("source", "feishu")
        reason = row["reason"] or ("主播不在排班名单" if host not in HOSTS else "")
        if not seconds and source == "feishu":
            reason = reason or "实播时长待核对"
        candidates = slots[day, host] if not reason else []
        overlaps = [slot for slot, left, right in candidates
                    if start and end and start < end and start < right and left < end]
        allowed = [slot for slot, _, _ in candidates]
        choice = choices.get(key) if source == "feishu" and not reason else None
        match = next((slot for slot in allowed if slot["key"] == choice), None)
        if match is None and choice != "unplanned":
            choice = None
            if len(overlaps) == 1:
                match = overlaps[0]
        status = "matched" if match is not None else "unplanned"
        if reason:
            status = "excluded"
        elif match is None and choice is None and allowed:
            status = "ambiguous" if len(overlaps) > 1 else "outside_time"
            flagged.update(slot["key"] for slot in (overlaps or allowed))
        actual = {
            "key": key, "id": ref, "date": day, "host": host, "start": _clock(start), "end": _clock(end),
            "overnight": bool(start and end and start.date() != end.date()), "seconds": seconds,
            "credited_seconds": 0 if reason else seconds if source == "feishu" else None,
            "platform": row.get("platform", ""), "reason": reason, "match": status,
            "source": source, "choice": choice, "receipt_id": _receipt_id(row, start, receipt_index, unique_session),
            "candidates": [{field: slot[field] for field in ("key", "host", "start", "end")} for slot in allowed],
        }
        if match is None:
            days[day]["extras"].append(actual)
        else:
            match["actuals"].append(actual)

    for group in slots.values():
        for shift, start, end in group:
            shift["actuals"].sort(key=lambda row: row["start"])
            shift["state"] = _shift_state(shift, start, end, refreshed, at, shift["key"] in flagged)
            for field in ("seconds", "credited_seconds"):
                known = [row[field] for row in shift["actuals"] if row[field] is not None]
                shift["actual_seconds" if field == "seconds" else field] = sum(known) if known else None
    for day in days.values():
        day["extras"].sort(key=lambda row: (row["start"], row["host"]))
    return dict(days)
