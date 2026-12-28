"""从可对齐的脱敏原稿中挑教学片段。只描述同期观察，不从曲线倒推原因。"""

import re
from statistics import mean

from .review_coach import _stamp, _time
from .transcripts import hms


CITY = re.compile(r"哪[座个]?(?:城市|地方|省|市)|(?:您|你|来自|家在|住在).{0,5}哪[里儿]|城市.{0,6}(?:打|说|发)")
FOLLOW = re.compile(r"点.{0,7}关注|关[注註](?:一下|起来|我|主播)|加个?关注")
EXIT = re.compile(r"退出(?:去|咱们?|这个|一下|咱们的)?直播间|离开(?:这个)?直播间|退出去|先退一下|退直播间")
NOT_EXIT = re.compile(r"别|不(?:必|要|用|能|急|需要)|无需|没必要|有人|好多人|刚才|已经|都没听|怎么就|为什么")
INTEREST = re.compile(r"毛笔|书法|国画|画画|钓鱼|摄影|太极|下棋|唱歌|跳舞|乒乓球|羽毛球|打牌|麻将")
PERSONAL = re.compile(r"喜欢|爱好|擅长|爱[写画唱跳打钓]|会[写画唱跳打]|您[也想会要]|有人|有没有|吗|[？?]|毛笔|书法")
SCENE = re.compile(r"景色|美景|风景|海景|日出|海边|大海|视频(?!号)|画面|镜头|漂亮|美不美")
SHOW = re.compile(r"看过来|看这里|看这儿|[给带]你们?看|[给带]您看|看一[眼下]|大家看|看[看下]|请看|我放|放一段|看.{0,3}(?:视频(?!号)|画面|镜头)")
EXPENSIVE = re.compile(r"我(?:自[己个])?.{0,5}觉[得着].{0,3}贵|自己.{0,4}嫌贵|确实.{0,2}贵|太贵了|这个价格.{0,3}贵")
COUPON = re.compile(r"券|优惠[卷劵]|折上折")
UNCERTAIN = re.compile(r"不(?:太|是很|能)?(?:知道|清楚|确定|好说)|没法说|大概|具体.{0,6}(?:管家|给您说|问他|找他)|让.{0,4}给您[说算]")
ACTIVITY = re.compile(r"插花|手工|蚕丝扇|棋牌|台球|健身|唱歌|跳舞|乒乓球|羽毛球")
TEMPERATURE = re.compile(r"室内|室外|屋里|屋外|外面|房间里")
COMFORT = re.compile(r"冷|暖|热|[十百零一二三四五六七八九两\d]度|凉")
VALUE = {
    "吃": re.compile(r"自助餐|小碗菜|口味|三餐|食堂|厨师|热乎"),
    "住": re.compile(r"两室|一厅|套房|飘窗|独卫|平米|平方米|洗衣机"),
    "玩": ACTIVITY,
    "出行": re.compile(r"接站|接送|高铁|发车|大巴"),
    "体验安排": re.compile(r"三天两晚|免费考察|体验[几一两三四五六七八九\d]天"),
    "费用": re.compile(r"不加价|多少钱一[天晚]|[零一二三四五六七八九十百千万两\d]{3,}(?:块|元)|只需要.{0,5}[十百千]"),
}


def _comparison(t, samples, start, end, step):
    """取话语两侧最近完整采样。排除跨过该句的时间格；缺格不跳过、不补零。"""
    missing = "没有可用的分时数据，无法比较这句话前后的变化。"
    if not samples or step not in (1, 5):
        return missing
    width = step*60
    before = t - (t - min(samples)) % width
    after = before if before == t else before + width
    n = min(3 if step == 1 else 1, (before-start)//width, (end-after)//width)
    if n < 1:
        return "开播或下播附近，缺少等长的前后采样，不能判断这句话的效果。"
    left = range(before-n*width, before, width)
    right = range(after, after+n*width, width)
    if any(k not in samples for k in (*left, *right)):
        return "前后采样有缺口，无法作等长对照。"
    changes, absent = [], []
    for col, name in enumerate(("在线", "进房", "离开")):
        if any(len(samples[k]) <= col or samples[k][col] is None for k in (*left, *right)):
            absent.append(name)
        else:
            a,b = [round(mean(samples[k][col] for k in side), 1) for side in (left, right)]
            changes.append(f"{name} {a:g}→{b:g}")
    if not changes:
        return missing
    if absent:
        changes.append("、".join(absent)+"缺数")
    period = f"{_time(left.start)}–{_time(left.stop)} 与 {_time(right.start)}–{_time(right.stop)}"
    unit = "每分钟均值" if step == 1 else "5 分钟采样值"
    return period+"，"+unit+"，"+"，".join(changes)+"。"


def _prior(lines, i):
    """提示可回听的前文，不把提到某个词等同于说清了价值。"""
    found = set()
    for j in range(i-1, -1, -1):
        if lines[i][0]-lines[j][0] > 180:
            break
        found.update(k for k, rx in VALUE.items() if rx.search(lines[j][1]["text"]))
    if found:
        return "此前 3 分钟内的字幕提到"+"、".join(k for k in VALUE if k in found)+"，需核实是否讲清具体好处。"
    return "此前 3 分钟内的可用字幕未识别到具体卖点，需回听确认。"


def _context(lines, i, j, exit_cue):
    """保留核心句和与之相连的上下文，绝不拼接远处的原话。"""
    a, b = min(i,j), max(i,j)
    size = sum(len(c["text"]) for _,c in lines[a:b+1])
    for _ in range(6 if exit_cue else 4):
        for k in (a-1, b+1):
            if not 0 <= k < len(lines) or b-a >= 14:
                continue
            if exit_cue and k>i+2:
                continue
            t, item = lines[k]
            if size + len(item["text"]) > 360 or abs(t-lines[i][0]) > 40:
                continue
            if min(abs(lines[a][0]-t),abs(lines[b][0]-t)) > 12:
                continue
            a,b = min(k,a), max(k,b)
            size += len(item["text"])
    return [item for _,item in lines[a:b+1]]


def teaching_frames(lines, start, length, series, step):
    """lines 来自 _utterances，已对齐并脱敏。返回证据候选，不按命中词给主播判错。"""
    lines = [(t,c) for t,c in lines if 0 <= t < length and c.get("text")]
    if not lines:
        return []
    samples = {_stamp(wall):row for wall,*row in series or []} if step in (1,5) else {}
    samples = {m:r for m,r in samples.items() if start <= m and m+step*60 <= start+length}
    online = {m:r[0] for m,r in samples.items() if r and r[0] is not None}
    peak = max(online, key=online.get) if online and max(online.values()) > min(online.values()) else None
    words = [c["text"] for _,c in lines]
    def near(i, pattern, margin=12):
        # 两个关键词即使在相邻字幕里也要核对真实间距。
        hits = [j for j in range(max(0,i-10), min(len(lines),i+11))
                if abs(lines[j][0]-lines[i][0]) <= margin and pattern.search(words[j])
                and sum(map(len, words[min(i,j):max(i,j)+1])) <= 320]
        return min(hits, key=lambda j:abs(lines[j][0]-lines[i][0]), default=None)

    options = {}
    def offer(kind, priority, i, j=None, note=""):
        if kind not in options or priority > options[kind][0]:
            options[kind] = priority, i, i if j is None else j, note

    exits = []
    prior_temp = None
    for i, text in enumerate(words):
        if CITY.search(text):
            j = near(i, FOLLOW, 30)
            if j is not None:
                offer("问城市和求关注的理由", 95, i, j)
            else:
                offer("问城市后怎么接", 45, i)
        if FOLLOW.search(text):
            offer("关注后能得到什么", 44, i)
        split_negative = (i > 0 and lines[i][0]-lines[i-1][0] <= 5
                          and re.search(r"(?:别|不(?:必|要|用|能|急|需要)|无需|没必要)(?:急着|马上|现在)?$", words[i-1]))
        if any(not NOT_EXIT.search(text[max(0,m.start()-10):m.start()])
               and not (m.start() < 2 and split_negative) for m in EXIT.finditer(text)):
            exits.append(i)
        if INTEREST.search(text) and PERSONAL.search(text):
            targeted = bool(re.search(r"毛笔|书法|您|喜欢.+吗|有没有|你.{0,6}[啊呀吧？?]", text))
            offer("把个人兴趣带给全场", 90 if targeted else 40, i)
        if SCENE.search(text):
            j = near(i, SHOW)
            if j is not None:
                offer("带观众看画面", 85 if "看过来" in words[j] else 78, j, i)
        match = EXPENSIVE.search(text)
        if match and not re.search(r"嫌|不|没|您说|你说", text[max(0,match.start()-5):match.start()+1]):
            offer("说贵之前先算清价值", 80 if "我" in match[0] else 56, i)
        if COUPON.search(text):
            j = near(i, UNCERTAIN, 16)
            if j is not None:
                priority = 84 if re.search(r"不知|不太|不清楚|不确定", words[j]) else (
                    76 if re.search(r"大概|具体", words[j]) else 60)
                offer("券额和到手价能否说清", priority, j, i)
        if ACTIVITY.search(text):
            offer("把活动清单讲成体验", 30, i)
        if TEMPERATURE.search(text):
            j = near(i, COMFORT)
            if j is not None:
                offer("室内外冷暖要分开说", 35, i, j)
                if prior_temp is not None:
                    lo,hi = min(prior_temp,i,j),max(prior_temp,i,j)
                    context = "".join(words[lo:hi+1])
                    if (hi-lo<=10 and lines[hi][0]-lines[lo][0]<=30 and len(context)<=320
                            and re.search(r"室内|屋里|房间里",context) and re.search(r"室外|屋外|外面",context)):
                        offer("室内外冷暖要分开说", 49, lo, hi)
                prior_temp = min(i,j)

    if exits:
        i = exits[0]
        offer("首次引导离场", 100, i, note=_prior(lines,i))
        if peak is not None:
            later = [j for j in exits[1:] if lines[j][0]-lines[i][0] >= 60
                     and abs(start+lines[j][0]-peak) <= 300]
            if later:
                j = min(later, key=lambda k:abs(start+lines[k][0]-peak))
                note = f"{_time(peak)} 在线快照最高 {online[peak]} 人。"+_prior(lines,j)
                offer("高峰附近引导离场", 99, j, note=note)
    if "问城市和求关注的理由" in options:
        options.pop("问城市后怎么接", None)
        options.pop("关注后能得到什么", None)
    price, voucher = "说贵之前先算清价值", "券额和到手价能否说清"
    if price in options and voucher in options:
        i = options[price][1]
        _, j, k, _ = options[voucher]
        lo, hi = min(i,j,k), max(i,j,k)
        if hi-lo <= 12 and lines[hi][0]-lines[lo][0] <= 35 and sum(map(len,words[lo:hi+1])) <= 320:
            options.pop(price)
            options.pop(voucher)
            offer("说贵和券额含糊的风险", 84, lo, hi)
    frames = []
    for kind, (_, i, j, note) in sorted(options.items(),key=lambda kv:-kv[1][0]):
        at, anchor = lines[i]
        if any(f["anchor"] == anchor["id"] for _,f in frames):
            continue
        t = start + at
        time = ("次日" if t >= 86400 else "") + hms(t % 86400)
        frames.append((at, dict(kind=kind,time=time,anchor=anchor["id"],cues=_context(lines,i,j,"离场" in kind),
                                facts=note+_comparison(t,samples,start,start+length,step))))
        if len(frames)==6:
            break
    return [f for _,f in sorted(frames,key=lambda pair:pair[0])]
