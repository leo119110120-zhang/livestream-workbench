"""原话带练只回填本机同一处的连续字幕，不接受助手编写的引文或数字。"""

from .materials import content
from .review_coach import solo_advice, spoken_example


def _clip(frame, lesson):
    first, last = lesson.get("first"), lesson.get("last")
    if type(first) is not int or type(last) is not int or not first <= frame["anchor"] <= last < first + 8:
        return []
    cues = [c for c in frame["cues"] if first <= c["id"] <= last]
    if [c["id"] for c in cues] != list(range(first, last+1)) or sum(len(c["text"]) for c in cues) > 160:
        return []
    return cues


def _comment(lesson, key):
    value = lesson.get(key)
    if not isinstance(value, str) or len(value) > 220:
        return ""
    value = " ".join(content(value, 220, "原话点评", optional=True).split())
    return spoken_example(value) if key in ("say", "bridge") else solo_advice(value)


def lesson_blocks(brief, result):
    choices = result.get("teaching")
    if not isinstance(choices, list):
        return []
    picks = {r["anchor"]:r for r in choices if isinstance(r, dict) and type(r.get("anchor")) is int}
    blocks = []
    for frame in brief.get("teaching_frames", []):
        lesson = picks.get(frame["anchor"], {})
        cues = _clip(frame, lesson)
        if not cues:
            continue
        keep, gap, say, bridge = (_comment(lesson, key) for key in ("keep","gap","say","bridge"))
        if not (keep or gap) or not say or not bridge:
            continue
        words = " / ".join(c["text"] for c in cues)
        blocks += [f"### {frame['time']} · {frame['kind']}", f"> 主播 {cues[0]['time']}「{words}」"]
        for label, value in (("数据变化",frame["facts"]), ("值得保留",keep), ("哪里没接上",gap),
                             ("换我来播",say), ("接回主线",bridge)):
            if value:
                blocks.append(label+"："+value)
    return ["## 原话带练",f"{brief['host']} · {brief['date']}",*blocks] if blocks else []
