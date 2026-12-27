"""界面用的配色、控件和弹窗。页面内容和操作在 tui.py。

每种颜色只管一件事：lavender 标题和视频（iris 是它深一档，相邻的视频源用来区分），glacier 音频，orchid 按键正在作用的地方（指针、箭头、光标、当前按钮），
mint 当前的值、已勾选、完成，amber 需要注意，coral 错误和削波。
"""

import os
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from rich.cells import cell_len, set_cell_size
from rich.style import Style
from rich.text import Text
from textual.binding import Binding
from textual.color import Color
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.geometry import Region
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widget import Widget
from textual.widgets import Button, DirectoryTree, Input, Label, Static

from . import lang, levels, settings, wave
from .ffmpeg import BootlegError
from .lang import T
from .levels import clip_spots
from .project import IMAGES, ORIGINALS, TRACK_NAMES
from .windows import WINDOWS, drives, split_paths

MEDIA = {
    ".mkv", ".mp4", ".mov", ".m4v", ".mts", ".m2ts", ".ts", ".avi", ".webm", ".toml",
    ".wav", ".flac", ".mp3", ".m4a", ".aac", ".aif", ".aiff", ".ogg", ".opus", ".wma", ".w64",
}
MARGIN = 8  # 绘图区左侧留给名称的宽度
INDENT = 4  # 参数行左侧留给竖条和指针的宽度
GLYPHS = {"mint": "✓", "amber": "!", "coral": "✗", "glacier": "•"}  # 各种状态的记号
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

PALETTES = {
    "dark": dict(canvas="#141318", surface="#1E1C25", line="#393442", text="#EAE6F0", secondary="#A19BAE",
                 muted="#706A7E", lavender="#B69CFF", iris="#8E78CC", orchid="#F18BC3", mint="#82D8B5", amber="#E9BF80",
                 coral="#F08091", glacier="#8DBCE8", sel="#2A2635", ink="#141318"),
    "light": dict(canvas="#F7F4EF", surface="#EDE9E5", line="#D5CEDA", text="#312B3A", secondary="#5F576B",
                  muted="#82798C", lavender="#7952BD", iris="#5B3A96", orchid="#B44483", mint="#287D60", amber="#94621C",
                  coral="#B94259", glacier="#386DA5", sel="#E9E0F4", ink="#F7F4EF"),
}
THEMES = [
    Theme(name=name, dark=name == "dark", primary=c["lavender"], secondary=c["secondary"], accent=c["orchid"],
          success=c["mint"], warning=c["amber"], error=c["coral"], foreground=c["text"], background=c["canvas"],
          surface=c["surface"], panel=c["surface"], boost=c["surface"],
          variables={**c, "text-muted": c["muted"], "scrollbar": c["line"], "scrollbar-hover": c["muted"],
                     "scrollbar-active": c["muted"], "scrollbar-background": c["canvas"],
                     "scrollbar-background-hover": c["canvas"], "scrollbar-background-active": c["canvas"],
                     "scrollbar-corner-color": c["canvas"], "input-cursor-background": c["mint"],
                     "input-cursor-foreground": c["ink"], "input-selection-background": c["sel"]})
    for name, c in PALETTES.items()
]


QUOTES = " \t\"" if WINDOWS else None  # 拖进来的路径可能带着引号


def parse_paths(text):
    """解析拖入或粘贴的路径（终端会给空格加反斜杠或引号）；不全是现存文件则返回 []。"""
    text = text.strip()
    try:
        candidates = [[text], split_paths(text) if WINDOWS else shlex.split(text)]
    except ValueError:
        candidates = [[text]]
    for names in candidates:
        paths = [Path(n).expanduser() for n in names if n]
        try:
            if paths and all(p.is_file() for p in paths):
                return paths
        except OSError:  # 粘贴了超长文本
            pass
    return []


def label_width():
    """参数行里名称占的宽度，最后两格留给箭头。"""
    return 16 if lang.current == "en" else 12


def track_name(track):
    """“机位1”在界面里写成“机位 1”。"""
    return re.sub(r" ?(\d)", r" \1", T({**TRACK_NAMES, "mix": "混音"}[track]))


# ---- 基本控件 ----


class Field(Input):
    """拖入文件时：路径框填入不带转义的路径，其他输入框当作添加文件。"""

    def _on_paste(self, event):
        paths = parse_paths(event.text)
        if paths:
            event.stop()
            event.prevent_default()
            if self.id == "edit":  # 参数里不填文件，当作添加
                self.app.end_edit(discard=True)
                self.app.add_files(paths)
            else:
                self.value = str(paths[0])
                self.cursor_position = len(self.value)


class Bar(Button, can_focus=False):
    """顶部的页名，给鼠标用；键盘用 Tab 换页。"""


class Underline(Widget):
    """当前页名下面的一道线，换页时滑过去。"""

    x = reactive(0.0)
    width = reactive(0.0)

    def move(self, region):
        if not self.width:  # 刚打开，直接就位
            self.set_reactive(Underline.x, region.x)
        for name, value in (("x", region.x), ("width", region.width)):
            self.animate(name, float(value), duration=0.2, easing="out_cubic")

    def render(self):
        return Content.assemble(" " * round(self.x - self.region.x), ("━" * round(self.width), "$lavender"))


@dataclass
class Row:
    """参数列表里的一行；没有 id 的是小标题（tone 为它的颜色），没有 change 和 enter 的只供查看。"""

    id: str = ""
    label: str = ""
    value: str = ""
    note: str = ""
    tone: str = ""  # 内容的颜色；空则按能不能改、是不是当前行来定
    note_tone: str = "muted"
    check: bool | None = None  # 内容前的勾选状态，None 为没有
    state: str = ""  # 文件列表里的状态，见 GLYPHS；"pending" 为还没处理
    ends: tuple = (True, True)  # ←、→ 还能不能再改
    change: Callable | None = None  # ←→，参数为 -1 或 1
    enter: Callable | None = None  # 回车
    typed: bool = False  # 内容是数值，按数字键直接输入

    @property
    def usable(self):
        return bool(self.change or self.enter)


class Rows(Widget, can_focus=True):
    """参数列表：↑↓ 选一行，←→ 改值，回车编辑。"""

    BINDINGS = [
        Binding("up", "step(-1)"), Binding("down", "step(1)"),
        Binding("left", "change(-1)"), Binding("right", "change(1)"), Binding("enter", "enter"),
        Binding("home", "edge(0)"), Binding("end", "edge(-1)"),
    ]

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.items, self.at = [], 0
        self.flash = 0  # 刚按过的箭头，亮一下

    def show(self, items):
        """换内容；选中的还是原来那一行，它不在了就选最近的。"""
        before = self.current and self.current.id
        self.items = items
        same = next((i for i, row in enumerate(items) if row.id and row.id == before), None)
        self.at = same if same is not None else self.at
        if not self.current and (usable := self.usable):
            self.at = min(usable, key=lambda i: abs(i - self.at))
        self.refresh(layout=True)

    @property
    def usable(self):
        return [i for i, row in enumerate(self.items) if row.usable]

    @property
    def current(self):
        row = self.items[self.at] if self.at < len(self.items) else None
        return row if row and row.usable else None

    def select(self, id):
        self.at = next(i for i, row in enumerate(self.items) if row.id == id)
        self.moved()

    def moved(self):
        self.refresh(layout=True)
        self.app.selected(self)
        self.call_after_refresh(self.reveal)

    def reveal(self):
        """把选中的行滚进来；第一行连同上面的标题。"""
        if isinstance(self.parent, VerticalScroll) and self.current:
            spots = [y for y, (i, _) in enumerate(self.lines()) if i == self.at]
            top = 0 if self.at == self.usable[0] else spots[0]
            self.parent.scroll_to_region(
                Region(0, top, 1, spots[-1] + 1 - top).translate(self.virtual_region.offset), animate=False)

    def action_step(self, step):
        rest = [i for i in self.usable if (i - self.at) * step > 0]
        if rest:
            self.at = min(rest, key=lambda i: abs(i - self.at))
            self.moved()
        else:
            self.app.action_row(step)

    def action_edge(self, index):
        if self.usable:
            self.at = self.usable[index]
            self.moved()

    def action_change(self, step):
        if self.current and self.current.change:
            self.flash = step if self.current.ends[step > 0] else 0
            self.set_timer(0.15, self.calm)
            self.app.stepping = (self.id, self.current.id)
            self.app.attempt(self.current.change, step)
            self.app.stepping = None

    def calm(self):
        self.flash = 0
        self.refresh()

    def on_key(self, event):
        """在数值上按数字：打开输入框，替换原来的内容。"""
        if self.current and self.current.typed and event.is_printable and (self.app.editing or event.character in "0123456789"):
            event.stop()
            self.app.type_over(self.current, event.character)

    def action_enter(self):
        if self.current and self.current.enter:
            self.app.attempt(self.current.enter)

    def on_click(self, event):
        lines = self.lines()
        index = lines[event.y][0] if event.y < len(lines) else None
        if index is None or not self.items[index].usable:
            return
        if index == self.at and self.had_focus:
            self.action_enter()
        else:
            self.at = index
            self.moved()

    had_focus = False

    def on_mouse_down(self):
        self.had_focus = self.has_focus  # 第一下只是选中，再点才编辑

    def lines(self):
        """[(第几行参数, 内容)]。"""
        out = []
        for i, row in enumerate(self.items):
            if not row.id:
                # 导出页的行多，窗口矮时不留组间空行
                out += self.title(i, bool(out) and (self.id != "options" or self.app.size.height >= 26))
                continue
            here = i == self.at and row.usable
            now = here and self.has_focus
            tone = row.tone or ("mint" if now else "text" if row.usable else "secondary")
            left, right = (self.arrow(row, step) if now and row.change else "" for step in (-1, 1))
            value, gap = row.value, 2 if row.value else 0
            if self.id == "options":
                # 注释对齐，长路径保留文件名。
                gap = max(gap, 20 - cell_len(value) - 2 * bool(right))
                room = self.size.width - INDENT - label_width()
                if row.id == "output" and 1 < room < cell_len(value):
                    tail = set_cell_size(value[::-1], room - 1)[::-1]
                    value = "…" + (tail[tail.index(os.sep):] if os.sep in tail else tail)
            out.append((i, Content.assemble(
                *self.mark(i), (set_cell_size(row.label, label_width() - 2), "$text" if now else "$secondary"),
                left or " ", " ", *self.tick(row.check), (value, f"${tone}"), " " if right else "", right,
                (" " * gap + row.note if row.note else "", f"${row.note_tone}"))))
        return out

    def title(self, i, gap):
        row = self.items[i]
        return [(None, Content(""))] * gap + [
            (None, Content.assemble(self.mark(i)[0], (row.label, f"bold ${row.tone or 'lavender'}")))]

    def mark(self, i):
        """行首：当前这一组左侧的竖条，当前行的指针。"""
        titles = [k for k, row in enumerate(self.items) if not row.id]
        group = lambda k: sum(t <= k for t in titles)
        bar = self.has_focus and self.current and group(i) == group(self.at)
        here = i == self.at and self.items[i].usable
        return [("┃ " if bar else "  ", "$line"),
                ("> " if here else "  ", "bold $orchid" if self.has_focus else "$muted")]

    def arrow(self, row, step):
        style = "$ink on $orchid" if self.flash == step else "bold $orchid" if row.ends[step > 0] else "$line"
        return "‹›"[step > 0], style

    def tick(self, check):
        return () if check is None else (("✓ ", "$mint") if check else ("• ", "$muted"),)

    def get_content_height(self, container, viewport, width):
        return len(self.lines())

    def render(self):
        return Content("\n").join(content for _, content in self.lines())


class Listing(Rows):
    """文件列表：名称在左、时长在右，选中时下面多一行说明。"""

    def lines(self):
        out, width = [], max(20, self.size.width)
        for i, row in enumerate(self.items):
            if not row.id:
                out += self.title(i, bool(out))
                continue
            here = i == self.at
            style = "$mint" if here and self.has_focus else "$text"
            glyph = f"{GLYPHS.get(row.state, '•')} " if row.state else ""
            room = width - INDENT - 2 - cell_len(glyph + row.value)
            name = row.label if cell_len(row.label) <= room else set_cell_size(row.label, room - 1) + "…"
            out.append((i, Content.assemble(
                *self.mark(i), (set_cell_size(name, room + 2), style),
                (glyph, "$muted" if row.state == "pending" else f"${row.state}"),
                (row.value, f"${row.tone}" if row.tone else "$secondary" if here else "$muted"))))
            if here and row.note:
                out.append((i, Content.assemble(self.mark(i)[0], "  ", (row.note, "$muted"))))
        return out


class Options(Rows):
    """菜单里的选项：已选的打勾，多选时没选的是一个点。"""

    several = False

    def lines(self):
        width = max((cell_len(row.label) for row in self.items), default=0)
        return [(i, Content.assemble(
            self.mark(i)[1], *(self.tick(row.check) if row.check or self.several else ("  ",)),
            (set_cell_size(row.label, width + 2), "$mint" if row.check else "$text"), (row.note, "$muted")))
            for i, row in enumerate(self.items)]


class Segment(Widget, can_focus=True):
    """横排的几个选项，←→ 切换。"""

    BINDINGS = [Binding("left", "change(-1)"), Binding("right", "change(1)")]

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.options, self.value, self.note = [], None, ""

    def show(self, options, value, note=""):
        """options 为 [(值, 名称)]。"""
        self.options, self.value, self.note = options, value, note
        self.refresh()

    def action_change(self, step):
        values = [v for v, _ in self.options]
        at = values.index(self.value) + step
        if 0 <= at < len(values):
            self.app.switched(values[at])

    def on_click(self, event):
        x = 0
        for value, name in self.options:
            if x <= event.x < x + cell_len(name) + 2 and value != self.value:
                self.app.switched(value)
            x += cell_len(name) + 3

    def render(self):
        parts = []
        for value, name in self.options:
            style = ("$secondary" if value != self.value else
                     "bold $ink on $orchid" if self.has_focus else "bold $lavender on $sel")
            parts += [(f" {name} ", style), " "]
        room = self.size.width - sum(cell_len(n) + 3 for _, n in self.options) - cell_len(self.note)
        return Content.assemble(*parts, " " * max(0, room), (self.note, "$muted"))


class Status(Static):
    """底部一行：平时是最近一条消息，处理时是进度条。"""

    fraction = None
    message, tone = "", "secondary"
    shown = 0.0  # 画出来的进度，逐渐追上实际的
    frame = 0
    timer = None

    def progress(self, label, fraction):
        if self.fraction is None or fraction < self.shown:
            self.shown = fraction
        self.label, self.fraction = label, fraction
        self.timer = self.timer or self.set_interval(1 / 12, self.tick)
        self.refresh()

    def tick(self):
        self.frame += 1
        self.shown += (self.fraction - self.shown) * (1 if self.app.animation_level == "none" else 0.4)
        self.refresh()

    def say(self, message, tone="secondary"):
        self.message, self.tone = message, tone
        self.refresh()

    def clear(self):
        self.fraction = None
        if self.timer:
            self.timer.stop()
            self.timer = None
        self.refresh()

    def render(self):
        if self.fraction is None:
            glyph = GLYPHS.get(self.tone) if self.message else None
            return Content.assemble(
                (f"{glyph} " if glyph else "", f"${self.tone}"),
                (re.sub(r"\s{2,}", "  ", self.message.partition("\n")[0]), f"${'text' if self.tone == 'mint' else self.tone}"))
        width = max(0, self.size.width - cell_len(self.label) - 11)
        done = round(width * self.shown)
        a, b = (Color.parse(self.app.theme_variables[name]) for name in ("lavender", "orchid"))
        return Content.assemble(
            (f"{SPINNER[self.frame % len(SPINNER)]} ", "$orchid"), (f"{self.label}  ", "$text"),
            *(("━", a.blend(b, i / max(1, width - 1)).hex) for i in range(done)),
            ("─" * (width - done), "$line"), (f"  {self.fraction:4.0%}", "$secondary"))


# ---- 时间线与波形 ----


def put(line, column, text):
    """把文字写进逐格的一行；全角字占两格，后一格留空串。"""
    for ch in text:
        width = cell_len(ch)
        if column + width > len(line):
            break
        line[column] = ch
        if width == 2:
            line[column + 1] = ""
        column += width


def blank(width, style=""):
    return [" "] * width, [style] * width


class Canvas(Widget, can_focus=True):
    """共用光标和缩放的绘图区。子类的 lines() 返回 [(左侧文字, 逐格内容, 逐格样式)]。"""

    BINDINGS = [
        Binding("left", "move(-5)"), Binding("right", "move(5)"),
        Binding("shift+left", "move(-30)"), Binding("shift+right", "move(30)"),
        Binding("home", "move(-1000000)"), Binding("end", "move(1000000)"),
    ]

    margin = MARGIN
    reach = 0.0  # 光标离空档多近（秒）就算落在空档里
    cursor_style = "$orchid"

    @property
    def columns(self):
        return max(10, self.size.width - self.margin)

    def column(self, time):
        start, end = self.app.view
        return int((time - start) / (end - start) * self.columns)

    @property
    def scale(self):
        """放大到一格不足 5 秒时，各档按比例缩小：左右键一次正好一格。"""
        start, end = self.app.view
        return min(1.0, (end - start) / self.columns / 5)

    def action_move(self, seconds):
        self.app.move_cursor(self.app.cursor_time + seconds * self.scale)

    def on_click(self, event):
        start, end = self.app.view
        if event.x >= self.margin:
            self.app.move_cursor(start + (event.x - self.margin + 0.5) / self.columns * (end - start), self.reach)

    def render(self):
        if not self.app.ready or self.size.height < 4:
            return Content("")
        width = self.columns
        cursor = min(width - 1, max(0, self.column(self.app.cursor_time)))
        rows = self.lines(self.app.project, width)
        for _, line, styles in rows:
            if " on $" in styles[cursor]:  # 色块上反衬，空白处画竖线
                styles[cursor - 1 if line[cursor] == "" else cursor] = f"$ink on {self.cursor_style}"
            else:
                line[cursor], styles[cursor] = "│", self.cursor_style
        time, axis = blank(width), blank(width, "$muted")
        text = self.app.stamp(self.app.cursor_time)
        put(time[0], max(0, min(width - len(text), cursor - len(text) // 2)), text)
        put(axis[0], 0, wave.axis(*self.app.view, width))
        return self.paint([*rows, ("", time[0], [self.cursor_style] * width), ("", *axis)])

    def paint(self, rows):
        out = []
        for label, line, styles in rows:
            parts = [(set_cell_size(label, self.margin), "$secondary")]
            for ch, style in zip(line, styles):
                if parts[-1][1] == style:
                    parts[-1] = (parts[-1][0] + ch, style)
                else:
                    parts.append((ch, style))
            out.append(Content.assemble(*parts))
        return Content("\n").join(out)


STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)  # 秒；刻度的间隔


def brief(seconds, digits=0):
    """0:12.340、42:10、1:24:45。"""
    seconds, sign = round(abs(seconds), digits), "-" if round(seconds, digits) < 0 else ""
    hours, minutes, rest = int(seconds // 3600), int(seconds // 60 % 60), seconds % 60
    rest = f"{rest:0{digits + 3 if digits else 2}.{digits}f}"
    return f"{sign}{hours}:{minutes:02}:{rest}" if hours else f"{sign}{minutes}:{rest}"


class Timeline(Canvas):
    """刻度，输出，各路视频，各个机位的声音；放大时最后一行标出现在看的是全长的哪一部分。"""

    BINDINGS = [Binding("enter", "app.scene"), Binding("up", "edge(-1)"), Binding("down", "edge(1)")]

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.room = 0  # 这一页有多高，排版时得知；画的时候要用同一个数
        self.waves = {}  # {音轨: (画的是什么, 各行)}，光标移动时不用重算

    @property
    def reach(self):
        """半格：短空档占不满一格，点在它那一格上也要能选中。"""
        start, end = self.app.view
        return (end - start) / self.columns / 2

    def plan(self, height):
        """(每个机位几行, 轨道之间是否空一行)：先保证下面的列表有几行，再给波形和间隔；列表放得下，多出来的都给波形。"""
        p, listed = self.app.project, self.app.query_one("#parts").count
        mics = sum(t not in ORIGINALS for t in p.tracks)
        lanes = 1 + len(p.lanes) * (len(p.lanes) > 1)
        spare = max(0, height - 2 - lanes - mics - min(listed, 6))
        rows = 1 + min(2, spare // mics) if mics else 0
        spare -= (rows - 1) * mics if mics else 0
        spaced = spare >= lanes + mics  # 各轨道之间，以及与列表之间
        if spaced and mics:
            rows += min(6, max(0, spare - lanes - mics - max(0, listed - 5)) // mics)
        return rows, spaced

    def get_content_height(self, container, viewport, width):
        if not self.app.ready:
            return 1
        p = self.app.project
        self.room = container.height
        rows, spaced = self.plan(self.room)
        mics = sum(t not in ORIGINALS for t in p.tracks)
        lanes = 1 + len(p.lanes) * (len(p.lanes) > 1)
        return 2 + lanes + mics * rows + (lanes + mics) * spaced

    def render(self):
        if not self.app.ready or self.size.height < 4:
            return Content("")
        p, width = self.app.project, self.columns
        rows, spaced = self.plan(self.room)
        out = [self.output(p, width)]
        for video, clips in p.lanes.items() if len(p.lanes) > 1 else ():
            lane = blank(width)
            for clip in clips:
                self.block(*lane, clip.position, clip.end, clip.file.stem, "sel", "text")
            out.append([(T("视频 {}", video), *lane)])
        out += [self.sound(p, track, width, rows) for track in p.tracks if track not in ORIGINALS]
        lines = [row for i, lane in enumerate(out) for row in [("", *blank(width))] * (spaced and i > 0) + lane]
        cursor = min(width - 1, max(0, self.column(self.app.cursor_time)))
        for _, line, styles in lines:
            self.mark(line, styles, cursor)
        return self.paint([self.ticks(width, cursor), *lines, self.whole(p, width)])

    def mark(self, line, styles, at):
        """光标：空处画细线；正好在名称的字上时只反衬那个字。"""
        at -= line[at] == ""  # 全角字的后一半
        ground = styles[at].partition(" on ")[2]
        if line[at] in " ▊╌" or "⠀" <= line[at] <= "⣿":
            line[at] = "│"
            styles[at] = "$orchid" if not ground else f"${'ink' if ground in ('$lavender', '$iris') else 'orchid'} on {ground}"
        else:
            styles[at] = "$ink on $orchid"

    def ticks(self, width, cursor):
        """整分、整秒的刻度，和光标处的时间。"""
        start, end = self.app.view
        line, styles = blank(width, "$muted")
        step = next((s for s in STEPS if s / (end - start) * width >= 11), STEPS[-1])
        for time in range(-int(-start // step) * step, int(end) + 1, step):
            text = f"╷{brief(time)}"
            if self.column(time) + len(text) <= width:
                put(line, self.column(time), text)
        text = f" {self.app.stamp(self.app.cursor_time)} "
        at = max(0, min(width - len(text), cursor - len(text) // 2))
        while at and line[at - 1] not in " ":  # 不留下半截刻度
            at -= 1
            line[at] = " "
        at = max(0, min(width - len(text), cursor - len(text) // 2))
        rest = at + len(text)
        while rest < width and line[rest] not in " ╷":
            line[rest] = " "
            rest += 1
        put(line, at, text)
        styles[at:at + len(text)] = ["$orchid"] * len(text)
        return "", line, styles

    def whole(self, p, width):
        line, styles = blank(width, "$line")
        start, end = self.app.view
        if end - start > p.end - 0.001:
            return "", line, styles
        line[:] = "─" * width
        low = min(width - 1, int(start / p.end * width))
        high = max(low + 1, round(end / p.end * width))
        line[low:high], styles[low:high] = "━" * (high - low), ["$secondary"] * (high - low)
        at = min(width - 1, int(self.app.cursor_time / p.end * width))
        line[at], styles[at] = "┃", "$orchid"
        return T("全长"), line, styles

    def output(self, p, width):
        """成片的每一段，或每个选段，标着列表里的编号；不导出的部分是暗的。"""
        several, listed = len(p.lanes) > 1, self.app.listed
        line, styles = blank(width)
        for scene in p.scenes():
            self.block(line, styles, scene.start, scene.end, "", "sel", "muted")
        parts, labels = p.parts(), {}
        for start, end, title in [(k.start, k.end, f"{n} {k.name}".strip()) for n, k in numbered(p.picks)] or [(*p.range, "")]:
            for i, (a, b, scene, picture) in enumerate(parts):
                a, b = max(a, start), min(b, end)
                if b - a < 0.001:
                    continue
                name = scene.clip.file.stem if scene and not several else picture.name if picture else ""
                number = str(i + 1) if listed == "parts" and labels.setdefault(i, start) == start else ""
                if listed == "picks":
                    number, _, name = title.partition(" ")
                    title = ""
                if scene:
                    self.block(line, styles, a, b, name, "iris" if scene.video % 2 == 0 else "lavender", "ink", number)
                elif picture:
                    self.block(line, styles, a, b, name, "line", "text", number)
                elif span := self.span(a, b):
                    low, high = span
                    line[low:high] = "╌" * (high - low)
                    styles[low:high] = ["$secondary"] * (high - low)
                    label = number or ("" if listed else T("黑场"))  # 没有列表时，写明是什么画面
                    if label and high - low > cell_len(label) + 1:
                        put(line, low + 1, label)
        return [(T("输出") if several else T("视频") if p.videos else T("画面"), line, styles)]

    def sound(self, p, track, width, rows):
        """机位的声音，有录音的地方有底色。"""
        clips = p.clips(track)
        key = (self.app.view, width, rows, p.levels[track].declip, [(c.file, c.zero, c.drift) for c in clips])
        if self.waves.get(track, [None])[0] != key:
            lines = list(wave.braille(levels.loudness(p, track, *self.app.view, width * 2), rows))
            self.waves[track] = key, lines
        out = []
        for i, row in enumerate(self.waves[track][1]):
            line, styles = blank(width)
            for clip in clips:
                if span := self.span(clip.to_timeline(0), clip.to_timeline(clip.media.duration)):
                    low, high = span
                    line[low:high], styles[low:high] = row[low:high], ["$glacier on $sel"] * (high - low)
                    if high - low > 1 and clip is not clips[-1]:
                        line[high - 1], styles[high - 1] = "▊", "$sel"
            out.append((track_name(track) if i == (rows - 1) // 2 else "", line, styles))
        return out

    def span(self, start, end):
        """占用的列；再短也占一格，不在画面里则为 None。"""
        if end <= self.app.view[0]:
            return None
        low = max(0, self.column(start))
        high = min(self.columns, max(self.column(end), self.column(start) + 1))
        return (low, high) if high > low else None

    def block(self, line, styles, start, end, name, color, ink, number=""):
        """画一段素材；末尾留一道细缝，与下一段分开。窄得放不下名称时只写编号。"""
        if not (span := self.span(start, end)):
            return
        low, high = span
        line[low:high] = " " * (high - low)
        styles[low:high] = [f"${ink} on ${color}"] * (high - low)
        if high - low > 1:
            line[high - 1], styles[high - 1] = "▊", f"${color}"
        room, number = high - low - 3, str(number)
        if number and room < len(number) + 5:
            name = ""
        name = f"{number} {name}".strip()
        if name and room >= min(4, cell_len(name)):
            put(line, low + 1, name if cell_len(name) <= room else set_cell_size(name, room - 1) + "…")
        elif number and high - low > len(number):
            put(line, low, number)

    def action_edge(self, step):
        """上一处、下一处边界：各段和选段的开头、结尾。"""
        now = self.app.cursor_time
        rest = [t for t, *_ in self.app.project.edges() if (t - now) * step > 0.001]
        if rest:
            self.app.move_cursor(min(rest, key=lambda t: abs(t - now)))

    def action_next(self):
        """跳到下一个空档（没有视频时是下一张画面），到头后从第一个开始。"""
        gaps = self.app.project.visuals()
        if gaps:
            number = self.app.gap % len(gaps) + 1 if self.app.gap else next(
                (i for i, (a, *_) in enumerate(gaps, 1) if a > self.app.cursor_time), 1)
            self.app.move_cursor(gaps[number - 1][0])


def numbered(picks):
    """[(编号, 选段)]，编号至少两位。"""
    return [(f"{i:0{max(2, len(str(len(picks))))}}", pick) for i, pick in enumerate(picks, 1)]


class Parts(Widget):
    """选段或段落的列表，跟着光标走；都有时在第一行写明是哪一种。焦点一直在时间线上。"""

    @property
    def rows(self):
        """[(开始, 时长, 编号, 名称, 名称的颜色)]。"""
        p = self.app.project
        if self.app.listed == "picks":
            return [(k.start, k.end - k.start, n, k.name or T("未命名"), "text" if k.name else "muted") for n, k in numbered(p.picks)]
        several, parts = len(p.lanes) > 1, p.parts()
        return [(a, b - a, str(i).rjust(len(str(len(parts)))),
                 (T("视频 {}", scene.video) if several else scene.clip.file.name) if scene else picture.name if picture else T("黑场"),
                 "text" if scene else "muted") for i, (a, b, scene, picture) in enumerate(parts, 1)]

    @property
    def count(self):
        """完整显示要几行；没有可列的为 0。"""
        return len(self.rows) + self.app.both if self.app.listed else 0

    @property
    def top(self):
        """第一行显示第几项：当前项尽量在中间。"""
        height = self.size.height - self.app.both
        return max(0, min(self.app.row_at - height // 2, len(self.rows) - height))

    def on_click(self, event):
        at = event.y - self.app.both
        if at < 0:
            self.app.swap_list()
        elif at + self.top < len(self.rows):
            self.app.move_cursor(self.rows[at + self.top][0])

    def render(self):
        if not self.app.ready or not self.app.listed or not self.size.height:
            return Content("")
        out, rows, top = [], self.rows, self.top
        if self.app.both:
            out.append(Content.assemble("  ", *(part for kind, name in (("picks", T("选段")), ("parts", T("段落"))) for part in (
                (f" {name} ", "bold $lavender on $sel" if kind == self.app.listed else "$secondary"), " ")), ("  v ", "$secondary"), (T("切换"), "$muted")))
        width = min(max(cell_len(row[3]) for row in rows), max(8, self.size.width - 30))
        for i in range(top, min(len(rows), top + self.size.height - len(out))):
            start, length, number, name, tone = rows[i]
            now = i == self.app.row_at
            if cell_len(name) > width:
                name = set_cell_size(name, width - 1) + "…"
            out.append(Content.assemble(
                ("> " if now else "  ", "bold $orchid"), (f"{number}  ", "$muted"),
                (set_cell_size(name, width + 2), "$mint" if now else f"${tone}"),
                (f"{brief(start):>8}", "$text" if now else "$secondary"), (f"{brief(length):>9}", "$muted")))
        return Content("\n").join(out)


class Waves(Canvas):
    margin = 4
    cursor_style = "$text"

    def lines(self, p, width):
        track = self.app.track
        if track not in p.tracks:
            return []
        # 奇数行，中线才能落在一行正中；左右声道之间能空一行就空
        rows, space = max((n, s) for n in (1, *range(3, self.size.height, 2)) for s in (0, 1)
                          if n == 1 or 2 * n + s + 2 <= self.size.height)
        peaks, clipped = levels.envelope(p, track, *self.app.view, width * 2)
        out = []
        for channel, (name, color) in enumerate((("L", "$glacier"), ("R", "$lavender"))):
            styles = ["$coral" if clipped[2 * i:2 * i + 2].any() else color for i in range(width)]
            for i, row in enumerate(wave.braille(peaks[:, channel], rows)):
                out.append((f" {name}" if i == rows // 2 else "", [" " if c == "⠀" else c for c in row], [*styles]))
            if channel == 0 and space:
                out.append(("", *blank(width)))
        return out

    def action_next(self):
        """跳到下一处削波，到头后从第一处开始。"""
        spots = clip_spots(levels.summary(self.app.project, self.app.track)[2])
        if spots:
            step = (self.app.view[1] - self.app.view[0]) / self.columns
            self.app.move_cursor(next((t for t in spots if t > self.app.cursor_time + step / 2), spots[0]))


# ---- 弹窗 ----


def keys(*pairs):
    """底部的按键说明。"""
    return Content.assemble(*(part for i, (key, name) in enumerate(pairs) for part in (
        (" • " if i else "", "$line"), (key, "$secondary"), (f" {name}", "$muted"))))


WIDE = {"question_mark": "fullwidth_question_mark", "plus": "fullwidth_plus_sign", "equals_sign": "fullwidth_equals_sign",
        "minus": "fullwidth_hyphen_minus", "slash": "ideographic_comma", "comma": "fullwidth_comma",
        "full_stop": "ideographic_full_stop",
        "less_than_sign": "left_double_angle_bracket", "greater_than_sign": "right_double_angle_bracket"}


def bind(keys, action):
    """中文标点和大写字母也算同一个键。"""
    names = keys.split(",")
    return Binding(",".join(names + [WIDE[k] for k in names if k in WIDE] + [k.upper() for k in names if len(k) == 1]), action)


def heading(title, rest=""):
    return Content.assemble((title, "bold $lavender"), (f"\n{rest}" if rest else "", "$secondary"))


class Dialog(ModalScreen):
    BINDINGS = [Binding("escape", "dismiss(None)"), Binding("left", "app.focus_previous"),
                Binding("right", "app.focus_next")]


class Confirm(Dialog):
    def __init__(self, message, yes):
        super().__init__()
        self.message, self.yes = message, yes

    def compose(self):
        with Vertical(classes="dialog"):
            first, _, rest = self.message.partition("\n")
            yield Label(heading(first, rest))
            with Horizontal(classes="buttons"):
                yield Button(T("取消"), id="no")
                yield Button(self.yes, id="yes")

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(event.button.id == "yes")


class Menu(Dialog):
    """选一项或几项；给出选中的值的列表，取消为 None。"""

    BINDINGS = [Binding("space", "toggle")]

    def __init__(self, title, options, chosen, several=False):
        super().__init__()
        self.heading, self.options, self.chosen, self.several = title, options, list(chosen), several

    def compose(self):
        with Vertical(classes="dialog small"):
            yield Label(heading(self.heading))
            yield Options(id="menu")
            yield Static(keys((T("空格"), T("勾选")), (T("回车"), T("确定")), ("esc", T("取消"))) if self.several else
                         keys(("↑↓", T("选择")), (T("回车"), T("确定")), ("esc", T("取消"))), classes="keys")

    def on_mount(self):
        self.query_one(Rows).several = self.several
        self.fill()
        now = [i for i, (value, *_) in enumerate(self.options) if value in self.chosen]
        self.query_one(Rows).at = now[0] if now else 0

    def fill(self):
        self.query_one(Rows).show([
            Row(str(i), name, note=note, check=value in self.chosen,
                enter=lambda v=value: self.dismiss(
                    [x for x, *_ in self.options if x in self.chosen] if self.several else [v]))
            for i, (value, name, note) in enumerate(self.options)])

    def action_toggle(self):
        if self.several:
            value = self.options[self.query_one(Rows).at][0]
            self.chosen.remove(value) if value in self.chosen else self.chosen.append(value)
            self.fill()


class Report(Dialog):
    """对齐结果：[(项目, 内容, 颜色)]，只显示一次。"""

    BINDINGS = [Binding("enter,space", "dismiss(None)")]

    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def compose(self):
        with Vertical(classes="dialog"):
            yield Label(heading(T("对齐结果")))
            yield Static(Content("\n").join(Content.assemble(
                (f"{GLYPHS[tone]} ", f"${tone}"), (set_cell_size(name, label_width()), "$secondary"),
                (text, f"${tone if tone in ('amber', 'coral') else 'text'}"))
                for name, text, tone in self.rows))
            yield Static(keys((T("回车"), T("关闭"))), classes="keys")

    def on_click(self):
        self.dismiss(None)


class Ask(Dialog):
    """填写一项；apply 不接受时留在框里，下面写明原因。"""

    def __init__(self, title, note, apply, value=""):
        super().__init__()
        self.heading, self.note, self.apply, self.value = title, note, apply, value

    def compose(self):
        with Vertical(classes="dialog small"):
            yield Label(heading(self.heading))
            yield Field(self.value, id="answer")
            yield Static(Content.styled(self.note, "$muted"), id="note")
            yield Static(keys((T("回车"), T("确定")), ("esc", T("取消"))), classes="keys")

    def on_input_submitted(self, event):
        event.stop()
        try:
            if (text := event.value.strip()) or self.value:
                self.apply(text)
            self.dismiss(None)
        except BootlegError as e:
            self.query_one("#note").update(Content.styled(str(e), "$coral"))


class Place(Dialog):
    """新工程放在哪里：给出文件夹，空文字表示素材旁边，None 表示取消。"""

    def __init__(self, footage=None):
        super().__init__()
        self.footage = footage

    def compose(self):
        with Vertical(classes="dialog"):
            yield Label(heading(T("工程目录"), T("工程和导出文件的默认位置，素材文件夹只读取、不写入。")))
            yield Field(settings.folder() or settings.suggested(self.footage), id="folder")
            with Horizontal(classes="buttons gap"):
                yield Button(T("使用此目录"), id="here")
                yield Button(T("素材所在目录"), id="beside")
                yield Button(T("取消"), id="no")

    def on_input_submitted(self, event):
        event.stop()
        self.choose()

    def choose(self):
        text = self.query_one("#folder").value.strip(QUOTES)
        if text:
            self.dismiss(str(Path(text).expanduser().absolute()))

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "here":
            self.choose()
        else:
            self.dismiss("" if event.button.id == "beside" else None)


class LogView(Dialog):
    BINDINGS = [bind("l,question_mark", "dismiss(None)")]

    def __init__(self, messages, title=None, end=True):
        super().__init__()
        self.messages, self.heading, self.end = messages, title or T("日志"), end

    def compose(self):
        with Vertical(classes="dialog tall"):
            yield Label(heading(self.heading))
            with VerticalScroll():
                yield Static(Content("\n").join(self.messages) if self.messages else T("无记录"))
            yield Static(keys(("↑↓", T("滚动")), ("esc", T("关闭"))), classes="keys")

    def on_mount(self):
        if self.end:
            self.query_one(VerticalScroll).scroll_end(animate=False)


class MediaTree(DirectoryTree):
    BINDINGS = [Binding("space", "mark"), Binding("left", "fold"), Binding("right", "unfold")]
    ICON_NODE, ICON_NODE_EXPANDED, ICON_FILE = "▸ ", "▾ ", "• "

    def __init__(self, path, extensions):
        super().__init__(path)
        self.extensions = extensions
        self.marked = []  # 勾选的文件，按勾选的先后

    def action_mark(self):
        """勾选文件并移到下一个；在文件夹上则是展开、收起。"""
        node = self.cursor_node
        if node is None or node.data.path.is_dir():
            self.action_toggle_node()
            return
        path = node.data.path
        self.marked.remove(path) if path in self.marked else self.marked.append(path)
        node.refresh()
        self.screen.show_title()
        self.action_cursor_down()

    def action_fold(self):
        """←：收起文件夹；已经收起时到上一级。"""
        node = self.cursor_node
        if node and node.is_expanded and not node.is_root:
            node.collapse()
        elif node and node.parent and not node.parent.is_root:
            self.move_cursor(node.parent)
        else:
            self.screen.action_up()

    def action_unfold(self):
        if self.cursor_node:
            self.cursor_node.expand()

    def render_label(self, node, base_style, style):
        label = super().render_label(node, base_style, style)
        color = self.app.theme_variables
        if node.data and node.data.path in self.marked:
            return Text.assemble("✓ ", node.label, style=style + Style(color=color["mint"]))
        if not node.allow_expand:
            label.stylize(Style(color=color["muted"]), 0, 1)
        return label

    def filter_paths(self, paths):
        return [p for p in paths if not p.name.startswith(".")
                and (p.is_dir() or p.suffix.lower() in self.extensions)]


class Picker(Dialog):
    BINDINGS = [Binding("backspace", "up"), bind("slash", "path"), Binding("escape", "back"), Binding("down", "tree")]

    def __init__(self, folder, extensions):
        super().__init__()
        self.folder, self.extensions = folder, extensions

    def compose(self):
        with Vertical(classes="dialog tall"):
            yield Label(id="heading")
            yield Field(placeholder=T("路径"), id="path")
            yield MediaTree(self.folder, self.extensions)
            yield Static(keys(*[(T("空格"), T("勾选"))] * (self.extensions is MEDIA), (T("回车"), T("确定")),
                              (T("退格"), T("上级目录")), ("/", T("输入路径")), ("esc", T("取消"))), classes="keys")

    def on_mount(self):
        self.show_title()
        self.query_one(MediaTree).focus()

    def show_title(self):
        count = len(self.query_one(MediaTree).marked)
        self.query_one("#heading").update(Content.assemble(
            heading(T("添加文件") if self.extensions is MEDIA else T("选择图片")), (f"  ✓ {count}" if count else "", "$mint")))

    def action_path(self):
        self.query_one("#path").focus()

    def action_tree(self):
        self.query_one(MediaTree).focus()

    def action_back(self):
        """从路径框回到列表；已经在列表里则关闭。"""
        if self.query_one("#path").has_focus:
            self.action_tree()
        else:
            self.dismiss(None)

    def action_up(self):
        tree = self.query_one(MediaTree)
        here = Path(tree.path).absolute()
        if WINDOWS and here.parent == here:  # 已经到盘的最上级，换一个盘
            def change(drive):
                if drive:
                    tree.path = drive[0]
            self.app.push_screen(Menu(T("磁盘"), [(d, d, "") for d in drives()], [str(here)]), change)
        else:
            tree.path = here.parent

    def on_input_submitted(self, event):
        """文件直接添加，文件夹则在下面打开。"""
        event.stop()
        text = event.value.strip()
        if paths := parse_paths(text):
            self.dismiss([p for p in paths if p.suffix.lower() in (self.extensions | IMAGES)])
        elif text and (folder := Path(text.strip(QUOTES)).expanduser()).is_dir():
            tree = self.query_one(MediaTree)
            tree.path = folder
            tree.focus()
        else:
            self.app.write(T("路径不存在：{}", text), "coral")

    def on_directory_tree_file_selected(self, event):
        event.stop()
        self.dismiss(self.query_one(MediaTree).marked or [event.path])
