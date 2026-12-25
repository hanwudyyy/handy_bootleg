"""全屏终端界面：文件、时间线、电平、导出四页。只负责显示和输入，处理都在其他模块。

不使用任何颜色：前景、背景都是终端默认值，层次靠边框、粗体、暗淡和反显区分。
"""

import copy
import itertools
import math
import shlex
import subprocess
import threading
from dataclasses import replace
from functools import partial
from pathlib import Path

import numpy as np
from rich.cells import cell_len, set_cell_size
from rich.text import Text
from textual import work
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widget import Widget
from textual.widgets import (
    Button, Checkbox, ContentSwitcher, DataTable, DirectoryTree, Input, Label, RadioButton,
    RadioSet, Static,
)

from . import desktop, ffmpeg, findings, levels, pipeline, project, render, settings, temp, wave
from .cli import format_time
from .compress import DEPTHS, HEIGHTS, KBPS, RATES, SAMPLE_RATES, Sound, Video, hardware
from .levels import clip_spots
from .ffmpeg import BootlegError
from .project import (
    IMAGES, MICS, ORIGINALS, PRESETS, TRACK_NAMES, TRACKS, VIDEOS, Clip, Project, look, parse_time,
)

PAGES = ("文件", "时间线", "电平", "导出")
FILES, TIMELINE, LEVELS, EXPORT = range(4)
FORMATS = ("mkv", "mp4", "mov")
VIDEO_CODECS = ("", "h265", "h264")  # 与导出页的选项对应，空为不降编码
SOUND_CODECS = ("", "aac", "pcm")
SOUNDS = (*TRACKS, "mix")
SIZE_NAMES = {"1920x1080": "1080p", "3840x2160": "4K", "photo": "照片原尺寸"}
MEDIA = {
    ".mkv", ".mp4", ".mov", ".m4v", ".mts", ".m2ts", ".ts", ".avi", ".webm", ".toml",
    ".wav", ".flac", ".mp3", ".m4a", ".aac", ".aif", ".aiff", ".ogg", ".opus", ".wma", ".w64",
}
MARGIN = 7  # 波形左侧留给名称和刻度的宽度
MIN_VIEW = 10.0  # 秒；放大到这么窄为止

# 把主题里会用到的颜色变量全部指向终端默认色
PLAIN = Theme(
    name="plain", ansi=True,
    **dict.fromkeys(
        ("primary", "secondary", "warning", "error", "success", "accent",
         "foreground", "background", "surface", "panel", "boost"), "ansi_default"),
    variables=dict.fromkeys(
        ("ansi-background", "ansi-foreground", "border", "border-blurred",
         "block-cursor-foreground", "block-cursor-background",
         "block-cursor-blurred-foreground", "block-cursor-blurred-background",
         "block-hover-background", "input-cursor-background", "input-cursor-foreground",
         "input-selection-background", "input-selection-foreground",
         "screen-selection-background", "screen-selection-foreground",
         "scrollbar", "scrollbar-hover", "scrollbar-active", "scrollbar-background",
         "scrollbar-background-hover", "scrollbar-background-active", "scrollbar-corner-color",
         ), "ansi_default"),
)


def parse_paths(text):
    """解析拖入或粘贴的路径（终端会给空格加反斜杠或引号）；不全是现存文件则返回 []。"""
    text = text.strip()
    try:
        candidates = [[text], shlex.split(text)]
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


class Field(Input):
    """拖到任意输入框上的文件都当作添加文件，而不是填进框里。"""

    def _on_paste(self, event):
        paths = parse_paths(event.text)
        if paths:
            event.stop()
            event.prevent_default()
            self.app.add_files(paths)


class Check(Checkbox):
    @property
    def _button(self):
        return Content("[x]" if self.value else "[ ]")


class Radio(RadioButton):
    @property
    def _button(self):
        return Content("(•)" if self.value else "( )")


class Choice(RadioSet):
    """选项横着排，所以左右键选，上下键留给换行。"""

    BINDINGS = [
        Binding("left", "previous_button"), Binding("right", "next_button"),
        Binding("up", "app.row(-1)"), Binding("down", "app.row(1)"),
    ]


class Bar(Button, can_focus=False):
    """页签和底部按钮：都有对应的功能键，Tab 不在这里停。"""


class Status(Static):
    """底部一行：平时显示最新消息，处理时显示进度条。"""

    fraction = None
    message = "把视频和录音拖进来"

    def show(self, label, fraction):
        self.label, self.fraction = label, fraction
        self.refresh()

    def say(self, message):
        self.message = message
        self.refresh()

    def clear(self):
        self.fraction = None
        self.refresh()

    def render(self):
        if self.fraction is None:
            return Content(self.message.splitlines()[0])
        width = max(0, self.size.width - cell_len(self.label) - 9)
        done = round(width * self.fraction)
        return Content.assemble(
            f"{self.label}  ", ("━" * done, "bold"), ("─" * (width - done), "dim"),
            f"  {self.fraction:4.0%}")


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


class Canvas(Widget, can_focus=True):
    """共用光标和缩放的绘图区。子类的 lines() 返回 [(左侧文字, 逐格内容, 逐格样式)]。"""

    BINDINGS = [  # 其余的键在整页都有效，见 CanvasPage
        Binding("left", "move(-1)"), Binding("right", "move(1)"),
        Binding("shift+left", "move(-10)"), Binding("shift+right", "move(10)"),
        Binding("home", "move(-1000000)"), Binding("end", "move(1000000)"),
        Binding("space", "app.preview"),
    ]

    reach = 0.0  # 光标离空档多近（秒）就算落在空档里

    @property
    def columns(self):
        return max(10, self.size.width - MARGIN)

    def column(self, time):
        start, end = self.app.view
        return int((time - start) / (end - start) * self.columns)

    def action_move(self, steps):
        start, end = self.app.view
        self.app.move_cursor(self.app.cursor_time + steps * (end - start) / self.columns, self.reach)

    def on_click(self, event):
        start, end = self.app.view
        if event.x >= MARGIN:
            self.app.move_cursor(start + (event.x - MARGIN + 0.5) / self.columns * (end - start), self.reach)

    def render(self):
        if not self.app.ready or self.size.height < 4:
            return Content("")
        cursor = min(self.columns - 1, max(0, self.column(self.app.cursor_time)))
        rows = []
        for label, line, styles in self.lines(self.app.project, self.columns):
            at = cursor - 1 if line[cursor] == "" else cursor
            styles[at] = "reverse"
            parts = [(set_cell_size(label, MARGIN), "bold" if self.has_focus else "")]
            for ch, style in zip(line, styles):
                if parts[-1][1] == style:
                    parts[-1] = (parts[-1][0] + ch, style)
                else:
                    parts.append((ch, style))
            rows.append(Content.assemble(*parts))
        return Content("\n").join(rows)


def blank(width):
    return [" "] * width, [""] * width


class Timeline(Canvas):
    @property
    def reach(self):
        """半格：短空档占不满一格，点在它那一格上也要能选中。"""
        start, end = self.app.view
        return (end - start) / self.columns / 2

    def lines(self, p, width):
        view = self.app.view
        line, styles = blank(width)
        out, scenes = [], p.scenes()
        if len(p.lanes) > 1:
            for video, clips in p.lanes.items():
                lane = blank(width)
                for clip in clips:
                    self.bar(lane[0], clip.position, clip.end, clip.file.name)
                out.append((f"视频{video}", *lane))
        for scene in scenes:
            self.bar(line, scene.start, scene.end, str(scene.video) if out else scene.clip.file.name)
        for number, (a, b, picture) in enumerate(p.visuals(), 1):
            name = f"空档{number}" if p.videos else picture.name if picture else "黑场"
            low, high = self.bar(line, a, b, name, "╌", "" if p.videos else "├┤")
            if number == self.app.gap:
                styles[low:high] = ["reverse"] * (high - low)
        out.append(("成片" if out else "画面", line, styles))
        # 其余几路的原声不画，留出高度；放不下波形时只画起止
        tracks = [t for t in p.tracks if t not in ORIGINALS[1:]] or p.tracks[:1]
        rows = (self.size.height - 1 - len(out) - len(tracks)) // max(1, len(tracks))
        rows = min(6, max(1 if len(out) == 1 else 0, rows))
        for track in tracks:
            line, styles = blank(width)
            covered = np.zeros(width, bool)
            for clip in p.clips(track):
                name = "" if track in ORIGINALS else clip.file.name
                low, high = self.bar(line, clip.to_timeline(0),
                                     clip.to_timeline(clip.media.duration), name)
                covered[low:high] = True
            out.append((TRACK_NAMES[track], line, styles))
            peaks = levels.envelope(p, track, *view, width * 2)[0].max(axis=1)
            for row in wave.braille(peaks, rows) if rows else ():
                out.append(("", [c if on else " " for c, on in zip(row, covered)], [""] * width))
        line, styles = blank(width)
        put(line, 0, wave.axis(*view, width))
        return [*out, ("", line, styles)]

    def bar(self, line, start, end, name, fill="─", ends="├┤"):
        """画一段素材的起止和文件名，返回占用的列；再短也占一格，太短就不写名字。"""
        if end <= self.app.view[0]:
            return 0, 0
        low = max(0, self.column(start))
        high = min(len(line), max(self.column(end), self.column(start) + 1))
        if high <= low:
            return low, low
        line[low:high] = fill * (high - low)
        if ends and high - low > 1:
            line[low], line[high - 1] = ends
        room = high - low - 2
        if room >= min(4, cell_len(name)) and name:
            put(line, low + 1, name if cell_len(name) <= room else set_cell_size(name, room - 1) + "…")
        return low, high

    def action_next(self):
        """跳到下一个空档（没有视频时是下一张画面），到头后从第一个开始。"""
        gaps = self.app.project.visuals()
        if gaps:
            number = self.app.gap % len(gaps) + 1 if self.app.in_gap() else next(
                (i for i, (a, *_) in enumerate(gaps, 1) if a > self.app.cursor_time), 1)
            self.app.move_cursor(gaps[number - 1][0])


class Waves(Canvas):
    def lines(self, p, width):
        track, view = self.app.track, self.app.view
        if track not in p.tracks:
            return []
        rows = max(1, (self.size.height - 3) // 2)
        rows -= 1 - rows % 2  # 奇数行，中线才能落在一行正中
        peaks, clipped = levels.envelope(p, track, *view, width * 2)
        labels, guides = {rows // 2: ""}, set()
        for value in (0, -6, -12):
            row = min(rows - 1, int((1 - 10 ** (value / 20)) / 2 * rows))
            if row not in labels and rows - 1 - row not in labels:
                labels[row] = labels[rows - 1 - row] = f"{value} dB" if value == 0 else str(value)
                guides |= {row, rows - 1 - row}
        out = []
        for channel, name in enumerate("LR"):
            for i, row in enumerate(wave.braille(peaks[:, channel], rows)):
                empty = "╌" if i in guides else " "
                out.append((name.rjust(5) if i == rows // 2 else labels.get(i, "").rjust(5),
                            [empty if c == "⠀" else c for c in row],
                            ["dim" if c == "⠀" else "" for c in row]))
            if channel == 0:
                out.append(("", *blank(width)))
        line, styles = blank(width)
        for clip in p.clips(track):
            for time in (clip.to_timeline(0), clip.to_timeline(clip.media.duration)):
                if view[0] < time < view[1]:
                    line[min(width - 1, self.column(time))] = "|"
        for i in range(width):
            if clipped[2 * i:2 * i + 2].any():
                line[i], styles[i] = "!", "bold"
        out.append(("爆音", line, styles))
        line, styles = blank(width)
        put(line, 0, wave.axis(*view, width))
        return [*out, ("", line, styles)]

    def action_next(self):
        """跳到下一处爆音，到头后从第一处开始。"""
        spots = clip_spots(levels.summary(self.app.project, self.app.track)[2])
        if spots:
            step = (self.app.view[1] - self.app.view[0]) / self.columns
            self.app.move_cursor(next((t for t in spots if t > self.app.cursor_time + step / 2), spots[0]))


class CanvasPage(Vertical):
    """时间线页和电平页：焦点在哪个控件上，图的快捷键都有效（正在输入文字时除外）。"""

    BINDINGS = [
        Binding("plus,equals_sign", "zoom(0.5)"), Binding("minus", "zoom(2.0)"), Binding("n", "next"),
        *(Binding(str(i), f"switch({i})") for i in range(1, len(VIDEOS) + 1)),
        Binding("delete,backspace", "unswitch"),
    ]

    def action_zoom(self, factor):
        self.app.zoom(factor)

    def action_next(self):
        self.query_one(Canvas).action_next()

    def action_switch(self, video):
        if self.id == "page1":
            self.app.switch(video)

    def action_unswitch(self):
        if self.id == "page1":
            self.app.action_unswitch()


class FormPage(VerticalScroll):
    """导出页：上下键换行，翻页键滚动。"""

    BINDINGS = [Binding("up", "app.row(-1)"), Binding("down", "app.row(1)")]


class Files(DataTable):
    BINDINGS = [Binding("delete,backspace", "app.remove")]


# ---- 对话框 ----


class Confirm(ModalScreen):
    BINDINGS = [("escape", "dismiss(False)"), ("left", "app.focus_previous"), ("right", "app.focus_next")]

    def __init__(self, message, yes):
        super().__init__()
        self.message, self.yes = message, yes

    def compose(self):
        with Vertical(classes="dialog"):
            yield Label(self.message, markup=False)
            with Horizontal(classes="buttons"):
                yield Button("取消", id="no")
                yield Button(self.yes, id="yes")

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(event.button.id == "yes")


class Place(ModalScreen):
    """新工程放在哪里：给出文件夹，空文字表示素材旁边，None 表示取消。"""

    BINDINGS = [("escape", "dismiss(None)"), ("left", "app.focus_previous"), ("right", "app.focus_next")]

    def __init__(self, footage=None):
        super().__init__()
        self.footage = footage

    def compose(self):
        with Vertical(classes="dialog"):
            yield Label("工程和成片放在哪个文件夹？素材只会读取，不会改动。\n选好后会记住，以后可以在开始时的文件页更改。")
            yield Field(settings.folder() or settings.suggested(self.footage), id="folder")
            with Horizontal(classes="buttons gap"):
                yield Button("放在这里", id="here")
                yield Button("放在素材旁边", id="beside")
                yield Button("取消", id="no")

    def on_input_submitted(self, event):
        event.stop()
        self.choose()

    def choose(self):
        text = self.query_one("#folder").value.strip()
        if text:
            self.dismiss(str(Path(text).expanduser().absolute()))

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "here":
            self.choose()
        else:
            self.dismiss("" if event.button.id == "beside" else None)


KEYS = """\
所有页面
  F2 F3       上一页、下一页
  F4          从光标处预览 30 秒（预览窗口里 a 换音轨，q 关闭）
  F5 F6       开始对齐；导出（先到导出页，再按一次开始）
  F7          检查对齐：左耳原声、右耳录音，开头、中间、结尾各听几秒
              （文件页只听选中的文件；窗口里 q 关闭）
  Tab ↑ ↓     移到下一项、换行；Shift+Tab 往回
  ← → 回车    在一组选项里移动、选中；按钮和勾选也用回车
  Esc         从输入框或选项回到表格、图；处理中则取消任务
  Ctrl+Z      撤销上一步改动，可以连续撤销（只在这次打开期间有效）
  L           日志（正在输入文字时先按 Esc）
  Ctrl+Q      退出

文件页
  回车        路径框空着时打开浏览窗口，空格勾选，回车添加
  ↑ ↓ 回车    选文件、改它的归属和位置
  Delete      把选中的文件移出工程（不会删除文件）

时间线页、电平页
  ← →         移动光标，加 Shift 更快；Home End 到开头、结尾
  + -         放大、缩小
  N           下一个空档、下一处爆音
  1～4        时间线页：从光标处起改用第几路视频
  Delete      时间线页：取消光标处生效的切换

导出页
  PageUp、PageDown 滚动"""


class LogView(ModalScreen):
    BINDINGS = [("escape", "dismiss"), ("l", "dismiss")]

    def __init__(self, messages, title="日志", end=True):
        super().__init__()
        self.messages, self.heading, self.end = messages, title, end

    def compose(self):
        with Vertical(classes="dialog tall"):
            yield Label(f"{self.heading} · ↑↓ 滚动 · Esc 关闭")
            with VerticalScroll():
                yield Static(Content("\n".join(self.messages) or "还没有消息"))

    def on_mount(self):
        if self.end:
            self.query_one(VerticalScroll).scroll_end(animate=False)


class MediaTree(DirectoryTree):
    BINDINGS = [Binding("space", "mark")]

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
        self.action_cursor_down()

    def render_label(self, node, base_style, style):
        label = super().render_label(node, base_style, style)
        return Text.assemble("[x] ", label) if node.data and node.data.path in self.marked else label

    def filter_paths(self, paths):
        return [p for p in paths if not p.name.startswith(".")
                and (p.is_dir() or p.suffix.lower() in self.extensions)]


class Picker(ModalScreen):
    BINDINGS = [("escape", "dismiss(None)"), ("backspace", "up")]

    def __init__(self, folder, extensions):
        super().__init__()
        self.folder, self.extensions = folder, extensions

    def compose(self):
        with Vertical(classes="dialog tall"):
            several = " · 空格勾选多个" if self.extensions is MEDIA else ""
            yield Label(f"回车选择{several} · 退格键到上级文件夹 · Esc 关闭")
            yield MediaTree(self.folder, self.extensions)

    def action_up(self):
        tree = self.query_one(MediaTree)
        tree.path = Path(tree.path).parent

    def on_directory_tree_file_selected(self, event):
        event.stop()
        self.dismiss(self.query_one(MediaTree).marked or [event.path])


# ---- 主程序 ----


def signed_time(seconds):
    return ("-" if round(seconds, 3) < 0 else "") + format_time(abs(seconds))


def number(text, example="dB 数，如 -3"):
    try:
        value = float(text or 0)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise BootlegError(f"无效数值 {text!r}，请填 {example}")
    return value


class BootlegApp(App):
    TITLE = "bootleg"
    ENABLE_COMMAND_PALETTE = False
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (100, "-wide")]
    BINDINGS = [
        Binding("f1", "help", priority=True),
        Binding("f2", "step(-1)", priority=True),
        Binding("f3", "step(1)", priority=True),
        Binding("f4", "preview", priority=True),
        Binding("f5", "align", priority=True),
        Binding("f6", "export", priority=True),
        Binding("f7", "check", priority=True),
        Binding("ctrl+z", "undo", priority=True),
        Binding("l", "log"),
        Binding("up", "row(-1)"),
        Binding("down", "row(1)"),
        Binding("left", "focus_previous"),
        Binding("right", "focus_next"),
        Binding("escape", "cancel"),
        Binding("ctrl+q", "quit", priority=True),
        Binding("ctrl+c", "quit", priority=True),
    ]
    CSS = """
    * { scrollbar-size-vertical: 1; }
    #top, #tabs, .row, #bottom, #statusbar { height: 1; }
    #title { width: 10; text-style: bold; padding: 0 1; }
    #where { width: 1fr; content-align: right middle; text-style: dim; padding: 0 1; }
    #pages { height: 1fr; border: round ansi_default; padding: 0 1; }
    #page0, #page1, #page2, #page3 { height: 100%; }
    .row Label, .row Static { width: auto; margin-right: 1; }
    .gap { margin-top: 1; }
    .row Static.wide { width: 1fr; }
    Field { border: none; height: 1; padding: 0; width: 1fr; text-style: underline; }
    Field:focus { border: none; text-style: bold underline; }
    Field.short { width: 8; margin-right: 1; }
    Field.time { width: 15; margin-right: 1; }
    Field > .input--cursor { color: ansi_default !important; background: ansi_default !important; text-style: reverse; }
    Field > .input--placeholder { text-style: dim; }
    Field > .input--selection { text-style: reverse; }
    Check, Radio, Check:focus, Radio:focus { border: none; padding: 0; height: 1; }
    Check { width: auto; margin-right: 2; }
    Check:focus > .toggle--label { text-style: reverse; }
    RadioSet, RadioSet:focus { layout: horizontal; border: none; padding: 0; height: 1; width: auto; margin-right: 1; }
    Radio { width: auto; margin-right: 1; }
    RadioSet:focus > .-selected > .toggle--label { text-style: reverse; }
    Button, Button:hover, Button.-active {
        border: none !important; height: 1; min-width: 0; width: auto; padding: 0; margin-right: 1;
        text-style: none;
    }
    Button:focus, Button.-on, Button.-on:hover { text-style: bold reverse; }
    Button.-on:focus { text-style: bold reverse underline; }
    Button.-locked { text-style: dim; }
    DataTable { height: 1fr; min-height: 4; background: ansi_default !important; }
    #findings { min-height: 1; height: auto; max-height: 6; }
    #pictures { max-width: 32; }
    DataTable > .datatable--header, DataTable > .datatable--header-hover {
        color: ansi_default; background: ansi_default; text-style: dim;
    }
    DataTable > .datatable--odd-row, DataTable > .datatable--even-row, DataTable > .datatable--hover {
        color: ansi_default !important; background: ansi_default !important;
    }
    DataTable:focus { background-tint: ansi_default 0%; }
    DataTable:focus > .datatable--header { background-tint: ansi_default 0%; }
    DataTable > .datatable--cursor, DataTable:focus > .datatable--cursor {
        color: ansi_default !important; background: ansi_default !important; text-style: reverse;
    }
    Canvas { height: 1fr; min-height: 6; text-wrap: nowrap; }
    #options { width: 6fr; height: auto; }
    #summary { width: 5fr; height: auto; border-left: solid ansi_default; padding-left: 1; }
    #columns { height: auto; }
    .-narrow #columns { layout: vertical; }
    .-narrow #options { width: 100%; }
    .-narrow #summary { width: 100%; border-left: none; padding: 0; margin-top: 1; }
    #options .row > Label { width: 9; margin: 0; }
    #status { width: 1fr; padding: 0 1; text-wrap: nowrap; text-overflow: ellipsis; }
    .hint { width: auto; text-style: dim; padding: 0 1; }
    #videosection, #soundsection, #details { height: auto; }
    #presethint { padding: 0 0 0 9; }
    #keys { width: 1fr; content-align: right middle; }
    ModalScreen { align: center middle; }
    .dialog { width: 70; max-width: 95%; height: auto; border: heavy ansi_default; padding: 1 2; }
    .dialog Label { width: 100%; margin-bottom: 1; }
    .dialog .buttons { height: 1; }
    #attaches { height: 1; }
    .row .many, .row RadioSet.many:focus { layout: grid; grid-size: 5; grid-columns: 11; grid-rows: 1; height: auto; width: 1fr; }
    .-wide #audio.many, .-wide #audio.many:focus, .-wide #attaches.many { grid-size: 4; }
    #attaches.many { height: auto; }
    .row.-double { height: auto; }
    .tall { height: 80%; }
    .tall VerticalScroll, MediaTree { height: 1fr; }
    MediaTree > .tree--cursor, MediaTree:focus > .tree--cursor {
        color: ansi_default !important; background: ansi_default !important; text-style: reverse;
    }
    MediaTree > .tree--guides, MediaTree > .directory-tree--extension, MediaTree > .directory-tree--hidden {
        color: ansi_default !important; text-style: dim;
    }
    """

    def __init__(self):
        super().__init__()
        self.register_theme(PLAIN)
        self.theme = "plain"
        self.project = Project(None, [], [], [])
        self.ready = False  # 全部文件已定位且测量完，后三页可用
        self.page = FILES
        self.clip = None  # 文件页选中的文件
        self.track = "mic1"  # 电平页选中的音轨
        self.gap = 1  # 时间线页选中的空档；没有视频时是第几张画面
        self.checked = False  # 文件页是否有检查结果可看
        self.found = []
        self.view = (0.0, 1.0)
        self.cursor_time = 0.0
        self.shown = {}  # 各输入框里程序填入或已生效的文字
        self.default_output = None
        self.details = False  # 导出页的细项是否展开
        self.compression = {}  # 降编码最近一次的选择，选回“原样”再打开时还在
        self.messages = []
        self.history = []  # 每次保存的工程内容，最后一个是现在的
        self.cancel = threading.Event()
        self.busy = self.quitting = False
        self.player = self.preview_folder = None
        self.outputs = []

    def compose(self):
        with Horizontal(id="top"):
            yield Static("bootleg", id="title")
            yield Static(id="where")
        with Horizontal(id="tabs"):
            for i, name in enumerate(PAGES):
                yield Bar(f" {i + 1} {name} ", id=f"tab{i}")
        with ContentSwitcher(id="pages", initial="page0"):
            with Vertical(id="page0"):
                with Horizontal(classes="row"):
                    yield Field(placeholder="把视频和录音拖进来，或输入路径；直接回车可浏览", id="path")
                    yield Button("[浏览]", id="browse")
                yield Files(id="files", cursor_type="row", classes="gap")
                with Horizontal(classes="row"):
                    yield Static(id="chosen")
                with Horizontal(classes="row", id="detail"):
                    with Choice(id="mic"):
                        for track in MICS:
                            yield Radio(TRACK_NAMES[track])
                    yield Label("位置")
                    yield Field(id="position", classes="time")
                    yield Button("[移除]", id="remove")
                with Horizontal(classes="row gap", id="findingsrow"):
                    yield Label("检查结果", id="findingstitle")
                    yield Static("↑↓ 选择 · 回车 处理", classes="hint")
                yield DataTable(id="findings", cursor_type="row", show_header=False)
                with Horizontal(classes="row gap"):
                    yield Button("[开始对齐 F5]", id="align")
                    yield Button("[检查对齐 F7]", id="check")
            with CanvasPage(id="page1"):
                yield Timeline(id="timeline")
                with Horizontal(classes="row", id="scenerow"):
                    yield Label("从光标起用")
                    with Choice(id="lane"):
                        for i in range(1, len(VIDEOS) + 1):
                            yield Radio(f"视频{i}")
                    yield Button("[取消切换]", id="unswitch")
                    yield Static(id="scene")
                with Horizontal(classes="row"):
                    yield Static(id="gapname")
                    with Choice(id="picture"):
                        yield Radio("黑场")
                        yield Radio("图片")
                    yield Field(placeholder="拖入图片，或输入路径后回车", id="image")
                    yield Button("[浏览]", id="pick")
                with Horizontal(classes="row", id="cutrow"):
                    yield Button("[从光标处换一张]", id="split")
                    yield Button("[删除这一段]", id="merge")
                yield Static(id="timelinehint", classes="hint")
            with CanvasPage(id="page2"):
                with Horizontal(classes="row"):
                    with Choice(id="track"):
                        for track in TRACKS:
                            yield Radio(TRACK_NAMES[track])
                yield Waves(id="waves")
                with Horizontal(classes="row"):
                    yield Label("增益")
                    yield Field(id="gain", classes="short")
                    yield Button("[自动]", id="autogain")
                    yield Label("左")
                    yield Field(id="left", classes="short")
                    yield Label("右")
                    yield Field(id="right", classes="short")
                    yield Button("[自动]", id="autobalance")
                    yield Check("修复爆音", id="declip")
                yield Static(id="levelinfo", classes="hint")
                yield Static("←→ 移动 · + - 缩放 · N 下一处爆音 · F4 预览", classes="hint")
            with FormPage(id="page3", can_focus=False):
                with Horizontal(id="columns"):
                    with Vertical(id="options"):
                        with Horizontal(classes="row", id="presetrow"):
                            yield Label("预设")
                            with Choice(id="preset"):
                                for name in PRESETS:
                                    yield Radio(name)
                        yield Static(id="presethint", classes="hint")
                        with Horizontal(classes="row", id="audiorow"):
                            yield Label("声音")
                            with Choice(id="audio"):
                                for sound in SOUNDS:
                                    yield Radio(TRACK_NAMES.get(sound, "混音"))
                        for track in TRACKS:
                            with Horizontal(classes="row", id=f"mixrow-{track}"):
                                yield Label("  " + TRACK_NAMES[track])
                                yield Field(value="" if track in ORIGINALS else "0",
                                            placeholder="不加入", id=f"mix-{track}", classes="short")
                                yield Label("dB")
                        for id, label, hint in (("start", "开始", "开头，如 3:10"),
                                                ("end", "结束", "结尾，如 1:45:00")):
                            with Horizontal(classes="row"):
                                yield Label(label)
                                yield Field(placeholder=hint, id=id)
                        yield Button("[更多设置]", id="more")
                        with Vertical(id="details"):
                            with Horizontal(classes="row"):
                                yield Label("导出")
                                with Choice(id="kind"):
                                    yield Radio("只要声音")
                                    yield Radio("视频", value=True)
                            with Horizontal(classes="row", id="picturerow"):
                                yield Label("画面")
                                yield Static(id="pictures")
                                yield Button("[去设置]", id="visual")
                            with Horizontal(classes="row", id="attachrow"):
                                yield Label("附带")
                                with Horizontal(id="attaches"):
                                    for track in TRACKS:
                                        yield Check(TRACK_NAMES[track], id=f"attach-{track}")
                            with Horizontal(classes="row", id="fillrow"):
                                yield Label("录音中断")
                                with Choice(id="fill"):
                                    yield Radio("静音", value=True)
                                    yield Radio("用原声补")
                            with Horizontal(classes="row", id="sizerow"):
                                yield Label("尺寸")
                                with Choice(id="size"):
                                    for _ in range(3):
                                        yield Radio("")
                            yield Static(id="sizehint", classes="hint")
                            with Vertical(id="videosection"):
                                with Horizontal(classes="row"):
                                    yield Label("视频编码")
                                    with Choice(id="vcodec"):
                                        for name in ("原样", "H.265", "H.264"):
                                            yield Radio(name)
                                with Horizontal(classes="row", id="vraterow"):
                                    yield Label("  码率")
                                    with Choice(id="vrate"):
                                        for name in ("高", "中", "低", "自填"):
                                            yield Radio(name)
                                    yield Field(id="mbps", classes="short")
                                    yield Label("Mbps")
                                with Horizontal(classes="row", id="vheightrow"):
                                    yield Label("  分辨率")
                                    with Choice(id="vheight"):
                                        for name in ("原样", "4K", "1080p", "720p"):
                                            yield Radio(name)
                                with Horizontal(classes="row", id="vspeedrow"):
                                    yield Label("编码速度")
                                    with Choice(id="vspeed"):
                                        yield Radio("优先")
                                        yield Radio("标准")
                            with Vertical(id="soundsection"):
                                with Horizontal(classes="row"):
                                    yield Label("音频编码")
                                    with Choice(id="acodec"):
                                        for name in ("无损", "AAC", "PCM"):
                                            yield Radio(name)
                                    yield Label(id="pcmrate")
                                with Horizontal(classes="row", id="akbpsrow"):
                                    yield Label("  码率")
                                    with Choice(id="akbps"):
                                        for kbps in KBPS:
                                            yield Radio(str(kbps))
                                    yield Label("kbps")
                                with Horizontal(classes="row", id="adepthrow"):
                                    yield Label("  位深")
                                    with Choice(id="adepth"):
                                        for depth in DEPTHS:
                                            yield Radio(f"{depth} bit{' float' if depth == 32 else ''}")
                                with Horizontal(classes="row", id="araterow"):
                                    yield Label("  采样率")
                                    with Choice(id="arate"):
                                        for _ in range(4):
                                            yield Radio("")
                            with Horizontal(classes="row", id="formatrow"):
                                yield Label("格式")
                                with Choice(id="format"):
                                    for name in FORMATS:
                                        yield Radio(name, value=name == "mkv")
                        with Horizontal(classes="row"):
                            yield Label("保存到")
                            yield Field(id="output")
                    yield Static(id="summary")
                with Horizontal(classes="row gap"):
                    yield Button("[确认导出 F6]", id="export")
                    yield Button("[在访达里显示成片]", id="reveal")
        with Horizontal(id="statusbar"):
            yield Status(id="status")
            yield Static("F1 按键 · L 日志", classes="hint")
        with Horizontal(id="bottom"):
            yield Bar("[上一步 F2]", id="previous")
            yield Bar("[下一步 F3]", id="next")
            yield Bar("[预览 F4]", id="preview")
            yield Static("Ctrl+Z 撤销 · Esc 取消 · Ctrl+Q 退出", id="keys", classes="hint")

    def on_mount(self):
        self.query_one("#files").add_columns("文件", "归属", "时长", "格式", "匹配", "位置")
        self.query_one("#findings").add_columns("", "")
        self.query_one("#reveal").display = False
        self.refresh_all()
        self.query_one("#findings" if settings.recent() else "#path").focus()

    def on_unmount(self):
        self.stop_player()
        if self.preview_folder:
            self.preview_folder.cleanup()

    # ---- 换页 ----

    def go(self, page):
        self.commit_focused()
        if page != FILES and not self.ready:
            self.write("正在处理，请稍等" if self.busy else "请先在文件页添加素材并对齐（F5）")
            return
        self.page = page
        self.query_one("#pages").current = f"page{page}"
        self.refresh_all()
        self.home()

    def home(self):
        """焦点回到这一页的主要部分。"""
        self.query_one(("#files", "#timeline", "#waves", "#preset" if self.query_one("#presetrow").display else "#start")[self.page]).focus()

    def action_row(self, step):
        """焦点移到上一行或下一行的第一个控件。"""
        if self.focused is None:
            self.home()
            return
        here = self.focused.region.y
        rows = [w for w in self.screen.focus_chain if (w.region.y - here) * step > 0]
        if rows:
            nearest = min(abs(w.region.y - here) for w in rows)
            next(w for w in rows if abs(w.region.y - here) == nearest).focus()

    def action_step(self, step):
        if len(self.screen_stack) == 1 and 0 <= self.page + step < len(PAGES):
            self.go(self.page + step)

    # ---- 显示 ----

    def quiet(self):
        """程序填写控件时，不触发“用户改了设置”的处理。"""
        return self.prevent(RadioSet.Changed, Checkbox.Changed, DataTable.RowHighlighted)

    def refresh_all(self):
        p = self.project
        for i in range(len(PAGES)):
            tab = self.query_one(f"#tab{i}")
            tab.set_class(i == self.page, "-on")
            tab.set_class(i != FILES and not self.ready, "-locked")
        where = p.path.name if p.path else ""
        self.query_one("#where").update(
            Content(f"{where} · {format_time(p.end)[:-4]}" if self.ready else where))
        self.query_one("#check").display = self.ready and bool(p.mics) and any(t in ORIGINALS for t in p.tracks)
        self.show_files()
        self.show_findings()
        if self.ready:
            self.show_gap()
            self.show_level()
            self.show_export()

    def fill(self, id, text):
        self.shown[id] = text
        field = self.query_one(f"#{id}")
        if field.value != text:
            field.value = text
            field.cursor_position = len(text)

    def press(self, id, index):
        """选中一项，同时取消其余的；index 为 None 时都不选。

        不能只设 value 等单选组自己取消旧的：在“选项已改变”的处理过程中改回去时，
        Textual 不会通知单选组，两项就会都亮着，之后也点不动。
        """
        group = self.query_one(f"#{id}")
        chosen = None if index is None else group.query(Radio)[index]
        if group.pressed_button is chosen:
            return
        with self.prevent(Radio.Changed):
            for radio in group.query(Radio):
                radio.value = radio is chosen
        group._pressed_button = chosen
        if chosen is None:
            return
        group._selected = index  # 键盘的高亮跟着走
        group.post_message(RadioSet.Changed(group, chosen))

    def show_files(self):
        table, p = self.query_one("#files"), self.project
        clips = p.files
        if self.clip not in clips:
            self.clip = clips[0] if clips else None
        with self.quiet():
            table.clear()
            for clip in clips:
                media, stream = clip.media, clip.media.video or clip.media.audio[0]
                lane = f"{self.lane(clip) + 1} {'自动' if clip.auto_mic else '手动'}"
                if media.video:
                    detail = f"{stream['codec_name']} {stream['width']}x{stream['height']}"
                    owner = f"视频{lane}" if len(p.lanes) > 1 else "视频"
                else:
                    detail = f"{stream['codec_name']} {int(stream['sample_rate']) / 1000:g}k"
                    owner = f"机位{lane}" if p.path or not clip.auto_mic else "录音"
                placed = clip.position is not None
                name = clip.file.name
                table.add_row(*(Text(x) for x in (
                    name if cell_len(name) <= 24 else set_cell_size(name, 23) + "…", owner,
                    format_time(media.duration)[:-4], detail,
                    clip.match or ("" if placed else "对不上" if p.path else "未对齐"),
                    signed_time(clip.position) if placed else "请填写" if p.path else "")))
            if self.clip:
                table.move_cursor(row=next(i for i, c in enumerate(clips) if c is self.clip))
        self.show_clip()

    def lane(self, clip):
        """文件在第几路视频或第几个机位，从 0 开始。"""
        names = VIDEOS if clip.media.video else MICS
        return next(i for i, name in enumerate(names) if any(c is clip for c in getattr(self.project, name)))

    def show_findings(self):
        table = self.query_one("#findings")
        start = not self.project.files  # 还没有素材时，这里列出最近的工程
        self.found = findings.start() if start else findings.collect(self.project) if self.checked else []
        self.query_one("#findingstitle").update("继续上次的" if start else "检查结果")
        self.query_one("#findingsrow").display = table.display = bool(self.found)
        row = table.cursor_row
        table.clear()
        for f in self.found:
            # 太长就截断文字，让右边的处理方式总能看到
            text, room = f"{f.mark} {f.text}", max(30, self.size.width - 26)
            table.add_row(Text(text if cell_len(text) <= room else set_cell_size(text, room - 1) + "…"),
                          Text(f"回车：{f.hint}" if f.hint else ""))
        if self.found:
            table.move_cursor(row=min(row, len(self.found) - 1))

    def handle(self, action):
        """处理一条检查结果：能当场改的就改，其余带用户去能改的地方。"""
        kind, *target = action
        if kind == "open":
            self.open_project(target[0])
        elif kind == "place":
            self.choose_place()
        elif kind == "clean":
            temp.clean(temp.leftovers())
            self.show_findings()
            self.write("中间文件已删除")
        elif kind == "clip":
            self.clip = target[0]
            self.show_files()
            self.query_one("#position").focus()
        elif self.refuse_while_busy():
            pass
        elif kind == "gain":
            self.track = target[0]
            self.adjust(gain="auto")
            self.show_findings()
            self.write(f"{TRACK_NAMES[self.track]}增益已设为 {self.project.levels[self.track].gain:+.1f} dB，"
                       "可在电平页调整")
        elif kind == "level":
            self.track = target[0]
            self.go(LEVELS)
            self.move_cursor(target[1])
        else:
            self.go(TIMELINE)
            if kind == "gap":
                self.gap = target[0]
                self.show_gap()
            self.move_cursor(self.project.visuals()[target[0] - 1][0] if kind == "gap" else target[0])

    def show_clip(self):
        clip = self.clip
        self.query_one("#detail").display = clip is not None
        if clip is None:
            self.query_one("#chosen").update("")
            return
        text = clip.file.name
        if clip.drift:
            text += f" · 漂移 {clip.drift * 1e6:+.1f} ppm，自动修正"
        if clip.inverted:
            text += f" · 极性与{'相机' if self.project.videos else '其他录音'}相反，混音时自动统一"
        self.query_one("#chosen").update(Content(text))
        self.query_one("#mic").display = not clip.media.video or len(self.project.videos) > 1
        with self.quiet():
            for i, radio in enumerate(self.query_one("#mic").query(Radio), 1):
                radio.label = f"{'视频' if clip.media.video else '机位'}{i}"
            self.press("mic", self.lane(clip))
        self.fill("position", "" if clip.position is None else signed_time(clip.position))

    def in_gap(self):
        return any(a <= self.cursor_time < b for a, b, _ in self.project.visuals())

    def show_gap(self):
        gaps, video = self.project.visuals(), self.project.videos
        self.gap = max(1, min(self.gap, len(gaps)))
        self.query_one("#cutrow").display = not video
        self.query_one("#merge").display = self.gap > 1
        self.query_one("#timelinehint").update(
            f"←→ 移动 · + - 缩放 · N 下一{'个空档' if video else '张画面'} · F4 预览"
            + (" · 1～4 切换 · Delete 取消切换" if len(self.project.lanes) > 1 else ""))
        self.show_scene()
        for id in ("picture", "image", "pick"):
            self.query_one(f"#{id}").display = bool(gaps)
        if not gaps:
            text = "画面没有空档"
        else:
            a, b, picture = gaps[self.gap - 1]
            text = f"{'空档' if video else '画面'}{self.gap}  {format_time(a)[:-4]} → {format_time(b)[:-4]}"
            with self.quiet():
                self.press("picture", int(picture is not None))
            self.fill("image", str(picture) if picture else "")
        self.query_one("#gapname").update(Content(text))
        self.query_one("#timeline").refresh()

    def show_scene(self):
        """光标处用的是哪一路视频，从哪里开始、为什么。"""
        p, time = self.project, self.cursor_time
        self.query_one("#scenerow").display = len(p.lanes) > 1
        if len(p.lanes) < 2:
            return
        cut = p.cut_at(time)
        scene = next((s for s in p.scenes() if s.start <= time < s.end), None)
        self.query_one("#unswitch").display = cut is not None
        with self.quiet():
            for i, radio in enumerate(self.query_one("#lane").query(Radio), 1):
                radio.display, radio.disabled = i in p.lanes, i not in p.lanes
            if scene:
                self.press("lane", scene.video - 1)
        wanted = cut.video if cut else 1
        text = f"{format_time(cut.start)} 起用视频{wanted}" if cut else ""
        if scene and scene.video != wanted:
            text += f"{'，' if text else ''}视频{wanted} 没有画面，自动换"
        self.query_one("#scene").update(Content(text))

    def switch(self, video):
        """从光标处改用第 video 路视频。"""
        p = self.project
        if len(p.lanes) < 2:
            self.write("只有一路视频，没有可以切换的画面")
            return
        try:
            if video not in p.lanes:
                raise BootlegError(f"没有视频{video}")
            time = p.switch(self.cursor_time, video)
        except BootlegError as e:
            self.write(str(e))
            self.show_scene()
            self.query_one("#scene").update(Content(str(e)))  # 导出时底部是进度条，看不到消息
            return
        moved = time - self.cursor_time
        self.save()
        self.write(f"{format_time(time)} 起用视频{video}"
                   + (f"（挪到最近的关键帧，{'晚' if moved > 0 else '早'}了 {abs(moved):.2f} 秒）" if abs(moved) >= 0.02 else ""))
        self.move_cursor(time + 1e-6)
        self.show_gap()

    def action_unswitch(self):
        p = self.project
        cut = p.cut_at(self.cursor_time) if len(p.lanes) > 1 else None
        if cut is None:
            self.write("光标处没有切换点")
            return
        p.unswitch(self.cursor_time)
        self.save()
        self.write(f"已取消 {format_time(cut.start)} 的切换")
        self.show_gap()
        self.query_one("#timeline").focus()

    def show_level(self):
        p = self.project
        if self.track not in p.tracks:
            self.track = p.tracks[0] if p.tracks else "original"
            self.track = next((t for t in MICS if t in p.tracks), self.track)
        with self.quiet():
            for track, radio in zip(TRACKS, self.query_one("#track").query(Radio)):
                radio.display, radio.disabled = track in p.tracks, track not in p.tracks
            self.fold("track", len(p.tracks))
            self.press("track", TRACKS.index(self.track))
            self.query_one("#declip").value = p.levels[self.track].declip
        level = p.levels[self.track]
        for id in ("gain", "left", "right"):
            self.fill(id, f"{getattr(level, id) + 0.0:.1f}")
        if self.track not in p.tracks:
            info = "视频没有声音"
        else:
            peaks, difference, times = levels.summary(p, self.track)
            info = (f"峰值 {levels.signed(levels.db(float(peaks.max())))} → "
                    f"{levels.signed(levels.peak_after(p, self.track))} dB")
            if abs(difference) >= 0.1:
                info += f" · {'左' if difference > 0 else '右'}声道原本响 {abs(difference):.1f} dB"
            spots = clip_spots(times)
            info += f" · 爆音 {len(spots)} 处" if spots else " · 没有爆音"
            auto = [name for key, name in (("gain", "增益"), ("balance", "平衡")) if key in level.auto]
            info += f" · {'、'.join(auto)}为自动" if auto else ""
        self.query_one("#levelinfo").update(Content(info))
        self.query_one("#waves").refresh()

    def show_export(self):
        tracks = self.project.tracks
        available = [*tracks, *(["mix"] if len(tracks) > 1 else [])]
        with self.quiet():
            for sound, radio in zip(SOUNDS, self.query_one("#audio").query(Radio)):
                radio.display, radio.disabled = sound in available, sound not in available
            self.press("audio", SOUNDS.index(self.project.sound))
            self.press("kind", int(self.project.format != "wav"))
            self.press("format", FORMATS.index(self.project.format if self.project.format in FORMATS else self.project.video_format))
        self.show_sizes()
        self.show_compression()
        self.show_presets()
        self.query_one("#formatrow").display = self.project.format != "wav"
        self.fold("audio", len(available))
        self.fold("attaches", len(tracks))
        self.query_one("#attachrow").display = len(tracks) > 1 and self.project.format != "wav"
        self.query_one("#picturerow").display = not self.project.videos and self.project.format != "wav"
        images = [picture.name for *_, picture in self.project.visuals() if picture]
        self.query_one("#pictures").update(Content(
            "黑场" if not images else images[0] if len(self.project.pictures) == 1
            else f"{len(self.project.pictures)} 段，{len(images)} 段是图片"))
        self.query_one("#fillrow").display = any(t in ORIGINALS for t in tracks) and any(t in MICS for t in tracks)
        # 换了素材就更新默认文件名；用户自己改过的不动
        default = str(self.project.default_output)
        if self.query_one("#output").value in ("", self.default_output):
            self.fill("output", default)
        self.default_output = default
        self.show_choices()

    def show_presets(self):
        p = self.project
        presets = p.presets() if p.tracks else {}
        now = p.preset
        self.query_one("#presetrow").display = self.query_one("#more").display = bool(presets)
        with self.quiet():
            for name, radio in zip(PRESETS, self.query_one("#preset").query(Radio)):
                radio.display, radio.disabled = name in presets, name not in presets
            self.press("preset", [*PRESETS].index(now) if now else None)
        hint = PRESETS.get(now, "自己调的设置")
        if now == "上传分享" and p.videos and not p.export.video:
            hint = "mp4，画面本来就适合上传，不重编码；声音 AAC"
        self.query_one("#presethint").update(hint)
        self.query_one("#presethint").display = bool(presets)
        self.query_one("#details").display = self.details or not presets
        self.query_one("#more").label = "[收起]" if self.details else "[更多设置]"

    def action_more(self):
        self.details = not self.details
        self.show_presets()

    def fold(self, id, count):
        """选项多到一行放不下时排成几行。"""
        widget = self.query_one(f"#{id}")
        widget.set_class(count > 5, "many")
        widget.parent.set_class(count > 5, "-double")

    def show_compression(self):
        """降编码的两个板块：只列出能降的选项。"""
        p = self.project
        for id, chosen, defaults in (("video", p.export.video, Video()), ("sound", p.export.sound, Sound())):
            if chosen or id not in self.compression:
                self.compression[id] = {**vars(defaults), **chosen}
        video, sound = Video(**self.compression["video"]), Sound(**self.compression["sound"])
        self.query_one("#videosection").display = bool(p.videos and p.tracks) and self.project.format != "wav"
        self.query_one("#soundsection").display = bool(p.tracks)
        if not p.tracks:
            return
        self.query_one("#vraterow").display = bool(p.export.video)
        self.query_one("#akbpsrow").display = bool(p.export.sound) and sound.codec == "aac"
        self.query_one("#adepthrow").display = bool(p.export.sound) and sound.codec == "pcm"
        self.query_one("#vspeedrow").display = hardware() and bool(p.videos and (p.export.video or p.converted))
        heights = [0]
        with self.quiet():
            self.press("vspeed", int(not p.export.fast))
            if p.videos:
                source = render._source(p)
                full = Video(video.codec).media(source).video
                heights += [h for h in HEIGHTS if h < min(full["width"], full["height"])]
                self.press("vcodec", VIDEO_CODECS.index(video.codec) if p.export.video else 0)
                self.press("vrate", [*RATES, video.rate].index(video.rate))
                self.fill("mbps", f"{video.mbps(video.media(source).video):g}")
                for height, radio in zip((0, *HEIGHTS), self.query_one("#vheight").query(Radio)):
                    radio.display, radio.disabled = height in heights, height not in heights
                self.press("vheight", (0, *HEIGHTS).index(video.height if video.height in heights else 0))
            self.press("acodec", SOUND_CODECS.index(sound.codec) if p.export.sound else 0)
            self.press("akbps", KBPS.index(sound.kbps))
            self.press("adepth", DEPTHS.index(sound.depth))
            track = self.project.sound if self.project.sound != "mix" else next((t for t in MICS if t in p.tracks), "original")
            source = int(p.clips(track)[0].media.audio[0]["sample_rate"])
            top = Sound(sound.codec).sample_rate(source)
            self.rates = [top, *(r for r in SAMPLE_RATES if r < top)]
            for i, radio in enumerate(self.query_one("#arate").query(Radio)):
                radio.display = i < len(self.rates)
                radio.disabled = not radio.display
                if radio.display:
                    radio.label = f"{self.rates[i] / 1000:g} kHz"
            self.press("arate", self.rates.index(sound.sample_rate(source)))
            self.query_one("#pcmrate").update(f"{sound.bits(source) / 1000:g} kbps" if p.export.sound and sound.codec == "pcm" else "")
        self.query_one("#vheightrow").display = bool(p.export.video) and len(heights) > 1
        self.query_one("#araterow").display = bool(p.export.sound) and len(self.rates) > 1

    def compress(self, kind, **changes):
        """改降编码的设置；codec 为空表示不降。"""
        new = {}
        if changes.get("codec") != "":
            new = {**self.compression[kind], **changes}
            {"video": Video, "sound": Sound}[kind](**new)  # 检查内容
        setattr(self.project.export, kind, new)
        self.save()
        self.rename_output()
        self.show_export()

    def rename_output(self):
        """用户自己起的名字只换扩展名；默认的名字由 show_export 更新。"""
        output = self.query_one("#output").value.strip()
        if output not in ("", self.default_output):
            self.fill("output", str(Path(output).with_suffix("." + self.project.extension)))

    def show_sizes(self):
        """成片尺寸：默认的在最前；素材规格超过三种时只列总时长最长的，但选中的总会列出。"""
        p = self.project
        images = any(picture for *_, picture in p.visuals())
        names = [n for n in p.sizes if n != "photo" or images]
        self.sizes = names[:3]
        if p.chosen_size in names[3:]:
            self.sizes[2] = p.chosen_size
        self.query_one("#sizerow").display = len(names) > 1 and self.project.format != "wav"
        self.query_one("#sizehint").display = len(names) > 1 and self.project.format != "wav" and bool(p.videos)
        with self.quiet():
            for i, radio in enumerate(self.query_one("#size").query(Radio)):
                radio.display = i < len(self.sizes)
                radio.disabled = not radio.display
                if radio.display:
                    radio.label = SIZE_NAMES.get(self.sizes[i], self.sizes[i]) if not p.videos else self.sizes[i]
            self.press("size", self.sizes.index(p.chosen_size) if p.chosen_size in self.sizes else 0)
        if p.videos:
            scenes = p.scenes()
            self.query_one("#sizehint").update(Content("需要转换  " + " · ".join(
                f"{name} {render.clock(sum(s.end - s.start for s in scenes if look(s.clip) != look(clip)))}"
                for name, clip, _ in p.formats if name in self.sizes)))

    def show_choices(self):
        """声音选项之间的联动，以及摘要。"""
        for track in TRACKS:
            present = track in self.project.tracks
            self.query_one(f"#attach-{track}").display = present and track != self.project.sound
            self.query_one(f"#mixrow-{track}").display = present and self.project.sound == "mix"
        try:
            options = self.export_options()
            rows = pipeline.summary(self.project, **options)
            self.remember_export()
            content = Content("\n").join(Content.assemble(
                (set_cell_size(name, 7), "dim"), text) for name, text in rows)
        except BootlegError as e:
            content = Content(str(e))
        self.query_one("#summary").update(Content.assemble(("摘要\n", "bold"), content))

    def read_export(self):
        """导出页现在的设置。"""
        text = {id: self.query_one(f"#{id}").value.strip()
                for id in ("start", "end", *(f"mix-{t}" for t in TRACKS))}
        return replace(
            self.project.export,
            attach=[t for t in TRACKS if self.query_one(f"#attach-{t}").value],
            mix={t: number(text[f"mix-{t}"]) for t in TRACKS if text[f"mix-{t}"]},
            fill=self.query_one("#fill").pressed_index == 1, start=text["start"], end=text["end"])

    def remember_export(self):
        """导出页的设置有变化就存进工程。只在设置有效时调用。"""
        new = self.read_export()
        if new != self.project.export:
            self.project.export = new
            self.save()

    def restore_export(self):
        saved = self.project.export
        self.details = self.details or self.project.preset is None  # 不是预设的，直接看到细项
        with self.quiet():
            for track in TRACKS:
                self.query_one(f"#attach-{track}").value = track in saved.attach
                self.fill(f"mix-{track}", f"{saved.mix[track]:g}" if track in saved.mix else "")
            self.press("fill", int(saved.fill))
        self.fill("start", saved.start)
        self.fill("end", saved.end)
        self.fill("output", "")  # 换了工程，保存位置重新按默认生成

    def export_options(self):
        output = self.query_one("#output").value.strip()
        if not output:
            raise BootlegError("请填写保存位置")
        p = replace(self.project, export=self.read_export())
        return dict(output=Path(output).expanduser(), **p.export_options())

    # ---- 光标与缩放 ----

    def move_cursor(self, time, reach=0.0):
        """移动光标；reach 秒以内有空档、又没有正好落在空档里时，落到那个空档的开头。"""
        end = self.project.end
        self.cursor_time = min(max(0.0, time), end)
        if reach and not self.in_gap():
            near = [a for a, b, _ in self.project.visuals()
                    if a < self.cursor_time + reach and b > self.cursor_time - reach]
            if near:
                self.cursor_time = min(near, key=lambda a: abs(a - self.cursor_time))
        a, b = self.view
        if not a <= self.cursor_time <= b:
            a = min(max(0.0, self.cursor_time - (b - a) / 2), end - (b - a))
            self.view = (a, a + b - self.view[0])
        for number, (a, b, _) in enumerate(self.project.visuals(), 1):
            if a <= self.cursor_time < b and number != self.gap:
                self.gap = number
                self.show_gap()
        self.show_cursor()

    def zoom(self, factor):
        end = self.project.end
        a, b = self.view
        width = min(end, max(min(MIN_VIEW, end), (b - a) * factor))
        # 光标在屏幕上的位置不变
        ratio = (self.cursor_time - a) / (b - a)
        start = min(max(0.0, self.cursor_time - ratio * width), end - width)
        self.view = (start, start + width)
        self.show_cursor()

    def show_cursor(self):
        self.query_one("#where").update(Content(
            f"{self.project.path.name} · {format_time(self.project.end)[:-4]}"
            f" · 光标 {format_time(self.cursor_time)}"))
        self.show_scene()
        for canvas in self.query(Canvas):
            canvas.refresh()

    # ---- 文件 ----

    def refuse_while_busy(self):
        if self.busy:
            self.write("正在处理，完成或取消后再改")
        return self.busy

    def on_paste(self, event):
        paths = parse_paths(event.text)
        if paths and len(self.screen_stack) == 1:
            self.add_files(paths)

    def add_files(self, paths):
        if self.refuse_while_busy():
            return
        p, added = self.project, 0
        if sum(path.suffix.lower() in IMAGES for path in paths) > 1:
            self.write("一次只能放一张图片，请先选中要换的位置，再逐张拖入")
            return
        for path in paths:
            suffix = path.suffix.lower()
            if suffix == ".toml":
                self.open_project(path)
                return
            if suffix in IMAGES:
                if self.ready and self.page == TIMELINE and p.visuals():
                    self.set_picture(path)
                elif self.ready and self.page == EXPORT and not p.videos and len(p.pictures) == 1:
                    self.set_picture(path)
                    self.show_export()
                else:
                    self.write("图片用于填充画面空档，或给没有视频的录音配图，请在时间线页选中位置后再拖入")
                continue
            try:
                self.clip = p.add(path)
                added += 1
            except BootlegError as e:
                self.write(str(e))
        if added:
            self.ready = self.checked = False
            self.write(f"添加了 {added} 个文件，按 F5 对齐")
            self.go(FILES)

    def open_project(self, path):
        try:
            p = project.load(path)
            for clip in p.files:
                clip.media  # 现在就发现缺失的文件
        except BootlegError as e:
            self.write(f"错误：{e}")
            return
        self.project, self.clip, self.history = p, None, []
        settings.remember(path)
        self.restore_export()
        self.settle(f"已打开 {path.name}")

    def action_remove(self):
        if self.clip is None or self.refuse_while_busy():
            return
        self.project.remove(self.clip)
        self.write(f"已移除 {self.clip.file.name}（只是移出工程，文件还在）")
        self.clip = None
        self.settle()

    def set_mic(self, index):
        if self.refuse_while_busy():
            self.show_clip()
            return
        self.project.move(self.clip, index)
        self.settle()

    # ---- 对齐 ----

    @work
    async def action_align(self):
        if self.busy or len(self.screen_stack) > 1:
            return
        p = copy.deepcopy(self.project)
        if not p.files:
            self.write("请先添加视频或录音")
            return
        if p.path is None:
            first = min(p.videos or p.mics, key=lambda c: c.file.name).file.resolve()
            if settings.folder() is None and not await self.ask_place(first):
                return
            p.path = self.new_path(first)
            if p.path is None:
                return
            if p.path.exists() and not await self.push_screen_wait(Confirm(
                    f"已经有工程文件 {p.path.name}，重新建立会覆盖它。\n"
                    "要继续用原来的工程，请取消后把它拖进来。", "覆盖")):
                return

        def job(log, on_progress):
            project.realign(p, log, on_progress)
            return p

        if not self.busy:
            self.start_job("对齐", job, self.aligned)

    async def ask_place(self, footage=None):
        """问新工程放在哪里并记住；取消时返回 False。"""
        folder = await self.push_screen_wait(Place(footage))
        if folder is None:
            return False
        settings.set_folder(folder)
        return True

    @work
    async def choose_place(self):
        if await self.ask_place():
            self.show_findings()

    def new_path(self, first):
        """新工程的路径；文件夹不能用时返回 None。"""
        folder = settings.folder()
        if not folder:
            return first.with_suffix(".toml")
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.write(f"错误：工程文件夹 {folder} 不能用：{e.strerror}。请重新选择")
            settings.set_folder(None)
            return None
        # 相机的文件名常常重复：别的演出用掉的名字要避开，同一个素材的工程才问要不要覆盖
        for n in itertools.count(1):
            path = Path(folder, f"{first.stem}{f' {n}' if n > 1 else ''}.toml")
            try:
                if not path.exists() or any(c.file.resolve() == first for c in project.load(path).files):
                    return path
            except BootlegError:  # 读不出来的，更不能覆盖
                pass

    def aligned(self, p):
        settings.remember(p.path)
        mine = self.project
        for name in ("path", "cuts", *VIDEOS, *MICS):
            setattr(mine, name, getattr(p, name))
        self.clip = None
        self.settle("对齐完成" + ("，请核对“归属”一列" if p.mics else ""))
        if self.project.cut_only:
            self.landing = EXPORT

    landing = None  # 测量完成后自动前往的页

    def settle(self, message=None):
        """素材或位置变了：保存，检查，补上缺的测量，然后开放后三页。"""
        p = self.project
        self.ready, self.landing, self.checked = False, None, False
        if p.path is None or not p.files:
            self.refresh_all()
            return
        missing = [c.file.name for c in p.files if c.position is None]
        try:
            if missing:
                raise BootlegError(f"对不上：{'、'.join(missing)}。请选中后填写位置，或移除")
            p.check()
        except BootlegError as e:
            self.save()
            self.write(str(e))
            self.checked = True
            self.go(FILES)
            return
        self.refresh_all()

        def job(log, on_progress):
            levels.measure_all(p, log, on_progress)
            p.scenes()  # 顺便在后台查好关键帧，免得界面停顿

        self.start_job("测量", job, lambda _: self.settled(message))

    def settled(self, message):
        p = self.project
        for track in p.tracks:
            if p.levels[track].auto:
                levels.adjust(p, track)
        self.save()
        self.view = (0.0, p.end)
        self.cursor_time = min(self.cursor_time, p.end)
        self.ready = self.checked = True
        self.refresh_all()
        if message:
            todo = sum(f.mark == "!" for f in self.found)
            self.write(f"{message}；" + (f"有 {todo} 项需要处理，见检查结果" if todo else
                                        "没有发现问题，可以按 F6 导出" if not self.query_one("#check").display else
                                        "没有发现问题，F7 听一下对齐，F6 导出"))
        if self.landing is not None:
            self.go(self.landing)

    def save(self):
        text = self.project.text()
        if text != next(reversed(self.history), None):
            self.history = [*self.history[-99:], text]
        try:
            self.project.save()
        except OSError as e:
            self.write(f"错误：工程没有保存成功：{e}")

    def action_undo(self):
        """回到上一次保存的样子；文字还没生效时只撤销文字。"""
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        field, before = self.focused, self.project
        if isinstance(field, Field) and field.value != self.shown.get(field.id, ""):
            self.fill(field.id, self.shown.get(field.id, ""))
            return
        past = list(self.history)
        if past and before.text() == past[-1]:
            past.pop()
        if not past:
            self.write("没有可以撤销的改动")
            return
        try:
            p = project.load(before.path, past.pop())
            known = {c.file.resolve(): c for c in before.files}
            for clip in p.files:
                if same := known.get(clip.file.resolve()):  # 文件没变，读过的信息接着用
                    vars(clip).update({k: v for k, v in vars(same).items() if k not in vars(Clip(clip.file))})
                clip.media
        except BootlegError as e:
            self.write(f"错误：不能撤销：{e}")
            return
        output = self.query_one("#output").value.strip()
        self.project, self.clip, self.history = p, None, past
        self.restore_export()
        if output != self.default_output:  # 用户自己起的名字留着
            self.fill("output", output)
            self.rename_output()
        self.write("已撤销上一步改动" + (f"，还可以撤销 {len(past)} 步" if past else ""))
        self.settle()

    # ---- 修改设置 ----

    def commit_focused(self):
        """按功能键时输入框还没失去焦点，先让里面的内容生效。"""
        if isinstance(self.focused, Field) and self.focused.id != "path":
            self.commit(self.focused)

    def on_input_submitted(self, event):
        if event.input.id != "path":
            self.commit(event.input)
        elif not event.value.strip():
            self.browse(MEDIA)
        else:
            paths = parse_paths(event.value)
            if paths:
                event.input.clear()
                self.add_files(paths)
            else:
                self.write(f"找不到文件：{event.value.strip()}")

    def on_input_blurred(self, event):
        if event.input.id != "path":
            self.commit(event.input)

    def commit(self, field):
        id, text = field.id, field.value.strip()
        if text == self.shown.get(id, ""):
            return
        try:
            if id == "position":
                self.set_position(text)
            elif id in ("gain", "left", "right"):
                self.adjust(**{id: number(text)})
            elif id == "image":
                paths = parse_paths(text)
                if not paths:
                    raise BootlegError(f"找不到图片：{text}")
                self.set_picture(paths[0])
            elif id == "mbps":
                self.compress("video", rate=number(text, "Mbps 数，如 8"))
            else:
                self.shown[id] = text
                if id == "output" and Path(text).suffix.lower()[1:] in (*FORMATS, "wav", "m4a"):
                    self.project.follow_output(text, self.compression["sound"])
                    self.save()
                    self.show_export()
                self.show_choices()
        except BootlegError as e:
            self.write(f"错误：{e}")
            self.fill(id, self.shown.get(id, ""))

    def set_position(self, text):
        if self.project.path is None:
            raise BootlegError("请先按 F5 对齐，再手动改位置")
        if self.busy:
            raise BootlegError("正在处理，完成或取消后再改")
        seconds = parse_time(text.removeprefix("-"))
        self.project.place(self.clip, -seconds if text.startswith("-") else seconds)
        self.settle(f"已修改 {self.clip.file.name} 的位置，请用预览核对")

    def set_picture(self, path):
        p = self.project
        if p.videos:
            p.set_gap(path, self.gap)
        else:
            p.change_picture(p.pictures[self.gap - 1].start, path)
        self.write(f"{'空档' if p.videos else '画面'}{self.gap} 现在是{'黑场' if path is None else ' ' + path.name}"
                   "；同一张图片可以用在多处，点图或按 N 选下一处")
        self.save()
        self.show_gap()

    def action_split(self):
        """没有视频时，从光标处开始换一张画面，先放黑场。"""
        p = self.project
        if any(abs(x.start - self.cursor_time) < 0.05 for x in p.pictures) or self.cursor_time > p.end - 0.05:
            self.write("请先把光标移到要换画面的时间")
            return
        p.change_picture(self.cursor_time, None)
        self.gap = next(i for i, x in enumerate(p.pictures, 1) if x.start == self.cursor_time)
        self.save()
        self.show_gap()
        self.write("已从光标处分开，把图片拖进来，或保持黑场")

    def action_merge(self):
        del self.project.pictures[self.gap - 1]
        self.gap -= 1
        self.save()
        self.show_gap()
        self.query_one("#timeline").focus()

    def action_visual(self):
        self.go(TIMELINE)

    def adjust(self, **changes):
        if self.track in self.project.tracks:
            levels.adjust(self.project, self.track, **changes)
            self.save()
        self.show_level()

    def on_data_table_row_selected(self, event):
        if event.data_table.id == "files":
            if self.clip:
                self.query_one("#mic").focus()
        elif self.found[event.cursor_row].action:
            self.handle(self.found[event.cursor_row].action)

    def on_data_table_row_highlighted(self, event):
        if event.data_table.id != "files":
            return
        p = self.project
        clips = p.files
        if 0 <= event.cursor_row < len(clips):
            self.clip = clips[event.cursor_row]
            self.show_clip()

    def on_radio_set_changed(self, event):
        id, index = event.radio_set.id, event.index
        if id == "mic":
            self.set_mic(index)
        elif id == "lane":
            self.switch(index + 1)
        elif id == "picture":
            if index == 0:
                self.set_picture(None)
            else:
                self.query_one("#image").focus()
        elif id == "track":
            self.track = TRACKS[index]
            self.show_level()
        elif id == "size":
            if self.ready:
                self.project.size = self.sizes[index] if index else "auto"
                self.save()
                self.show_export()
        elif id in ("kind", "format"):
            if not self.ready:
                return
            self.project.export.format = (
                FORMATS[index] if id == "format" else self.project.video_format if index else "wav")
            self.save()
            self.rename_output()
            self.show_export()
        elif id == "preset":
            if self.ready:
                name = [*PRESETS][index]
                vars(self.project.export).update(self.project.presets()[name])
                self.save()
                self.rename_output()
                self.show_export()
        elif id == "vspeed":
            if self.ready:
                self.project.export.fast = index == 0
                self.save()
                self.show_choices()
        elif id in ("vcodec", "vrate", "vheight", "acodec", "akbps", "adepth", "arate"):
            if not self.ready:
                return
            if id == "vcodec":
                self.compress("video", codec=VIDEO_CODECS[index])
            elif id == "vrate" and index == len(RATES):
                self.query_one("#mbps").focus()
            elif id == "vrate":
                self.compress("video", rate=[*RATES][index])
            elif id == "vheight":
                self.compress("video", height=(0, *HEIGHTS)[index])
            elif id == "acodec":
                self.compress("sound", codec=SOUND_CODECS[index])
            elif id == "akbps":
                self.compress("sound", kbps=KBPS[index])
            elif id == "adepth":
                self.compress("sound", depth=DEPTHS[index])
            else:
                self.compress("sound", rate=self.rates[index] if index else 0)
        elif self.ready:
            if id == "audio":
                self.project.export.audio = SOUNDS[index]
                self.save()
            self.show_choices()

    def on_checkbox_changed(self, event):
        if event.checkbox.id != "declip":
            self.show_choices()
        elif not event.value:
            self.adjust(declip=False)
        elif self.refuse_while_busy():
            self.show_level()
        else:
            self.repair()

    def repair(self):
        track, p = self.track, self.project

        def job(log, on_progress):
            clips = p.clips(track)
            for i, clip in enumerate(clips):
                levels.measure(p, clip, True, log, lambda f: on_progress((i + f) / len(clips)))

        def done(_):
            levels.adjust(p, track, declip=True)
            self.save()
            self.show_level()
            self.write("爆音已修复，请用预览对比效果")

        self.start_job("修复爆音", job, done)

    # ---- 预览与导出 ----

    def action_preview(self):
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        self.commit_focused()
        if not self.ready:
            self.write("请先对齐（F5）")
            return
        p = copy.deepcopy(self.project)
        try:
            if not p.tracks:
                raise BootlegError("没有声音的视频无法预览")
            options = {k: v for k, v in self.export_options().items() if k in ("audio", "mix", "fill")}
        except BootlegError as e:
            self.write(f"错误：{e}")
            return
        at = max(0.0, min(self.cursor_time, p.end - 1))
        folder = self.player_folder()
        self.start_job("预览", lambda log, on_progress: render.render_preview(
            p, folder, at, log=log, run=self.runner(on_progress), **options), self.play)

    def action_check(self):
        """文件页听选中的文件，其他页听要导出的机位；电平页听选中的机位。"""
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        self.commit_focused()
        if not self.ready:
            self.write("请先对齐（F5）")
            return
        p, folder = self.project, self.player_folder()
        only, track = self.clip if self.page == FILES else None, self.track if self.page == LEVELS else None
        self.start_job("准备检查", lambda log, on_progress: render.render_check(p, folder, track, only, log=log), self.play)

    def player_folder(self):
        """关掉正在放的，返回放预览文件的文件夹。"""
        self.stop_player()
        if self.preview_folder is None:
            self.preview_folder = temp.Space(self.project.path.parent)
        return self.preview_folder.name

    def play(self, command):
        self.player = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def stop_player(self):
        if self.player and self.player.poll() is None:
            self.player.terminate()
            self.player.wait()

    def runner(self, on_progress):
        return partial(ffmpeg.run_quiet, on_progress=on_progress, cancel=self.cancel)

    @work
    async def action_export(self):
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        if self.page != EXPORT:  # 先看摘要
            self.go(EXPORT)
            return
        self.commit_focused()
        p = copy.deepcopy(self.project)
        try:
            options = self.export_options()
            output = options["output"]
            pipeline.summary(p, **options)  # 先发现设置错误，免得白问一次覆盖
        except BootlegError as e:
            self.write(f"错误：{e}")
            return
        if output.exists() and not await self.push_screen_wait(
                Confirm(f"文件已存在，要覆盖吗？\n{output}", "覆盖")):
            return
        short = pipeline.shortage(p, **options)
        if short and not await self.push_screen_wait(Confirm(f"{short}。\n这是估算，仍然要导出吗？", "仍然导出")):
            return
        if not self.busy:
            self.start_job("导出", lambda log, on_progress: pipeline.export(
                p, overwrite=True, log=log, run=self.runner(on_progress), force=True, **options), self.exported)

    def exported(self, output):
        self.outputs.append(output)
        self.write(f"导出完成：{output.name}")
        desktop.notify(f"导出完成：{output.name}")
        if desktop.MAC:
            self.query_one("#reveal").display = True
            if self.page == EXPORT and len(self.screen_stack) == 1:
                self.call_after_refresh(self.query_one("#reveal").focus)

    def action_reveal(self):
        desktop.reveal(self.outputs[-1])

    # ---- 后台任务 ----

    def start_job(self, label, job, done):
        self.cancel.clear()
        self.busy = True
        self.query_one(Status).show(label, 0.0)
        self.run_job(label, job, done)

    @work(thread=True)
    def run_job(self, label, job, done):
        def on_progress(fraction, step=""):
            if self.cancel.is_set():
                raise ffmpeg.Cancelled("已取消")
            text = f"{label}：{step}" if step else label
            if fraction >= 0.9995:  # 画面和声音都写完了，ffmpeg 还在整理文件
                text += "（收尾）"
            self.call_from_thread(self.query_one(Status).show, text, fraction)

        result = error = None
        try:
            result = job(log=lambda text: self.call_from_thread(self.write, text),
                         on_progress=on_progress)
        except ffmpeg.Cancelled as e:
            error = str(e)
        except BootlegError as e:
            error = f"错误：{e}"
        except Exception as e:  # 界面不能因为后台异常而崩溃
            error = f"意外错误：{type(e).__name__}: {e}"
        self.call_from_thread(self.finish_job, done, result, error)

    def finish_job(self, done, result, error):
        self.busy = False
        self.query_one(Status).clear()
        if self.quitting:
            self.exit()
        elif error:
            self.write(error)
            if done == self.exported and not self.cancel.is_set():
                desktop.notify("导出没有完成，请回到 bootleg 查看")
            self.refresh_all()  # 没做成的设置要恢复原样
        else:
            done(result)

    def action_cancel(self):
        if self.busy:
            self.cancel.set()
        else:
            self.home()

    async def action_quit(self):
        """有任务时先取消，等半成品清理完再退出。"""
        if self.busy:
            self.quitting = True
            self.cancel.set()
        else:
            self.exit()

    # ---- 其他 ----

    def on_button_pressed(self, event):
        id = event.button.id
        if id.startswith("tab"):
            self.go(int(id[3:]))
        elif id in ("previous", "next"):
            self.action_step(1 if id == "next" else -1)
        elif id == "autogain":
            self.adjust(gain="auto")
        elif id == "autobalance":
            self.adjust(balance="auto")
        elif id == "browse":
            self.browse(MEDIA)
        elif id == "pick":
            self.browse(IMAGES)
        else:
            getattr(self, f"action_{id}")()

    @work
    async def browse(self, extensions):
        folder = self.clip.file.resolve().parent if self.clip else Path.cwd()
        paths = await self.push_screen_wait(Picker(folder, extensions))
        if paths:
            self.add_files(paths)

    def action_help(self):
        if len(self.screen_stack) == 1:
            self.push_screen(LogView([KEYS], "按键", end=False))

    def action_log(self):
        if len(self.screen_stack) == 1:
            self.push_screen(LogView(self.messages))

    def write(self, text):
        self.messages.append(text)
        self.query_one(Status).say(text)


def main():
    app = BootlegApp()
    app.run()
    for output in app.outputs:
        print(f"输出    {output}")
    return app.return_code or 0
