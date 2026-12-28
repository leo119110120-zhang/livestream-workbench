"""汇总当天班次、飞书实播、登记回执和复盘待办。"""

from datetime import timedelta

from .fields import Stop, duration_seconds, excluded_reason, now
from .reconciliation import local_time, reconcile_days
from .register import summary
from .schedule_excel import _plan_band
from .schedule_rules import HOSTS


def _actuals(day):
    yield from day["extras"]
    for shift in day["shifts"]:
        yield from shift["actuals"]


def _new_receipt(receipt, day):
    details = receipt.get("review", {})
    start = local_time(day, receipt["start"])
    duration = details.get("duration", "")
    seconds = duration_seconds(duration) if duration else 0
    end = start + timedelta(seconds=seconds) if start and seconds else None
    return {
        "id": receipt.get("ref", ""), "receipt_id": receipt["id"], "date": day, "host": receipt["host"],
        "session": receipt.get("session", ""), "platform": receipt["platform"], "source": "receipt",
        "start": start.isoformat() if start else "", "end": end.isoformat() if end else "",
        "seconds": seconds, "reason": details.get("exclusion", excluded_reason({
            "host": receipt["host"], "account": details.get("account", ""),
        })),
    }


def _day_tasks(day, shifts, rows, timestamp, at, choices, receipts, drafts, reviews):
    options = {"choices": choices, "receipts": receipts}
    tasks = reconcile_days(shifts, rows, timestamp, at, **options).get(day, {"shifts": [], "extras": []})
    linked = {actual["receipt_id"] for actual in _actuals(tasks)}
    new = [_new_receipt(receipt, day) for receipt in receipts if receipt["id"] not in linked
           and (not timestamp or (received := local_time(day, receipt["updated"])) and received >= timestamp)]
    if new:
        tasks = reconcile_days(shifts, [*rows, *new], timestamp, at, **options)[day]

    reviewed = {}
    for item in reviews:
        for binding in ("session_id", "actual_key"):
            if item.get(binding):
                reviewed.setdefault((item["host"], item[binding]), item["id"])
    for actual in _actuals(tasks):
        actual["review_id"] = (reviewed.get((actual["host"], actual["receipt_id"]))
                               or reviewed.get((actual["host"], actual["key"]), ""))

    for shift in tasks["shifts"]:
        shift["drafts"] = []
    tasks["drafts"] = []
    for draft in drafts:
        start = local_time(day, draft["start"])
        matches = [shift for shift in tasks["shifts"] if draft["date"] == day and start
                   and draft["host"] == shift["host"]
                   and shift["start"] <= start.strftime("%H:%M:%S") < shift["end"]]
        if len(matches) == 1:
            matches[0]["drafts"].append(draft)
        else:
            tasks["drafts"].append(draft)
    return tasks


class Today:
    def __init__(self, register, schedule, reviews):
        self.register = register
        self.schedule = schedule
        self.reviews = reviews

    def open(self):
        return self._view(now())

    def refresh(self, data):
        try:
            snapshot = self.schedule.refresh_today(now().date().isoformat())
        except Stop as error:
            return self._view(now(), message=str(error))
        return self._view(now(), live=snapshot)

    def _view(self, at, *, live=None, message=None):
        day = at.date().isoformat()
        state = {}
        schedule_error = None
        month = day[:7]
        with self.schedule.lock:
            try:
                state = self.schedule._load(month)
            except Stop as error:
                schedule_error = str(error)
            snapshot = self.schedule._snapshot(month, state)
            choices = self.schedule._choices(month)
        if state and not state["exists"]:
            schedule_error = "还没有本月排班，请到直播排班查看。"
        shifts = [row for row in state.get("shifts", []) if row["date"] == day and row["host"] in HOSTS]
        with self.register.lock:
            entries = self.register.store.all()
        drafts = [summary(row) for row in entries if row["state"] in {"draft", "pending"}]
        receipts = [row for row in entries if row["state"] == "done" and row["date"] == day]
        review_items = self.reviews.for_day(day)

        rows = []
        totals = None
        timestamp = snapshot.timestamp if snapshot else None
        if timestamp and timestamp.date().isoformat() == day:
            rows = [row for row in snapshot.rows if row["date"] == day]
            counted = [row for row in rows if row["host"] in HOSTS and not row["reason"] and row["seconds"] > 0]
            totals = {"sessions": len(counted), "seconds": sum(row["seconds"] for row in counted),
                      "hosts": len({row["host"] for row in counted})}
        tasks = _day_tasks(day, shifts, rows, timestamp, at, choices, receipts, drafts, review_items)

        source = "live" if snapshot and snapshot is live else "cached" if snapshot else "unavailable"
        source_info = {"state": source, "refreshed_at": timestamp.isoformat(timespec="seconds") if timestamp else None}
        if message:
            source_info["message"] = message
        elif totals is None:
            source_info["message"] = "请手动刷新以读取今日飞书实播。"

        reviews = [{key: item[key] for key in ("id", "date", "host", "title", "version")} for item in review_items]
        result = {
            "date": day, "tasks": tasks, "totals": totals, "source": source_info,
            "shifts": [{"host": row["host"], "start": row["start"], "end": row["end"],
                        "slot": _plan_band(local_time(day, row["start"]).time()), "seconds": row["planned_seconds"]}
                       for row in tasks["shifts"]],
            "actuals": sorted(({key: row[key] for key in ("host", "start", "end", "seconds")}
                               for row in _actuals(tasks) if row["source"] == "feishu" and row["credited_seconds"]),
                              key=lambda row: (row["start"], row["host"])),
            "pending": {"count": len(drafts), "reconcile": sum(row["state"] == "pending" for row in drafts),
                        "items": drafts},
            "reviews": {"count": len(reviews), "items": reviews},
        }
        if schedule_error:
            result["schedule_error"] = schedule_error
        return result
