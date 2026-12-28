"""Calculate monthly dashboard metrics from the selected history rows."""

from collections import defaultdict

from .fields import METRICS, Stop, clock, duration_seconds


TRAFFIC_FIELDS = ("views", "peak", "followers", "net_followers", "comments")
LEAD_FIELDS = ("gross", "yes", "pending", "focus", "weighted")
MEASURE_FIELDS = (*TRAFFIC_FIELDS, "duration_seconds", *LEAD_FIELDS)


def _count(value, *, signed=False):
    if type(value) is int and (value >= 0 or signed):
        return value
    return None


def _measures(row, leads):
    raw = row.get("metrics") or {}
    values = {key: _count(raw.get(METRICS[key].label), signed=key == "net_followers")
              for key in TRAFFIC_FIELDS}
    try:
        values["duration_seconds"] = duration_seconds(row.get("duration") or "")
    except (Stop, AttributeError):
        values["duration_seconds"] = None

    if leads is None:
        lead_values = {"gross": raw.get(METRICS["leads"].label), "yes": raw.get("有效线索")}
    else:
        lead_values = leads.get(row.get("actual_key")) or {}
    values.update({key: _count(lead_values.get(key)) for key in LEAD_FIELDS})
    return values


def _ratio(rows, numerator, denominator, multiplier):
    pairs = [(row[numerator], row[denominator]) for row in rows
             if row[numerator] is not None and row[denominator] is not None]
    divisor = sum(value for _, value in pairs)
    value = round(multiplier * sum(value for value, _ in pairs) / divisor, 2) if divisor else None
    return value, len(pairs)


def _summary(rows, company):
    coverage = {}
    result = {"sessions": len(rows), "coverage": coverage}
    for key in MEASURE_FIELDS:
        known = [row[key] for row in rows if row[key] is not None]
        coverage[key] = len(known)
        if key == "peak":
            result[key] = max(known, default=None)
        else:
            result[key] = sum(known) if known else None

    views_count = coverage["views"]
    result["avg_views"] = round(result["views"] / views_count, 2) if views_count else None
    coverage["avg_views"] = views_count
    result["gross_per_1000_views"], coverage["gross_per_1000_views"] = _ratio(rows, "gross", "views", 1000)
    result["views_per_hour"], coverage["views_per_hour"] = _ratio(rows, "views", "duration_seconds", 3600)

    consistent = [row for row in rows if row["yes"] is not None and row["gross"] is not None
                  and row["yes"] <= row["gross"] and (not company or row["pending"] is not None)]
    result["valid_rate"], coverage["valid_rate"] = _ratio(consistent, "yes", "gross", 100)
    if company and result["pending"]:
        result["valid_rate"] = None
    return result


def _start_hour(row):
    try:
        return clock(row.get("start") or "")[:2] + ":00"
    except (Stop, TypeError):
        return ""


def summarize(rows, leads=None):
    """Return totals and breakdowns with known-session coverage for each metric.

    Each rate combines only sessions providing both of its inputs. An empty
    company mapping leaves leads unknown. Passing None uses registration data.
    """
    company = leads is not None
    dimensions = ("date", "host", "account", "platform", "start_hour")
    groups = {field: defaultdict(list) for field in dimensions}
    measures = []
    for row in rows:
        values = _measures(row, leads)
        measures.append(values)
        for field in dimensions[:-1]:
            groups[field][row.get(field) or ""].append(values)
        groups["start_hour"][_start_hour(row)].append(values)

    result = {"total": _summary(measures, company), "lead_source": "company" if company else "registration"}
    for field, breakdown in groups.items():
        result[f"by_{field}"] = [{"key": key, **_summary(breakdown[key], company)}
                                 for key in sorted(breakdown, key=lambda label: (not label, label))]
    return result
