"""将主播改进卡或原话带练排成适合手机阅读的 PNG。仅在本机内存中生成。"""
from datetime import date
from functools import lru_cache
from io import BytesIO
from math import pi, sin
import os
from pathlib import Path
import re
from threading import Lock

from PIL import Image, ImageDraw, ImageFont

from .fields import Stop
from .materials import content
from .reviews import HOST_NAME

WIDTH = 1080
MAX_HEIGHT = 28000
PAPER = "#faf8f2"
INK = "#132f45"
TEAL = "#08649b"
DARK = "#073c60"
MUTED = "#4a6073"
SUN = "#ffcf70"
QUOTE_BLUE = "#174f92"
SIDES = 42
LEFT = 82
RIGHT = WIDTH-LEFT
RENDER_LOCK = Lock()
LABELS = {"这场先改", "一轮怎么播", "当时数据", "你当时", "换我来播", "我会这样说", "接下来",
          "独播动作", "下播后看", "场控提醒", "复播检查"}
TEACHING_FIELD = re.compile(r"^(数据变化|值得保留|哪里没接上|换我来播|接回主线)\s*[:：　]\s*(.+)$")
TOKEN = re.compile(r"[0-9A-Za-z]+(?:(?:[.:/–-]| *→ *)[0-9A-Za-z]+)*%?|「[^」\n]{1,6}」|.", re.S)
CLOSING = "，。？！：；、”’）》】」』…,.!?:;%)]"
OPENING = "“‘（【「『《(["


@lru_cache(maxsize=32)
def _font(size, bold):
    # 只在可信的系统字体目录中查找，不接受用户提供的字体文件。
    windows = Path(os.environ.get("WINDIR", r"C:\Windows"))/"Fonts"
    choices = (windows/("msyhbd.ttc" if bold else "msyh.ttc"), windows/"msyh.ttc",
               windows/"simhei.ttf", Path("/System/Library/Fonts/PingFang.ttc"),
               Path("/usr/share/fonts/opentype/noto")/("NotoSansCJK-Bold.ttc" if bold else "NotoSansCJK-Regular.ttc"))
    for path in choices:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC)
            except OSError:
                continue
    raise Stop("本机缺少中文字体，请安装微软雅黑后重试。")


def _wrap(text, font, width):
    """保留人工换行、时间和数字，尽可能避免中文标点悬在行首。"""
    for paragraph in text.expandtabs(2).split("\n"):
        line = ""
        used = 0
        for token in TOKEN.findall(paragraph):
            parts = token if len(token)>1 and font.getlength(token)>width else (token,)
            for part in parts:
                size = font.getlength(part)
                if line and used + size > width:
                    line = line.rstrip()
                    tail = ""
                    if len(line)>1 and (part in CLOSING or line[-1] in OPENING):
                        tail = TOKEN.findall(line)[-1]
                        if font.getlength(tail)+size <= width:
                            line = line[:-len(tail)].rstrip()
                        else:
                            tail = ""
                    if line:
                        yield line
                    line = tail
                    used = font.getlength(line)
                if line or not part.isspace():
                    line += part
                    used += size
        if line.strip():
            yield line.rstrip()


def _card_title(data):
    text = data.get("markdown")
    if isinstance(text,str) and re.match(r"^\s*## 原话带练[ \t]*(?:[\r\n]|$)",text):
        return "原话带练"
    return "主播改进卡"


def _sections(data):
    host = content(data.get("host"),24,"主播名")
    if not re.fullmatch(HOST_NAME,host):
        raise Stop("请核对主播名。")
    day = data.get("date")
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except (ValueError,TypeError):
        raise Stop("请核对直播日期。") from None
    card_title = _card_title(data)
    text = content(data.get("markdown"),20000,card_title)
    first, _, rest = text.partition("\n")
    if first.strip()!="## "+card_title or re.search(r"^#{1,2}[ \t]",rest,re.M):
        raise Stop("请只选择一个章节，主播改进卡或原话带练。")
    # 兼容旧卡的「### 继续保持」等标题，手工补充的段落也要完整保留。
    sections = []
    for block in re.split(r"(?=^###\s+)",rest,flags=re.M):
        lines = [s.strip() for s in block.splitlines() if s.strip()]
        if not lines:
            continue
        title = lines.pop(0)[4:].strip() if lines[0].startswith("### ") else ""
        if not sections and lines and lines[0] == f"{host} · {day}":
            lines.pop(0)
        if lines or title:
            sections.append((title,lines))
    if not any(lines for _,lines in sections):
        raise Stop(card_title+"还没有内容。")
    return host,day,sections


class _Poster:
    """先计算每行和底色的位置，再按实测高度一次绘制，避免滚动区域截断。"""
    def __init__(self):
        self.y = 0
        self.title = "主播改进卡"
        self.shapes = []
        self.lines = []

    def box(self, left, top, right, bottom, color, radius=0):
        self.shapes.append(((left,top,right,bottom),radius,color))

    def write(self, x, mid, text, size, color, bold=False):
        self.lines.append(((x,mid),text,_font(size,bold),color))

    def paragraph(self, text, x=LEFT, size=36, color=INK, bold=False, right=RIGHT):
        font = _font(size,bold)
        line_height = round(size*1.48)
        for line in _wrap(text,font,right-x):
            if self.y+line_height>MAX_HEIGHT:
                raise Stop(f"这张卡太长，请精简{self.title}后再保存图片。")
            self.write(x,self.y+line_height//2,line,size,color,bold)
            self.y += line_height

    def header(self, host, day, title="主播改进卡"):
        self.title = title
        self.write(LEFT,68,"直播工作台   /   复盘",30,"#cee8f8",True)
        self.write(LEFT,162,title,72,"white",True)
        self.y = 228
        self.paragraph(f"{host}    ·    {day}",size=36,color="white",right=WIDTH-116)
        self.y += 48
        self.box(0,0,WIDTH,self.y,DARK)
        # 与工作台标识一致的日出和两道海浪。
        self.box(774,66,884,176,SUN,55)
        for offset,tint in ((0,"#acd9f2"),(32,"#5aaccf")):
            wave = [(x,round(156+offset-16*sin((x-716)*pi/124))) for x in range(696,990)]
            self.shapes.append((wave,-1,tint))
        self.y += 28

    def heading(self, title):
        marker = re.match(r"^((?:次日)?\d{1,2}:\d{2}(?::\d{2})?)\s*·\s*(.+)$",title)
        if marker:
            stamp, title = marker.groups()
            end = LEFT+round(_font(34,True).getlength(stamp))+44
            self.box(LEFT,self.y,end,self.y+66,TEAL,17)
            self.write(LEFT+22,self.y+32,stamp,34,"white",True)
            self.paragraph(title,end+24,43,INK,True)
        else:
            self.box(LEFT,self.y+10,LEFT+9,self.y+53,"#f3bc5f",4)
            self.paragraph(title,LEFT+30,42,DARK,True)
        self.y += 22

    def field(self, line):
        key, sep, text = line.partition("　")
        teaching = self.title=="原话带练"
        field = TEACHING_FIELD.fullmatch(line) if teaching else None
        if field:
            key, text = field.groups()
        if teaching and line.startswith(">"):
            top = self.y
            self.y += 20
            self.paragraph(line[1:].strip(),LEFT+30,38,QUOTE_BLUE,right=RIGHT-28)
            self.y += 20
            self.box(LEFT,top,RIGHT,self.y,"#eef5ff",18)
            self.box(LEFT,top+6,LEFT+7,self.y-6,"#5994db",3)
        elif line.startswith(">"):
            self.box(LEFT,self.y+5,LEFT+6,self.y+45,"#e2b85f",3)
            self.paragraph(line[1:].strip(),LEFT+24,32,MUTED)
        elif (field and key=="换我来播") or (sep and key=="我会这样说"):
            top = self.y
            self.y += 22
            self.paragraph(key,LEFT+30,31,TEAL,True)
            self.y += 8
            self.paragraph(text,LEFT+30,41,DARK,True,RIGHT-30)
            self.y += 24
            self.box(LEFT,top,RIGHT,self.y,"#fff1d5",23)
        elif field or (sep and key in LABELS):
            data_line = key in ("当时数据","数据变化")
            size = 32 if data_line else 36
            self.write(LEFT,self.y+round(size*.74),key,31,TEAL,True)
            self.paragraph(text,LEFT+179,size,MUTED if data_line else INK,key=="这场先改")
        else:
            self.paragraph(line)
        self.y += 20

    def section(self, title, lines):
        top = self.y
        self.y += 34
        if title:
            self.heading(title)
        for line in lines:
            self.field(line)
        self.y += 16
        self.shapes.insert(0,((SIDES,top,WIDTH-SIDES,self.y),28,"#fff1d5" if title=="试说一句" else "white"))
        self.y += 24

    def png(self):
        with Image.new("RGB",(WIDTH,self.y+16),PAPER) as canvas:
            draw = ImageDraw.Draw(canvas)
            for bounds, radius, color in self.shapes:
                if radius==-1:
                    draw.line(bounds,fill=color,width=10,joint="curve")
                else:
                    draw.rounded_rectangle(bounds,radius,fill=color)
            for point,line,font,color in self.lines:
                draw.text(point,line,font=font,fill=color,anchor="lm")
            output = BytesIO()
            canvas.save(output,format="PNG",compress_level=4)
            return output.getvalue()


def coach_image(data):
    host, day, sections = _sections(data)
    with RENDER_LOCK:
        poster = _Poster()
        poster.header(host,day,_card_title(data))
        for title,lines in sections:
            poster.section(title,lines)
        return poster.png()
