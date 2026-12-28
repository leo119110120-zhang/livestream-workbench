"""本机按开播后整分钟比对来电与前文。仅返回整场匿名对照，不返回时间点或原句。"""
import re


LAGS = ((1, 5), (6, 15), (16, 30))
# 单独出现「贴片」「管家」或「截图」不足以说明主播在引导咨询。
CONTACT = re.compile(
    r"(?:联系|咨询|找|问问?|加).{0,4}管家|给.{0,4}管家打|拨打|打(?:个|这个|一下)?电话|"
    r"打过来|联系我们|(?:拨|打).{0,6}(?:号码|热线|红色数字)|(?:想|可以|来|帮您|找我)报个?名"
)
NEGATIVE = re.compile(r"(?:别|不要|无需|不用|不能|不必|不需要|没必要).{0,5}$")
THEMES = {
    "人数或住期": re.compile(r"几个人|几位|住多久|住多长|住几天|一个人|两个人|半个月|住一个月"),
    "费用": re.compile(r"多少钱|价格|费用|收费|总价|价钱|花费|每人每天"),
    "房型": re.compile(r"两室|套房|房间|房型|户型|独卫|单间"),
    "餐饮": re.compile(r"三餐|吃什么|小碗菜|食堂|餐厅|自助餐"),
    "出行": re.compile(r"高铁|接站|接送|火车|班车|发车"),
}


def _signals(lines, length):
    # 每分钟每类信号只记一次。保留有字幕但没命中关键词的分钟，区别于缺稿。
    signals = {}
    for at, item in lines:
        text = item.get("text", "").strip()
        if not text or not 0 <= at < length:
            continue
        found = signals.setdefault(at // 60, set())
        if any(not NEGATIVE.search(text[:m.start()]) for m in CONTACT.finditer(text)):
            found.add("咨询引导")
        found.update(name for name, pattern in THEMES.items() if pattern.search(text))
    return signals


def _windows(signals, end, near, far):
    """滚动对照与来电用同一批可比锚点。来电当分钟一律不计。"""
    for anchor in range(far, end):
        earlier = range(anchor - far, anchor - near + 1)
        if all(m in signals for m in earlier):
            yield anchor, set().union(*(signals[m] for m in earlier))


def lag_summary(counts, lines, length, continuous):
    """按条数统计所有匹配进电。每档分母独立，仅与本档的全场滚动比例比较。"""
    calls = (counts or {}).get("call_minutes")
    if not continuous or not calls or not length:
        return ""
    end = (length + 59) // 60
    if (any(type(m) is not int or not 0 <= m < end or type(n) is not int or n < 1
            for m,n in calls.items()) or sum(calls.values()) != counts.get("gross")):
        return ""
    signals = _signals(lines, length)
    comparisons, topics, usual = [], [], []
    small = False
    for near, far in LAGS:
        windows = dict(_windows(signals, end, near, far))
        eligible = calls.keys() & windows.keys()
        total = sum(calls[m] for m in eligible)
        if not total:
            continue
        small |= len(eligible) < 5
        label = f"{near}–{far} 分钟"
        for name in ("咨询引导", *THEMES):
            seen = {m for m, kinds in windows.items() if name in kinds}
            hits = sum(calls[m] for m in seen & eligible)
            rate = hits / total
            base = len(seen) / len(windows)
            line = f"{label}{name} {hits}/{total}（{rate:.0%}，全场同档 {base:.0%}）"
            if name == "咨询引导":
                comparisons.append(line)
                usual.append(base)
            elif len(eligible) >= 5 and len(seen & eligible) >= 3 and rate - base >= 0.1:
                # 只挑一个值得回听的题材，避免把同一分钟的多通电话当作多次验证。
                topics.append((rate - base, line))
    if not comparisons:
        return ""
    note = "来电前 " + "，".join(comparisons) + "。"
    if min(usual) >= 0.8:
        note += "引导本来就频繁，单看出现过引导难以区分。"
    if topics:
        note += "可回听来电前 " + max(topics, key=lambda x:x[0])[1] + "。"
    note += "只对比同档滚动窗口，缺稿、开头不足和来电当分钟不计。"
    if small:
        note += "部分时段样本少。"
    return note + "关键词共现不能证明促成来电。"
