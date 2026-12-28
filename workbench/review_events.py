"""从已选的分钟明细提取少量可对照原话的变化。时间区间左闭右开。"""

from .fields import clock, duration_seconds
from .transcripts import seconds


def _wall(label):
    return seconds(clock(label.removeprefix("次日"))) // 60 + 1440 * label.startswith("次日")


def _label(t):
    return ("次日" if t >= 1440 else "") + f"{t // 60 % 24:02}:{t % 60:02}"


def _value(samples, t, step, span, col, *, total=False):
    """只比相邻、完整、同口径的区间。人数取采样均值，只有评论次数可求和。"""
    values = []
    for m in range(t, t + span, step):
        if m not in samples or samples[m][col] is None:
            return None
        values.append(samples[m][col])
    return sum(values) if total else round(sum(values) / len(values), 1)


def _change(name, a, b):
    return "" if a is None or b is None else f"，{name} {a:g}→{b:g}"


def _rise(online, entries):
    a, b, c = online
    if a is None or b is None or c is None:
        return "进房已增，缺完整在线对照，暂不能判断是否接住。"
    if max(b, c) - a < max(2, a * .15):
        return "进房增加，在线没有明显抬升。优先检查新观众进来时能否马上听懂卖点。"
    if c < a + .5 * (b - a):
        return "在线短暂上升，随后回吐过半增量。对照峰后讲解和进房变化，检查哪里中断了承接。"
    if entries[2] is not None and entries[2] > entries[0] * 1.2:
        return "在线抬升，后续进房也在高位。接住了部分热度，无法分清新进房和原观众留存各占多少。"
    return "后续在线仍高于起点，有承接迹象。需再看来电和有效判定。"


def _fall(a, b, x, y):
    if None in (a, b, x, y):
        return "缺完整的进房或离开对照，暂不能判断在线回落的主因。"
    less = a - b >= max(1, a * .2)
    more = y - x >= max(1, x * .2)
    if less and more:
        return "进房减少、离开增加同时出现。分开核查引流变化与主播当时的讲解。"
    if less:
        return "进房明显减少，离开未明显增加。优先核查流量来源变化，不能直接归因于主播。"
    if more:
        return "进房未明显减少，离开增加。优先回听转场前后，检查承诺是否兑现，不能仅凭曲线认定话术有问题。"
    return "进房和离开都没有足够强的单向信号，回看更早几分钟的变化。"


def _traffic(samples, step):
    # 两种采样都用五分钟等长对比，不把五分钟原值除以五或拆出虚构的分钟点。
    for t, row in samples.items():
        online, entries, leaves = [
            [_value(samples, m, step, 5, col) for m in (t-5, t, t+5)] for col in range(3)]
        a, b, c = online
        x, y, z = entries
        u, v, _ = leaves
        prefix = f"{_label(t-5)}–{_label(t)} 对比 {_label(t)}–{_label(t+5)}，每 {step} 分钟采样均值"
        facts = prefix + _change("在线", a, b) + _change("进房", x, y) + _change("离开", u, v)
        # 既要有相对变化，也要有绝对增量，避免 0→1 一类增长被当作暴涨。
        if (x is not None and y is not None and y >= 8 and y-x >= max(4, x*.4)
                and row[1] > x and row[1] >= .7*y):
            surge = facts
            if c is not None:
                surge += f"。随后 5 分钟在线均值 {c:g}"
                if z is not None:
                    surge += f"，进房 {z:g}"
            if b is not None and c is not None:
                peak = max(range(t, t+10, step), key=lambda m:samples[m][0])
                surge += f"，这 10 分钟内 {_label(peak)} 在线最高 {samples[peak][0]}"
            yield y-x, "进房突增", t, 5, surge+"。", _rise(online, entries)
        if a is None or b is None:
            continue
        if a >= 8 and a-b >= max(4, .3*a) and row[0] < a:
            yield a-b, "在线回落", t, 5, facts+"。", _fall(x, y, u, v)
        if (b >= 8 and b-a >= max(5, .5*a) and row[0] > a
                and None not in (x, y) and abs(y-x) <= max(1, x*.2)):
            yield (b-a), "在线起势", t, 5, facts+"。", (
                "进房基本平稳时，在线已明显抬升。先回听抬升前的内容，找值得下场复测的留人段落。")


def _discussion(samples, step, comments, first, stop):
    # 只比较能定位的条目。趋势中的空值一律不补。
    if comments is not None:
        minutes = {_wall(k):v for k, v in comments.items()}
        series = {m:(minutes.get(m, 0),) for m in range(first, stop)}
        unit, span, col = 1, 3, 0
    else:
        series = samples
        unit, span = step, 3 if step == 1 else 5
        col = 4 if any(r[4] is not None for r in samples.values()) else 3
    people = col == 3
    for t, row in series.items():
        if not row[col]:
            continue
        a, b = [_value(series, m, unit, span, col, total=not people) for m in (t-span,t)]
        if a is None or b is None:
            continue
        if b < 2*a or b < (2 if people else 4) or b-a < (1.5 if people else 3):
            continue
        name = "可定位评论条数" if comments is not None else (
            f"每 {unit} 分钟评论人数均值" if people else "评论条数")
        facts = f"{_label(t-span)}–{_label(t)} 对比 {_label(t)}–{_label(t+span)}，{name} {a:g}→{b:g}"
        x, y = ([_value(samples, m, step, span, 1) for m in (t-span,t)]
                if span % step == 0 else (None, None))
        facts += _change(f"每 {step} 分钟进房均值", x, y)
        if x is None or y is None:
            reason = "缺少同段进房对照，先核对评论主题和前一句提问。"
        elif y-x >= max(1, .25*x):
            reason = "进房也在增多，单看评论增长无法判断提问是否奏效。"
        else:
            reason = "进房没有同步大涨，优先回听此前的提问，核实评论是否在回答它。"
        if comments is not None:
            reason += "仅统计带时间的留言，可能不全。"
        elif not people:
            reason += "同一观众可能多次留言。"
        yield b-a, "评论集中", t, span, facts+"。", reason


def detect(trend, comment_minutes=None, *, start=None, duration=None):
    """返回开播后的分钟位置及对应观察。comment_minutes 仅接收带时间的评论次数。"""
    trend = trend or {}
    step = trend.get("detail",{}).get("minutes", 1)
    samples = {_wall(time):values for time, *values in trend.get("preview", [])}
    if step not in (1, 5) or not (samples or (comment_minutes and start and duration)):
        return []
    origin = seconds(clock(start)) if start else min(samples)*60
    length = duration_seconds(duration) if isinstance(duration, str) and duration else duration
    first = (origin+59)//60
    stop = (origin + length)//60 if length else max(samples)+step
    candidates = list(_traffic(samples, step))
    candidates.extend(_discussion(samples, step, comment_minutes, first, stop))
    # 先取每类变化最显著的一处，再选时间相隔足够远的另一轮，避免同一波刷屏。
    groups = {}
    strongest = {}
    for score, kind, t, span, facts, judgement in sorted(candidates, key=lambda item:-item[0]):
        kept = groups.setdefault(kind, [])
        if (score < .6 * strongest.setdefault(kind, score) or len(kept) >= 2
                or any(abs(t-e["at"]) < 15 for e in kept)):
            continue
        kept.append(dict(kind=kind, at=t, time=_label(t), minute=(t*60-origin)//60,
                         span=span, facts=facts, judgement=judgement))
    chosen = [events[i] for i in (0, 1) for events in groups.values() if len(events)>i][:6]
    for event in chosen:
        event.pop("at")
    return sorted(chosen, key=lambda item:item["minute"])
