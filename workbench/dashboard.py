"""Build a filtered dashboard view from the local review and lead snapshots."""

import re

from .dashboard_data import _measures, summarize
from .fields import Stop, now


FILTERS = ("platform", "host", "account")
MONTH = re.compile(r"20[0-9]{2}-(0[1-9]|1[0-2])")
SESSION_FIELDS = ("date", "start", "host", "account", "platform", "actual_key")
SESSION_METRICS = ("duration_seconds", "views", "peak", "gross", "yes", "pending")


def _session(row, leads):
    values = _measures(row, leads)
    return {**{field: row.get(field) or "" for field in SESSION_FIELDS},
            **{field: values[field] for field in SESSION_METRICS}}


def overview(reviews, data):
    month = data.get("month")
    if month is not None and (not isinstance(month, str) or not MONTH.fullmatch(month)):
        raise Stop("请选择有效的看板月份。")
    filters = {field: data.get(field) for field in FILTERS}
    if any(value is not None and not isinstance(value, str) for value in filters.values()):
        raise Stop("请选择有效的平台、主播和直播账号。")

    snapshot = reviews.history.snapshot()
    rows = snapshot["rows"]
    lead_batch = reviews.leads.dashboard_counts(rows)
    leads = lead_batch["totals"] if lead_batch is not None else None
    current = now().strftime("%Y-%m")
    available = {row["date"][:7] for row in rows}
    if month is None:
        month = max(available, default=current)

    monthly = [row for row in rows if row["date"].startswith(month + "-")]
    options = {}
    for field in FILTERS:
        labels = {row.get(field) or "" for row in monthly}
        options[field] = sorted(labels, key=lambda label: (not label, label))
    filtered = [row for row in monthly if all(value is None or (row.get(field) or "") == value
                                              for field, value in filters.items())]
    filtered.sort(key=lambda row: (row["date"], row["start"]), reverse=True)
    return {
        **summarize(filtered, leads),
        "month": month,
        "months": sorted(available | {current, month}, reverse=True),
        "updated": snapshot["updated"],
        "leads_updated": lead_batch["updated"] if lead_batch is not None else "",
        "options": options,
        "rows": [_session(row, leads) for row in filtered],
    }
