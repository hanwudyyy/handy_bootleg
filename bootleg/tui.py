"""全屏终端界面：文件、电平、时间线、导出四页。只负责显示和输入，处理都在其他模块；控件在 widgets.py。"""

import copy
import itertools
import math
import os
import re
import subprocess
import threading
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path

from rich.cells import cell_len, set_cell_size
from textual import work
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.widgets import Button, ContentSwitcher, Static

from . import compress, desktop, ffmpeg, findings, lang, levels, pipeline, player, project, render, settings, temp
from .compress import DEPTHS, HEIGHTS, KBPS, SAMPLE_RATES, Sound, Video
from .ffmpeg import BootlegError
from .lang import T
from .levels import clip_spots
from .project import (
    EARLY, IMAGES, MICS, ORIGINALS, TRACKS, VIDEOS, Clip, Project, parse_time,
)
from .widgets import (
    INDENT, MEDIA, PALETTES, QUOTES, THEMES, Ask, Bar, Canvas, Confirm, Field, Listing, LogView, Menu, Parts, Picker, Place,
    Report, Row, Rows, Segment, Status, Timeline, Underline, Waves, bind, brief, keys, label_width, parse_paths,
    track_name,
)
from .windows import WINDOWS

MOVES = {"<": -0.2, ">": 0.2, ",": -1, ".": 1, "LEFT": -5, "RIGHT": 5, "Shift+LEFT": -30, "Shift+RIGHT": 30}  # 播放窗口里移动光标的键，秒

PAGES = ("文件", "电平", "时间线", "导出")
FILES, LEVELS, TIMELINE, EXPORT = range(4)
BUTTONS = {"align": "对齐", "export": "导出", "reveal": "在资源管理器中显示" if WINDOWS else "在访达中显示"}
FORMATS = ("mov", "mkv", "mp4")
APPEARANCES = {"auto": "跟随系统", "dark": "深色", "light": "浅色"}
TONGUES = {"auto": "跟随系统", "zh": "中文", "en": "English"}
CODECS = {"h264": "H.264", "hevc": "H.265", "prores": "ProRes", "mjpeg": "MJPEG", "av1": "AV1", "vp9": "VP9",
          "aac": "AAC", "mp3": "MP3", "flac": "FLAC", "alac": "ALAC", "ac3": "AC-3", "eac3": "E-AC-3", "opus": "Opus"}
MBPS = (1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200)  # ←→ 调码率时的各档
STEP = 0.5  # dB；←→ 调增益时的一格
MIN_VIEW = 10.0  # 秒；放大到这么窄为止

KEYS = """\
通用
  tab  shift+tab    下一页、上一页，首尾相接
  ↑ ↓               选择，首尾相接
  ← →               更改当前项；时间线和波形上移动光标
  回车              编辑、确定
  0–9               直接输入当前项的数值
  esc               取消编辑；处理中则取消任务
  空格              文件页：试听对齐，L 原声，R 录音
                    其他页：从光标处播放、暂停
                    播放窗口：a 切换音轨，q 关闭
  ctrl+z            撤销，可连续撤销
  t                 外观：跟随系统、深色、浅色
  l                 日志
  ctrl+q            退出

文件
  a                 添加文件；也可以拖入
  delete            移出工程，不删除文件

电平
  a                 当前项设为自动
  n                 下一处削波

时间线
  ↑ ↓               上一处、下一处边界
  1–4               从光标处切换到该路视频，播放中也可以
  i  o              从光标处开始、到光标处结束；可标多个选段
  ,  .              光标在边界上时，边界一起移动
                    播放中移动刚过的边界；无重编码按关键帧
  v                 列表：选段、段落
  回车              编辑选段名称、空档画面、视频源
  n                 下一空档
  delete            删除列表中当前的选段或切换点

电平、时间线
  ,  .              移动 1 秒，加 shift 为 0.2 秒
  ← →               移动 5 秒，加 shift 为 30 秒；放大后减小
  + -               缩放
  g                 跳到指定时间
  home  end         开头、结尾

功能键
  F1 按键  F2 上一页  F3 下一页  F4 预览
  F5 对齐  F6 导出    F7 试听对齐"""


def number(text, unit="dB"):
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise BootlegError(T("无效数值 {!r}，单位为 {}", text, unit))
    return value


def decibels(value):
    return f"{value + 0.0:.1f} dB" if abs(value) < 0.05 else f"{value:+.1f} dB"


def full_scale(value):
    return f"{'0.0' if abs(value) < 0.05 else levels.signed(value)} dBFS"


def short(path):
    path, home = Path(path), Path.home()
    return f"~{os.sep}{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def kilohertz(rate):
    return f"{rate / 1000:g} kHz"


def video_format(clip):
    """编码、尺寸、帧率、码率。"""
    s = clip.media.video
    turned = ffmpeg.rotation(s) in (90, 270)
    width, height = (s["height"], s["width"]) if turned else (s["width"], s["height"])
    fields = s.get("field_order", "progressive") not in ("progressive", "unknown")
    rate = f"{round(ffmpeg.frame_rate(s) * (2 if fields else 1), 2):g}{'i' if fields else 'p'}"
    return [CODECS.get(s["codec_name"], s["codec_name"]), f"{width}×{height}", rate, f"{render.video_bitrate(clip) / 1e6:.3g} Mbps"]


def readable(text):
    """“160x120 hevc yuv420p10le”一类的规格换成常用写法。"""
    def word(w):
        if m := re.fullmatch(r"yuvj?(\d)(\d)(\d)p(\d*).*", w):
            return f"{m[1]}:{m[2]}:{m[3]} {m[4] or 8}-bit"
        return CODECS.get(w) or re.sub(r"^(\d+)x(\d+)$", r"\1×\2", w)
    return " ".join(map(word, text.split()))


def source_note(value, source):
    return T("同源") if value == source else T("源 {}", source)


def video_depth(pixels):
    if pixels in ("p210le", "p010le"):
        return "10-bit " + ("4:2:2" if pixels == "p210le" else "4:2:0")
    if m := re.fullmatch(r"yuva?j?(\d)(\d)(\d)p(\d*).*", pixels):
        return f"{m[4] or 8}-bit {m[1]}:{m[2]}:{m[3]}"
    return pixels


def sound_format(stream):
    """编码或位深、采样率。"""
    codec, form = stream["codec_name"], stream["sample_fmt"]
    depth = ("32-bit float" if form.startswith("flt") else "64-bit float" if form.startswith("dbl") else
             "16-bit" if form.startswith("s16") else f"{stream.get('bits_per_raw_sample') or 24}-bit")
    known = CODECS.get(codec, codec)
    if codec.startswith("pcm_"):
        return [depth, kilohertz(int(stream["sample_rate"]))]
    return [known, *([depth] if codec in ("flac", "alac") else []), kilohertz(int(stream["sample_rate"]))]


def key_line(line):
    """按键说明的一行：小标题、键名和作用各一种颜色。"""
    if not line.startswith(" "):
        return Content.assemble((line, "bold $lavender"))
    if line.startswith("  F"):
        return Content.assemble(*((part, "$text" if re.fullmatch(r"F\d", part) else "$secondary")
                                  for part in re.split(r"(F\d)", line)))
    split = next((i for i in range(len(line)) if cell_len(line[:i]) == 20), len(line))
    return Content.assemble((line[:split], "$text"), (line[split:], "$secondary"))


class Page(Vertical):
    """焦点在哪个控件上，这一页的快捷键都有效。"""

    BINDINGS = [
        bind("plus,equals_sign", "zoom(0.5)"), bind("minus", "zoom(2.0)"), bind("n", "next"),
        bind("comma", "nudge(-1)"), bind("full_stop", "nudge(1)"), bind("g", "jump"),
        bind("less_than_sign", "nudge(-0.2)"), bind("greater_than_sign", "nudge(0.2)"),
        bind("i", "trim(0)"), bind("o", "trim(1)"), bind("v", "swap"),
        *(Binding(str(i), f"switch({i})") for i in range(1, len(VIDEOS) + 1)),
        Binding("delete,backspace", "delete"),
    ]

    def action_zoom(self, factor):
        if self.query(Canvas):
            self.app.zoom(factor)

    def action_nudge(self, seconds):
        if self.query(Canvas):
            self.app.attempt(self.app.nudge, seconds)

    def action_trim(self, side):
        if self.id == "page2":
            self.app.attempt(self.app.trim, side)

    def action_swap(self):
        if self.id == "page2" and self.app.both:
            self.app.swap_list()

    def action_jump(self):
        if self.query(Canvas):
            self.app.push_screen(Ask(T("跳到"), T("时间，如 42:10 或 1:02:03.5"),
                                     lambda text: self.app.move_cursor(parse_time(text.replace(chr(0xFF1A), ":")))))

    def action_next(self):
        for canvas in self.query(Canvas):
            canvas.action_next()

    def action_switch(self, video):
        if self.id == "page2":
            self.app.attempt(self.app.switch, video)

    def action_delete(self):
        if self.id == "page0":
            self.app.action_remove()
        elif self.id == "page2":
            self.app.delete_pick() if self.app.listed == "picks" else self.app.action_unswitch()


class BootlegApp(App):
    TITLE = "handy_bootleg"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("tab", "tab(1)", priority=True),
        Binding("shift+tab", "tab(-1)", priority=True),
        Binding("f1", "help", priority=True),
        Binding("f2", "step(-1)", priority=True),
        Binding("f3", "step(1)", priority=True),
        Binding("f4", "preview", priority=True),
        Binding("f5", "align", priority=True),
        Binding("f6", "export", priority=True),
        Binding("f7", "check", priority=True),
        Binding("ctrl+z", "undo", priority=True),
        bind("question_mark", "help"),
        Binding("space", "listen"),
        bind("l", "log"),
        bind("a", "auto"),
        bind("t", "appearance(1)"),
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
    Screen { layers: base edit; background: $canvas; color: $text; padding: 1 2 0 2; }
    #top, Underline { height: 1; }
    #title { width: auto; background: $lavender; color: $ink; text-style: bold; padding: 0 1; margin-right: 1; }
    #where { width: 1fr; text-align: right; color: $muted; text-wrap: nowrap; text-overflow: ellipsis; }
    #pages { height: 1fr; }
    #page0, #page1, #page2, #page3 { height: 100%; }
    #status, #keys { height: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    Rows { height: auto; text-wrap: nowrap; text-overflow: ellipsis; }
    VerticalScroll { height: 1fr; }
    Segment { height: 1; margin-bottom: 1; }
    Canvas { text-wrap: nowrap; }
    Timeline { height: auto; }
    Waves { height: 1fr; min-height: 5; margin-bottom: 1; }
    Parts { height: 1fr; text-wrap: nowrap; }
    #edge { height: 1; dock: bottom; text-wrap: nowrap; text-overflow: ellipsis; }
    .foot { height: 1; margin: 1 0; }
    #page3 .foot { margin-bottom: 0; }
    .foot Static { width: 1fr; text-wrap: nowrap; text-overflow: ellipsis; color: $secondary; }
    Field, Field:focus { border: none; height: 1; padding: 0; background: $surface; color: $text; background-tint: $canvas 0%; }
    Field > .input--placeholder { color: $muted; }
    #edit { layer: edit; position: absolute; display: none; }
    Button, Button:hover, Button.-active {
        border: none !important; height: 1; min-width: 0; width: auto; padding: 0 1; margin-right: 2;
        color: $lavender; background: $sel; text-style: none; tint: $canvas 0%; background-tint: $canvas 0%;
    }
    Button:focus { color: $ink; background: $orchid; text-style: bold; }
    Bar, Bar:hover, Bar.-active { color: $secondary; background: $canvas; margin-right: 0; }
    Bar.-on, Bar.-on:hover { color: $lavender; text-style: bold; }
    Bar.-locked { color: $muted; }
    ModalScreen { align: center middle; background: $canvas 60%; padding: 0; }
    .dialog { width: 70; max-width: 95%; height: auto; max-height: 95%; background: $canvas; border: round $line; padding: 1 2; }
    .small { width: 46; }
    .dialog Label { width: 100%; margin-bottom: 1; }
    .dialog Rows { max-height: 14; }
    Report Label { padding-left: 2; }
    Report .keys { padding-left: 2; }
    .dialog .keys { margin-top: 1; }
    .buttons { height: 1; }
    .gap { margin-top: 1; }
    .tall { height: 85%; }
    MediaTree, MediaTree:focus { height: 1fr; background: $canvas; background-tint: $canvas 0%; margin-top: 1; }
    MediaTree > .tree--cursor, MediaTree:focus > .tree--cursor { color: $orchid; background: $sel; text-style: none; }
    MediaTree > .tree--guides, MediaTree > .directory-tree--extension { color: $muted; }
    MediaTree > .directory-tree--folder { color: $lavender; }
    """

    def __init__(self):
        super().__init__()
        for theme in THEMES:
            self.register_theme(theme)
        self.theme = "dark"
        self.project = Project(None, [], [], [])
        self.ready = False  # 全部文件已定位且测量完，后三页可用
        self.problem = ""  # 没有 ready 的原因
        self.page = FILES
        self.places = {}  # 用键盘离开每一页时焦点在哪里
        self.clip = None  # 文件页选中的文件
        self.track = "mic1"  # 电平页选中的音轨
        self.view = (0.0, 1.0)
        self.cursor_time = 0.0
        self.preferred = "picks"  # 选段、段落都有时，列表显示哪一种
        self.hinted = None  # 底部的按键是按什么情况写的
        self.tuned = None  # 刚切换或微调过的边界 (种类, 编号)；播放时光标可能还没到或已经过了它，接着微调的仍是它
        self.output = None  # 用户自己填的导出路径
        self.compression = {}  # 各编码上一次的参数
        self.container = ""  # 只输出音频前的容器
        self.editing = None  # 正在编辑的 (列表, 原来的文字, 生效时调用的函数)
        self.messages = []
        self.history = []  # 每次保存的工程内容，最后一个是现在的
        self.stepping = self.stepped = None  # 正在、上次用 ←→ 调整的是哪一行；连续调整合成一步撤销
        self.cancel = threading.Event()
        self.busy = self.quitting = self.reporting = False
        self.player = self.preview_folder = None
        self.live = None  # 常驻的播放窗口
        self.heard = None  # 在播放窗口里按 a 选的 (当时要导出的声音, 改听的)
        self.stale = self.updating = False  # 工程改过，播放窗口还没有跟上；正在更新
        self.outputs = []

    def compose(self):
        with Horizontal(id="top"):
            yield Static("handy_bootleg", id="title")
            for i, name in enumerate(PAGES):
                yield Bar(T(name), id=f"tab{i}")
            yield Static(id="where")
        yield Underline()
        with ContentSwitcher(id="pages", initial="page0"):
            with Page(id="page0"):
                with VerticalScroll(can_focus=False):
                    yield Listing(id="files")
                with Horizontal(classes="foot", id="alignrow"):
                    yield Button(T(BUTTONS["align"]), id="align")
                    yield Static(id="problem")
            with Page(id="page1"):
                yield Segment(id="track")
                yield Waves(id="waves")
                yield Rows(id="level")
            with Page(id="page2"):
                yield Timeline(id="timeline")
                yield Parts(id="parts")
                yield Static(id="edge")
            with Page(id="page3"):
                with VerticalScroll(can_focus=False):
                    yield Rows(id="options")
                with Horizontal(classes="foot"):
                    yield Button(T(BUTTONS["export"]), id="export")
                    yield Button(T(BUTTONS["reveal"]), id="reveal")
                    compress.warm_up(lambda: self.call_later(lambda: self.show_export() if self.page == EXPORT else None))
                    yield Static(id="estimate")
        yield Status(id="status")
        yield Static(id="keys")
        yield Field(id="edit")

    def on_mount(self):
        self.show_appearance()
        self.query_one("#reveal").display = False
        self.refresh_all()
        rows = self.query_one("#files")
        rows.at = next((i for i, row in enumerate(rows.items) if row.id.endswith(".toml")), rows.at)
        self.home()
        self.watch(self.screen, "focused", lambda: self.show_keys())
        self.ticker = self.set_interval(0.1, self.follow, pause=True)

    def on_unmount(self):
        self.stop_player()
        if self.live:
            self.live.close()
        if self.preview_folder:
            self.preview_folder.cleanup()

    # ---- 换页与焦点 ----

    def go(self, page):
        self.end_edit()
        self.stepped = None
        if page != FILES and not self.ready:
            self.write(T("正在处理") if self.busy else T("未对齐") if self.project.files else T("未添加素材"))
            return
        self.page = page
        self.query_one("#pages").current = f"page{page}"
        self.refresh_all()
        self.home()
        if page == EXPORT:
            self.query_one("#options").action_edge(0)

    def home(self):
        """焦点回到这一页的主要部分。"""
        todo = self.project.files and not self.ready and not self.problem
        self.query_one(("#align" if todo else "#files", "#level", "#timeline", "#options")[self.page]).focus()

    def action_tab(self, step):
        if len(self.screen_stack) > 1:
            self.screen.focus_next() if step > 0 else self.screen.focus_previous()
        else:
            self.action_step(step)

    def action_step(self, step):
        """下一页或上一页，首尾相接；焦点回到上次离开时的地方。"""
        if len(self.screen_stack) > 1:
            return
        if self.page != EXPORT:
            self.places[self.page] = self.editing[0] if self.editing else self.focused
        self.query_one(Status).say("")
        self.go((self.page + step) % len(PAGES))
        if (place := self.places.get(self.page)) in self.screen.focus_chain:
            place.focus()

    def action_row(self, step):
        """列表到头后，焦点移到上面或下面的控件，首尾相接；正在编辑时先生效。"""
        if self.editing:
            rows = self.editing[0]
            if self.commit():
                rows.action_step(step)
            return
        chain = self.screen.focus_chain
        if self.focused in chain:
            to = chain[(chain.index(self.focused) + step) % len(chain)]
            to.focus()
            if isinstance(to, Rows):
                to.action_edge(0 if step > 0 else -1)

    # ---- 编辑 ----

    def attempt(self, action, *args):
        try:
            action(*args)
        except BootlegError as e:
            self.write(str(e), "coral")

    def choice(self, id, label, options, now, apply, note="", check=None, note_tone="muted"):
        """从几项里选一项的参数行；options 为 [(值, 名称)]。"""
        values, names = zip(*options)
        at = values.index(now)

        def change(step):
            if 0 <= at + step < len(values):
                apply(values[at + step])

        def enter():
            if len(values) == 2 and self.page != EXPORT:
                apply(values[1 - at])
            else:
                self.choose(label.strip(), [(v, n, "") for v, n in options], [now], lambda chosen: apply(chosen[0]))

        usable = len(values) > 1
        return Row(id, label, names[at], note, note_tone=note_tone, check=check, change=change if usable else None, enter=enter if usable else None,
                   ends=(at > 0, at < len(values) - 1))

    def choose(self, title, options, chosen, apply, several=False):
        self.push_screen(Menu(title, options, chosen, several),
                         lambda result: None if result is None else self.attempt(apply, result))

    def edit(self, id, text, apply):
        """在列表 id 当前行的内容处放一个输入框；apply 收到改后的文字。"""
        rows = self.query_one(f"#{id}")
        rows.reveal()
        self.editing = (rows, text, apply)
        field = self.query_one("#edit")
        field.value, field.cursor_position = text, len(text)
        field.select_on_focus = True
        self.place_field()
        field.display = True
        self.screen.set_focus(field)
        self.call_after_refresh(self.place_field)  # 列表滚动以后位置可能变

    def type_over(self, row, character):
        """用键入的数字替换一行的数值；输入框出现之前可能已经键入了几个。"""
        field = self.query_one("#edit")
        if not self.editing:
            self.attempt(row.enter)
            field.value, field.select_on_focus = "", False
        field.insert_text_at_cursor(character)

    def place_field(self):
        if not self.editing:
            return
        rows, field = self.editing[0], self.query_one("#edit")
        line = max((y for y, (i, _) in enumerate(rows.lines()) if i == rows.at), default=0)
        x = rows.region.x + INDENT + label_width()
        base = self.screen.content_region.offset
        field.styles.offset = (x - base.x, rows.region.y + line - base.y)
        field.styles.width = rows.region.right - x

    def commit(self):
        """让输入框里的文字生效；内容无效时留在输入框里，返回 False。"""
        rows, before, apply = self.editing
        text = self.query_one("#edit").value.strip()
        self.editing = None
        try:
            if text != before:
                apply(text)
        except BootlegError as e:
            self.write(str(e), "coral")
            self.editing = (rows, before, apply)
            return False
        self.close_field(rows)
        return True

    def end_edit(self, discard=False):
        """离开输入框：有效的生效，无效的丢掉。"""
        if self.editing and (discard or not self.commit()):
            rows, self.editing = self.editing[0], None
            self.close_field(rows)

    def close_field(self, rows):
        field = self.query_one("#edit")
        if field.has_focus and len(self.screen_stack) == 1:
            rows.focus()
        field.display = False
        self.refresh_all()

    def on_input_submitted(self, event):
        if self.editing:
            self.commit()

    def on_input_blurred(self, event):
        if event.input.display:
            self.end_edit()

    # ---- 显示 ----

    def refresh_all(self):
        p = self.project
        for i in range(len(PAGES)):
            tab = self.query_one(f"#tab{i}")
            tab.set_class(i == self.page, "-on")
            tab.set_class(i != FILES and not self.ready, "-locked")
        self.call_after_refresh(self.underline)
        self.query_one("#where").update(Content(" · ".join(
            ([p.path.stem] if p.path else []) + ([brief(p.end)] if self.ready else []))))
        self.show_files()
        if self.ready:
            self.show_level()
            self.show_scene()
            self.show_export()
        self.show_keys()

    def underline(self):
        self.query_one(Underline).move(self.query_one(f"#tab{self.page}").content_region.shrink((0, 1, 0, 1)))

    def on_resize(self):
        self.call_after_refresh(self.underline)

    def show_keys(self):
        """底部一行：现在能用的几个键。"""
        focus, more = self.focused, ("?", T("按键"))
        row = focus.current if isinstance(focus, Rows) else None
        edit = ("0–9", T("输入")) if row and row.typed else (T("回车"), T("编辑"))
        if self.editing:
            pairs = [(T("回车"), T("确定")), ("esc", T("取消"))]
        elif self.page == FILES and not self.project.files:
            pairs = [("↑↓", T("选择")), (T("回车"), T("打开")), ("a", T("添加文件")), ("ctrl+q", T("退出")), more]
        elif self.page == FILES:
            pairs = [("↑↓", T("选择")), (T("回车"), T("对齐") if focus and focus.id == "align" else T("编辑")), ("a", T("添加")),
                     *[(T("空格"), T("试听")), ("tab", T("换页"))] * self.ready, more]
        elif self.page == TIMELINE:
            pairs = [("1–4", T("切换")) if len(self.project.lanes) > 1 else ("←→", T("移动")), ("↑↓", T("边界")), (",.", T("微调")),
                     ("io", T("标记") if self.project.picks else T("裁切")),
                     (T("回车"), T("名称")) if self.listed == "picks" else (T("回车"), T("编辑")) if self.gap else ("+-", T("缩放")),
                     (T("空格"), T("播放")), more]
        elif isinstance(focus, Waves):
            pairs = [("←→", T("移动")), ("+-", T("缩放")), ("n", T("下一处削波")), (T("空格"), T("试听")), ("tab", T("换页")), more]
        elif isinstance(focus, Button):
            pairs = [("↑↓", T("选择")), (T("回车"), str(focus.label)), (T("空格"), T("预览")), ("tab", T("换页")), more]
        elif self.page == LEVELS:
            pairs = [("↑↓", T("选择")), ("←→", T("调整")), *[edit] * bool(row and row.typed), ("a", T("自动")), (T("空格"), T("试听")), ("tab", T("换页")), more]
        else:
            pairs = [("↑↓", T("选择")), ("←→", T("更改")), edit, (T("空格"), T("预览")), ("tab", T("换页")), more]
        if self.busy:
            pairs = [("esc", T("取消任务")), more]
        self.query_one("#keys").update(keys(*pairs))

    def selected(self, rows):
        """列表里选中的行变了。"""
        self.stepped = None
        self.show_keys()
        if rows.id == "files" and rows.current:
            self.clip = next((c for c in self.project.files if str(c.file) == rows.current.id), None)

    def show_appearance(self):
        name = settings.appearance()
        self.theme = name if name != "auto" else "dark" if desktop.dark() else "light"

    def set_appearance(self, name):
        settings.set_appearance(name)
        self.show_appearance()
        self.show_files()

    def action_appearance(self, step):
        names = [*APPEARANCES]
        self.set_appearance(names[(names.index(settings.appearance()) + step) % len(names)])
        self.write(T("外观  {}", T(APPEARANCES[settings.appearance()])))

    def set_language(self, name):
        """换语言。只有还没有素材时能换，所以只需改一直显示着的文字；已经写出的消息不变。"""
        settings.set_language(name)
        lang.use(name)
        for i, page in enumerate(PAGES):
            self.query_one(f"#tab{i}").label = T(page)
        for id, label in BUTTONS.items():
            self.query_one(f"#{id}").label = T(label)
        self.refresh_all()
        self.show_keys()
        self.write(T("语言  {}", T(TONGUES[name])))

    # ---- 文件 ----

    def show_files(self):
        p, rows = self.project, self.query_one("#files")
        self.query_one("#alignrow").display = bool(p.files) and not self.ready
        self.query_one("#problem").update(Content.assemble(
            (self.problem, "$coral") if self.problem else T("{} 个文件未对齐", sum(c.position is None for c in p.files))))
        if not p.files:
            rows.show(self.start_rows())
            return
        if self.clip not in p.files:
            self.clip = None
        items = []
        order = lambda c: math.inf if c.position is None else c.position
        for i, name in enumerate((*VIDEOS, *MICS)):
            clips = sorted(getattr(p, name), key=order)
            if clips:
                lane, video = i % 4 + 1, name in VIDEOS
                items.append(Row(label=(T("视频") if video else T("录音")) if p.path is None else
                                 f"{T('视频') if video else T('机位')} {lane}", tone="lavender" if video else "glacier"))
            for clip in clips:
                lost = p.path and clip.position is None and not self.busy
                items.append(Row(str(clip.file), clip.file.name, T("未匹配") if lost else brief(clip.media.duration),
                                 self.clip_detail(clip), "coral" if lost else "", enter=partial(self.file_menu, clip),
                                 state="coral" if lost else "pending" if clip.position is None else
                                 "amber" if clip.match == project.NAMED else "mint"))
        rows.show(items)
        if self.clip:
            rows.at = next(i for i, row in enumerate(items) if row.id == str(self.clip.file))
        self.selected(rows)

    def start_rows(self):
        """还没有素材时：添加、最近的工程、几项设置。"""
        items = [Row("add", T("添加文件"), enter=self.action_add)]
        if recent := settings.recent():
            items.append(Row(label=T("最近工程")))
            items += [Row(str(path), path.stem, f"{datetime.fromtimestamp(path.stat().st_mtime):%m-%d %H:%M}",
                          short(path.parent), enter=partial(self.open_project, path)) for path in recent]
        items.append(Row(label=T("设置")))
        folder = settings.folder()
        items.append(Row("folder", T("工程目录"), T("未设定") if folder is None else short(folder) if folder else T("素材所在目录"),
                         enter=self.choose_place))
        items.append(self.choice("appearance", T("外观"), [(k, T(name)) for k, name in APPEARANCES.items()],
                                 settings.appearance(), self.set_appearance))
        items.append(self.choice("language", T("语言"), [(k, T(name)) for k, name in TONGUES.items()],
                                 settings.language(), self.set_language))
        if left := temp.leftovers():
            items.append(Row("leftovers", T("残留临时文件"), render.show_size(temp.size(left)), T("上次中断的任务，回车删除"), "amber",
                             enter=self.clean))
        return items

    def clean(self):
        temp.clean(temp.leftovers())
        self.show_files()
        self.write(T("残留临时文件已删除"), "mint")

    def clip_detail(self, clip):
        parts = [] if clip.position is None else [T("起始 {}", brief(clip.position, 3))]
        if clip.media.video:
            parts += video_format(clip)
        else:
            parts += sound_format(clip.media.audio[0])
        if clip.position is not None and clip.match:
            parts.append(T("匹配 {}", clip.match.split()[-1]) if "/" in clip.match else clip.matching)
        if clip.drift:
            parts.append(T("漂移 {:+.1f} ppm", clip.drift * 1e6))
        return " · ".join(parts + [T("反相")] * clip.inverted)

    def lane(self, clip):
        """文件在第几路视频或第几个机位，从 0 开始。"""
        names = VIDEOS if clip.media.video else MICS
        return next(i for i, name in enumerate(names) if any(c is clip for c in getattr(self.project, name)))

    def file_menu(self, clip):
        name = T("视频") if clip.media.video else T("机位")
        options = [(i, f"{name} {i + 1}", "") for i in range(4)] if not clip.media.video or len(self.project.videos) > 1 else []
        if self.project.path:
            options.append(("position", T("起始位置"), "" if clip.position is None else brief(clip.position, 3)))
        options.append(("remove", T("移出工程"), ""))

        def apply(chosen):
            if chosen[0] == "position":
                self.edit_position(clip)
            elif chosen[0] == "remove":
                self.action_remove()
            elif chosen[0] != self.lane(clip) and not self.refuse_while_busy():
                self.project.move(clip, chosen[0])
                self.settle()

        self.choose(clip.file.name, options, [self.lane(clip)], apply)

    def edit_position(self, clip):
        rows = self.query_one("#files")
        rows.current.note = T("起始位置")
        rows.refresh()
        self.edit("files", "" if clip.position is None else brief(clip.position, 3), partial(self.set_position, clip))

    def set_position(self, clip, text):
        if self.busy:
            raise BootlegError(T("正在处理"))
        seconds = parse_time(text.removeprefix("-"))
        self.project.place(clip, -seconds if text.startswith("-") else seconds)
        self.settle(T("{}  起始 {}", clip.file.name, brief(clip.position, 3)))

    def refuse_while_busy(self):
        if self.busy:
            self.write(T("正在处理"))
        return self.busy

    def on_paste(self, event):
        paths = parse_paths(event.text)
        if paths and len(self.screen_stack) == 1:
            self.add_files(paths)
        elif len(self.screen_stack) == 1 and self.page == TIMELINE and self.project.picks and event.text.strip():
            self.name_picks(event.text)

    def add_files(self, paths):
        if self.refuse_while_busy():
            return
        p, added = self.project, 0
        if sum(path.suffix.lower() in IMAGES for path in paths) > 1:
            self.write(T("一次只能放一张图片"), "coral")
            return
        for path in paths:
            suffix = path.suffix.lower()
            if suffix == ".toml":
                self.open_project(path)
                return
            if suffix in IMAGES:
                self.attempt(self.add_picture, path)
                continue
            try:
                self.clip = p.add(path)
                added += 1
            except BootlegError as e:
                self.write(str(e), "coral")
        if added:
            self.ready, self.problem = False, ""
            self.write(T("已添加 {} 个文件", added))
            self.go(FILES)

    def add_picture(self, path):
        p = self.project
        if self.ready and self.page == EXPORT and not p.videos and len(p.pictures) == 1:
            self.set_picture(path, 1)
        elif self.ready and self.page == TIMELINE and self.gap:
            self.set_picture(path)
        else:
            raise BootlegError(T("图片只能放在时间线的空档") if p.videos else T("图片只能放在时间线页"))

    def open_project(self, path):
        try:
            p = project.load(path)
            for clip in p.files:
                clip.media  # 现在就发现缺失的文件
        except BootlegError as e:
            self.write(str(e), "coral")
            return
        self.project, self.clip, self.history, self.output = p, None, [], None
        self.compression.clear()
        self.container = ""
        settings.remember(path)
        self.settle(T("已打开 {}", path.name))

    def action_remove(self):
        if self.clip is None or self.refuse_while_busy():
            return
        self.project.remove(self.clip)
        self.write(T("已移出 {}", self.clip.file.name))
        self.clip = None
        self.settle()
        self.home()

    # ---- 对齐 ----

    @work
    async def action_align(self):
        if self.busy or len(self.screen_stack) > 1:
            return
        self.end_edit()
        p = copy.deepcopy(self.project)
        if not p.files:
            self.write(T("未添加素材"))
            return
        if p.path is None:
            first = min(p.videos or p.mics, key=lambda c: c.file.name).file.resolve()
            if settings.folder() is None and not await self.ask_place(first):
                return
            p.path = self.new_path(first)
            if p.path is None:
                return
            if p.path.exists() and not await self.push_screen_wait(Confirm(
                    T("工程文件已存在，是否覆盖？\n{}", short(p.path)), T("覆盖"))):
                return

        def job(log, on_progress):
            project.realign(p, log, on_progress)
            return p

        if not self.busy:
            self.start_job(T("对齐"), job, self.aligned)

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
            self.show_files()

    def new_path(self, first):
        """新工程的路径；文件夹不能用时返回 None。"""
        folder = settings.folder()
        if not folder:
            return first.with_suffix(".toml")
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.write(T("工程目录不可用：{}（{}）", folder, e.strerror), "coral")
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
        self.reporting = len(p.files) > 1
        self.settle(T("对齐完成"), "mint")
        if self.project.cut_only:
            self.landing = EXPORT

    landing = None  # 测量完成后自动前往的页

    def report(self):
        """对齐结果只在对齐之后显示一次。"""
        if self.reporting:
            self.reporting = False
            self.push_screen(Report([(re.sub(r" ?(\d)", r" \1", name), text, tone)
                                     for name, text, tone in findings.report(self.project)]))

    def settle(self, message=None, tone="secondary"):
        """素材或位置变了：保存，检查，补上缺的测量，然后开放后三页。"""
        p = self.project
        self.ready, self.landing, self.problem = False, None, ""
        if p.path is None or not p.files:
            self.page = FILES
            self.query_one("#pages").current = "page0"
            self.refresh_all()
            return
        missing = [c for c in p.files if c.position is None]
        try:
            if missing:
                self.clip = missing[0]
                raise BootlegError(T("{} 个文件未匹配，需指定起始位置或移出工程", len(missing)))
            p.check()
        except BootlegError as e:
            self.save()
            self.problem = str(e)
            self.messages.append(self.problem)
            self.query_one(Status).say("")
            self.go(FILES)
            if missing:
                self.report()
            return
        self.refresh_all()

        def job(log, on_progress):
            levels.measure_all(p, log, on_progress)
            p.scenes()  # 顺便在后台查好关键帧，免得界面停顿

        self.start_job(T("测量电平"), job, lambda _: self.settled(message, tone))

    def settled(self, message, tone):
        p = self.project
        if p.sound_only and not p.tracks:  # 最后一条录音已移出，只剩无声视频
            p.export.format = self.container
            self.rename_output()
        for track in p.tracks:
            if p.levels[track].auto:
                levels.adjust(p, track)
        self.save()
        self.view = (0.0, p.end)
        self.cursor_time = min(self.cursor_time, p.end)
        self.ready = True
        if message:
            self.write(message, tone)
        self.refresh_all()
        if self.landing is not None:
            self.go(self.landing)
        elif self.focused is None or self.focused.id == "align":
            self.home()
        self.report()

    def save(self):
        text = self.project.text()
        merge = self.stepping and self.stepping == self.stepped and len(self.history) > 1
        self.stepped = self.stepping
        if text != next(reversed(self.history), None):
            if merge and self.history[-2] == text:  # 连续调整又回到了原值
                self.history.pop()
                self.stepped = None
            else:
                self.history = [*(self.history[:-1] if merge else self.history[-99:]), text]
        try:
            self.project.save()
        except OSError as e:
            self.write(T("工程保存失败：{}", e), "coral")
        self.stale = True

    def action_undo(self):
        """回到上一次保存的样子；正在编辑时只取消编辑。"""
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        if self.editing:
            self.end_edit(discard=True)
            return
        before, past = self.project, list(self.history)
        if past and before.text() == past[-1]:
            past.pop()
        if not past:
            self.write(T("没有可撤销的操作"))
            return
        try:
            p = project.load(before.path, past.pop())
            known = {c.file.resolve(): c for c in before.files}
            for clip in p.files:
                if same := known.get(clip.file.resolve()):  # 文件没变，读过的信息接着用
                    vars(clip).update({k: v for k, v in vars(same).items() if k not in vars(Clip(clip.file))})
                clip.media
        except BootlegError as e:
            self.write(T("无法撤销：{}", e), "coral")
            return
        self.project, self.clip, self.history, self.stepped = p, None, past, None
        self.rename_output()
        self.write(T("已撤销，还可撤销 {} 步", len(past)))
        self.settle()

    # ---- 光标与缩放 ----

    def stamp(self, time):
        """光标处的时间；放大后多显示一位小数。"""
        a, b = self.view
        return brief(time, int(b - a < 100))

    def move_cursor(self, time, reach=0.0):
        """移动光标；reach 秒以内有空档、又没有正好落在空档里时，落到那个空档的开头。"""
        end = self.project.end
        self.tuned = self.stepped = None
        self.cursor_time = min(max(0.0, time), end)
        if reach and not self.gap:
            near = [a for a, b, _ in self.project.visuals()
                    if a < self.cursor_time + reach and b > self.cursor_time - reach]
            if near:
                self.cursor_time = min(near, key=lambda a: abs(a - self.cursor_time))
        if self.live:
            self.live.seek(max(0.0, min(self.cursor_time, end - 0.1)))
        self.show_cursor()

    def show_cursor(self):
        end = self.project.end
        a, b = self.view
        if not a <= self.cursor_time <= b:
            a = min(max(0.0, self.cursor_time - (b - a) / 2), end - (b - a))
            self.view = (a, a + b - self.view[0])
        self.show_scene()

    def zoom(self, factor):
        end = self.project.end
        a, b = self.view
        width = min(end, max(min(MIN_VIEW, end), (b - a) * factor))
        # 光标在屏幕上的位置不变
        ratio = (self.cursor_time - a) / (b - a)
        start = min(max(0.0, self.cursor_time - ratio * width), end - width)
        self.view = (start, start + width)
        self.show_scene()

    # ---- 时间线 ----

    @property
    def gap(self):
        """光标所在的空档（没有视频时是第几张画面），从 1 开始；不在空档里为 0。"""
        time, end = self.cursor_time, self.project.end
        return next((i for i, (a, b, _) in enumerate(self.project.visuals(), 1)
                     if a <= time < b or time >= b >= end), 0)

    @property
    def both(self):
        """选段和段落都有，列表可以切换。"""
        return bool(self.project.picks) and len(self.project.parts()) > 1

    @property
    def listed(self):
        """列表里是 picks 还是 parts；一段视频、没有选段时没有列表。"""
        if self.both:
            return self.preferred
        return "picks" if self.project.picks else "parts" if len(self.project.parts()) > 1 else ""

    def swap_list(self):
        self.preferred = "parts" if self.preferred == "picks" else "picks"
        self.show_scene()

    @property
    def edge(self):
        """正在调的边界 (时间, 种类, 编号)：刚切换、标记或微调过的，否则是光标处或前面最近的一处。"""
        edges, time = self.project.edges(), self.cursor_time
        if tuned := next((e for e in edges if e[1:] == self.tuned), None):
            before = max((t for t, *_ in edges if t < tuned[0] - 0.002), default=0.0)
            after = min((t for t, *_ in edges if t > tuned[0] + 0.002), default=math.inf)
            if before <= time < after:
                return tuned
        last = max((t for t, *_ in edges if t <= time + 1e-6), default=edges[0][0])
        order = ("part", "in", "out") if self.listed == "parts" else ("in", "out", "part")
        return min((e for e in edges if last - 0.0005 <= e[0] <= last), key=lambda e: order.index(e[1]))

    @property
    def row_at(self):
        """列表里的第几行：光标所在的，或前面最近的。"""
        starts = [k.start for k in self.project.picks] if self.listed == "picks" else [a for a, *_ in self.project.parts()]
        _, kind, i = self.edge
        if self.tuned and (kind == "part") == (self.listed == "parts") and self.edge[1:] == self.tuned:
            return i
        return max(0, sum(t <= self.cursor_time + 1e-6 for t in starts) - 1)

    def edge_name(self, kind, i):
        """(名称, 说明)。"""
        p = self.project
        if kind != "part":
            place = T("开头") if kind == "in" else T("结尾")
            if p.picks:
                pick = p.picks[i]
                return f"{T('选段')} {i + 1:02} {place}", " · ".join(filter(None, (pick.name, brief(pick.end - pick.start))))
            start, end = p.range
            cut = start if kind == "in" else p.end - end
            return place, T("裁切 {}", brief(cut, 3)) if cut > 0.0005 else ""
        parts = p.parts()
        a, b, scene, picture = parts[i]
        if not scene:
            return T("空档") if p.videos else T("画面"), f"{picture.name if picture else T('黑场')} · {brief(b - a)}"
        if len(p.lanes) < 2:
            return T("素材"), scene.clip.file.name
        last, video = parts[i - 1][2], T("视频 {}", scene.video)
        if last:
            video = T("视频 {} → {}", last.video, scene.video)
        # 切换点挪到关键帧上时，与这一段的开头可能差几秒
        ours = any(c.video == scene.video and abs(c.start - scene.start) < EARLY and c.start < scene.end for c in p.cuts)
        return T("切换点") if ours else T("自动切换"), video + self.lost(scene)

    def lost(self, scene):
        """选的那一路在这里没有画面、自动换成了别的时，写明。"""
        cut = self.project.cut_at(scene.start)
        wanted = cut.video if cut else 1
        return T(" · 视频 {} 无画面", wanted) if scene.video != wanted else ""

    @property
    def place(self):
        """光标不在边界上时，它在哪个选段、哪路画面里。"""
        p, time = self.project, self.cursor_time
        pick = next((f"{T('选段')} {i:02} {k.name}".strip() for i, k in enumerate(p.picks, 1) if k.start <= time < k.end), "")
        scene = next((s for s in p.scenes() if s.start <= time < s.end), None)
        if scene:
            name = scene.clip.file.name if len(p.lanes) < 2 else T("视频 {}", scene.video) + self.lost(scene)
            return " · ".join(filter(None, (pick, name)))
        picture = p.visuals()[self.gap - 1][2] if self.gap else None
        return " · ".join(filter(None, (pick, T("空档") if p.videos else "", picture.name if picture else T("黑场"))))

    @property
    def playing(self):
        return bool(self.live and self.live.alive and not self.live.paused)

    def show_scene(self):
        hinted = bool(self.gap), self.listed
        if self.hinted != hinted:  # 进出空档、换了列表时，底部的按键不同
            self.hinted = hinted
            self.show_keys()
        self.query_one("#parts").display = bool(self.listed)
        time, kind, i = self.edge
        name, note = self.edge_name(kind, i) if self.on_edge else ("", self.place)
        self.query_one("#edge").update(Content.assemble(
            (brief(time if name else self.cursor_time, 3), "$text"), (f"  {name}" if name else "", "$secondary"), (f"  {note}", "$muted")))
        self.query_one("#timeline").refresh(layout=True)
        self.query_one("#parts").refresh()
        self.query_one("#waves").refresh()
        self.query_one("#track").note = self.stamp(self.cursor_time)
        self.query_one("#track").refresh()

    def tune(self, time, kind, message="", note=""):
        """kind 这种边界改到了 time：保存。停着时光标跟过去；播放中不打断，光标不动。"""
        stepped = self.stepped
        if not self.playing:
            self.move_cursor(time)
        self.stepped = stepped
        self.tuned = next((e[1:] for e in self.project.edges() if e[1] == kind and abs(e[0] - time) < 0.002), None)
        self.save()
        self.write((message or f"{self.edge_name(*self.tuned)[0]} {brief(time, 3)}") + note)
        self.show_scene()

    @property
    def on_edge(self):
        """光标停在边界上；播放中光标一直在走，算在刚过去的边界上。"""
        return self.page == TIMELINE and (self.playing or abs(self.edge[0] - self.cursor_time) < 0.002)

    @property
    def canvas(self):
        return self.query_one("#waves" if self.page == LEVELS else "#timeline")

    def nudge(self, seconds):
        """移动光标；在边界上时移动的是边界，连续按合成一步撤销。放大后每次移动得少，最少五分之一。"""
        seconds *= max(0.2, self.canvas.scale)
        if not self.on_edge:
            self.move_cursor(self.cursor_time + seconds)
            return
        _, kind, i = self.edge
        time = self.project.move_edge(kind, i, seconds)
        self.stepping = ("edge", kind, i)
        self.tune(time, kind)
        self.stepping = None

    def trim(self, side):
        """从光标处开始（side 为 0）或到光标处结束；在已有的一段之外再标就是新的选段。"""
        now = self.live.time if self.playing else self.cursor_time
        time = self.project.mark_out(now) if side else self.project.mark_in(now)
        self.tune(time, "out" if side else "in", note=self.moved(time - now))

    def delete_pick(self):
        i = self.row_at
        self.project.unmark(i)
        self.tuned = None
        self.save()
        self.write(T("已删除选段 {:02}", i + 1))
        self.show_scene()

    def name_pick(self, i, name):
        self.project.picks[i].name = " ".join(name.split())
        self.save()
        self.show_scene()

    def name_picks(self, text):
        """粘贴的名单：一行填当前选段，多行从第一段起依次填；去掉行首的编号。"""
        names = [re.sub(r"^\d+\s*[.、．)）]\s*", "", line.strip()) for line in text.splitlines() if line.strip()]
        picks = self.project.picks
        for pick, name in zip(picks[self.row_at:] if len(names) == 1 else picks, names):
            pick.name = " ".join(name.split())
        self.save()
        self.write(T("已填写 {} 个名称", min(len(names), len(picks)))
                   + (T("，多出 {} 行", len(names) - len(picks)) if len(names) > len(picks) else ""))
        self.show_scene()

    def moved(self, seconds):
        return T("  对齐到关键帧，偏移 {:+.2f} 秒", seconds) if abs(seconds) >= 0.02 else ""

    def action_scene(self):
        """回车：列着选段时填名称，否则编辑光标处的空档、画面或视频源。"""
        p, gap = self.project, self.gap
        if self.listed == "picks":
            i = self.row_at
            self.push_screen(Ask(f"{T('选段')} {i + 1:02}", T("名称，用作文件名"), partial(self.name_pick, i), p.picks[i].name))
        elif gap:
            picture = p.visuals()[gap - 1][2]
            options = [("black", T("黑场"), ""), ("image", T("图片…"), picture.name if picture else "")]
            if not p.videos:
                options += [("split", T("在光标处分段"), "")] + [("merge", T("并入上一段"), "")] * (gap > 1)

            def apply(chosen):
                if chosen[0] == "black":
                    self.set_picture(None)
                elif chosen[0] == "image":
                    self.browse(IMAGES)
                else:
                    getattr(self, chosen[0])()

            self.choose(f"{T('空档') if p.videos else T('画面')} {gap}", options, ["image" if picture else "black"], apply)
        elif len(p.lanes) > 1:
            now = next((s.video for s in p.scenes() if s.start <= self.cursor_time < s.end), None)
            options = [(n, T("视频 {}", n), "" if any(c.position <= self.cursor_time < c.end for c in clips) else T("无画面"))
                       for n, clips in p.lanes.items()]
            options += [("unswitch", T("删除切换点"), "")] * bool(p.cut_at(self.cursor_time))
            self.choose(T("视频源 · 从 {} 起", self.stamp(self.cursor_time)), options, [now],
                        lambda chosen: self.action_unswitch() if chosen[0] == "unswitch" else
                        self.switch(chosen[0]) if chosen[0] != now else None)
        else:
            self.write(T("光标处没有可编辑的内容"))

    def switch(self, video):
        """从光标处改用第 video 路视频。"""
        p = self.project
        if video not in p.lanes:
            raise BootlegError(T("没有视频 {}", video))
        now = self.live.time if self.playing else self.cursor_time
        time = p.switch(now, video)
        self.tune(time, "part", T("切换点 {}  视频 {}", brief(time, 3), video) + self.moved(time - now))

    def action_unswitch(self):
        p, time = self.project, self.cursor_time
        if self.tuned and self.tuned == self.edge[1:]:  # 刚切换过，光标可能还没到
            time = max(time, self.edge[0])
        cut = p.cut_at(time) if len(p.lanes) > 1 else None
        if cut is None:
            self.write(T("光标处没有切换点"))
            return
        p.unswitch(time)
        self.save()
        self.write(T("已删除切换点 {}", brief(cut.start, 3)))
        self.show_scene()

    def set_picture(self, path, gap=None):
        p, gap = self.project, gap or self.gap
        if p.videos:
            p.set_gap(path, gap)
        else:
            p.change_picture(p.pictures[gap - 1].start, path)
        self.write(f"{T('空档') if p.videos else T('画面')} {gap}  {path.name if path else T('黑场')}")
        self.save()
        self.refresh_all()

    def split(self):
        """没有视频时，从光标处开始换一张画面，先放黑场。"""
        p = self.project
        if any(abs(x.start - self.cursor_time) < 0.05 for x in p.pictures) or self.cursor_time > p.end - 0.05:
            raise BootlegError(T("光标处已经是分段的边界"))
        p.change_picture(self.cursor_time, None)
        self.save()
        self.show_scene()

    def merge(self):
        del self.project.pictures[self.gap - 1]
        self.save()
        self.show_scene()

    # ---- 电平 ----

    def show_level(self):
        p = self.project
        if self.track not in p.tracks:
            self.track = next((t for t in (*MICS, *ORIGINALS) if t in p.tracks), "original")
        self.query_one("#track").show([(t, track_name(t)) for t in p.tracks], self.track, self.stamp(self.cursor_time))
        self.query_one("#waves").refresh()
        if not p.tracks:
            self.query_one("#level").show([Row("none", T("音频"), T("无"))])
            return
        level = p.levels[self.track]
        source, _, times = levels.summary(p, self.track)
        spots, peak = clip_spots(times), levels.peak_after(p, self.track)
        auto = lambda key: T("自动") if key in level.auto else ""
        self.query_one("#level").show([
            Row("gain", T("增益"), decibels(level.gain), auto("gain"),
                change=lambda step: self.adjust(gain=round(level.gain + step * STEP, 1)),
                enter=lambda: self.edit("level", f"{level.gain + 0.0:.1f}", lambda text: self.adjust(gain=number(text))), typed=True),
            Row("balance", T("声道平衡"), f"L {decibels(level.left)} / R {decibels(level.right)}", auto("balance"),
                change=self.lean, enter=lambda: self.edit(
                    "level", f"{level.left + 0.0:.1f} / {level.right + 0.0:.1f}", self.set_balance), typed=True),
            self.choice("declip", T("削波修复"), [(False, T("关")), (True, T("开"))], level.declip, self.set_declip,
                        T("{} 处削波", len(spots)) if spots else T("无削波"), level.declip, "coral" if spots else "muted"),
            Row("peak", T("输出峰值"), full_scale(peak),
                T("源 {}", full_scale(levels.db(float(source.max())))), "amber" if peak > 0.05 else "mint"),
        ])

    def switched(self, value):
        """电平页切换音轨。"""
        self.stepped = None
        self.track = value
        self.show_level()

    def adjust(self, **changes):
        levels.adjust(self.project, self.track, **changes)
        self.save()
        self.show_level()

    def lean(self, step):
        """←→ 调平衡：往一侧偏，就降低另一侧。"""
        level = self.project.levels[self.track]
        top, difference = max(level.left, level.right), round(level.right - level.left + step * STEP, 1)
        self.adjust(left=top + min(0.0, -difference), right=top + min(0.0, difference))

    def set_balance(self, text):
        values = [number(x) for x in re.split(r"[/\s,，]+", text) if x]
        if len(values) != 2:
            raise BootlegError(T("无效数值 {!r}，格式为 L / R，如 0 / -1.5", text))
        self.adjust(left=values[0], right=values[1])

    def action_auto(self):
        """a：文件页添加文件，电平页把当前项设为自动。"""
        if self.page == FILES:
            self.action_add()
        elif self.page == LEVELS and self.project.tracks:
            row = self.query_one("#level").current
            if row and row.id in ("gain", "balance"):
                self.adjust(**{row.id: "auto"})

    def set_declip(self, on):
        if not on:
            self.adjust(declip=False)
        elif not self.refuse_while_busy():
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
            self.write(T("{}  削波修复完成", track_name(track)), "mint")

        self.start_job(T("削波修复"), job, done)

    # ---- 导出 ----

    def show_export(self):
        p, e = self.project, self.project.export
        if not p.sound_only:
            self.container = e.format
        if e.video:
            self.compression[Video(**e.video).codec] = e.video
        if e.sound:
            self.compression[Sound(**e.sound).codec] = e.sound
        self.query_one("#options").show([
            *self.video_rows(), *(self.sound_rows() if p.tracks else ()),
            Row(label=T("容器")),
            Row("format", T("格式"), p.extension.upper()) if p.sound_only else
            self.choice("format", T("格式"), [(f, f.upper()) for f in FORMATS], p.format, partial(self.set_export, "format")),
            self.choice("merge", T("输出"), [(False, T("逐段")), (True, T("合并范围"))], e.merge, partial(self.set_export, "merge"),
                        T("{} 个文件 · 共 {}", len(p.picks), brief(sum(k.end - k.start for k in p.picks))) if p.split else
                        f"{brief(p.range[0])}–{brief(p.range[1])}") if p.picks else
            Row("range", T("范围"), f"{brief(parse_time(e.start or '0'))}–{brief(parse_time(e.end) if e.end else p.end)}",
                enter=lambda: self.edit("options", f"{e.start or '0:00'} - {e.end or brief(p.end)}", self.set_range), typed=True),
            Row("output", T("路径"), short(self.target.with_suffix("")) + os.sep if p.split else short(self.target), enter=lambda: self.edit(
                "options", str(self.target.with_suffix("") if p.split else self.target), self.set_output)),
        ])
        self.show_estimate()

    def video_rows(self):
        p, e = self.project, self.project.export
        yield Row(label=T("视频"))
        codecs = [("", T("无重编码")), ("h265", "H.265")] if p.videos else []
        codecs.append(("h264", "H.264"))
        if p.tracks:
            codecs.append(("off", T("不输出")))
        video = Video(**e.video) if e.video else None
        codec = "off" if p.sound_only else "h264" if not p.videos else video.codec if video else ""
        note = ""
        if p.videos:
            name, size, fps, rate = video_format(p.reference)
            note = "" if p.sound_only else source_note(dict(codecs)[codec], name)
        yield self.choice("vcodec", T("编码"), codecs, codec, self.set_video, note)
        if p.sound_only:
            return
        if not p.videos:
            pictures = [picture for *_, picture in p.visuals()]
            names = {picture.name for picture in pictures if picture}
            yield Row("pictures", T("画面"), T("黑场") if not names else names.pop() if len(pictures) == 1
                      else T("{} 段，图片 {} 张", len(pictures), len(names)), enter=partial(self.go, TIMELINE))
            sizes = [(s, T("照片原尺寸") if s == "photo" else s.replace("x", "×")) for s in p.sizes if s != "photo" or names or any(pictures)]
            size = p.chosen_size if p.chosen_size in dict(sizes) else sizes[0][0]
            yield self.choice("size", T("分辨率"), sizes, size, self.set_size)
            yield Row("vfps", T("帧率"), "25p")
            return
        media = render._source(p)
        stream = media.video
        depth = video_depth(stream.get("pix_fmt", ""))
        if video:
            encoders = [(True, T("软件编码"))]
            family = compress.hardware(codec)
            if family:
                label = T("硬件编码") if family == "videotoolbox" else T("硬件编码（{}）", compress.FAMILIES[family])
                encoders.insert(0, (False, label))
            encoder = ("x265" if codec == "h265" else "x264") if video.soft else (
                "VideoToolbox" if family == "videotoolbox" else family.upper())
            speed = render.realtime(p, video, e.fast)
            yield self.choice("encoder", T("编码器"), encoders, video.soft,
                              lambda soft: self.compress("video", software=soft),
                              T("{} · 约 {:g} 倍实时", encoder, round(speed, 2 if speed < 1 else 1)) if speed else encoder)
        if len(p.sizes) > 1:
            yield self.choice("size", T("规格"), [(s, readable(s)) for s in p.sizes], p.chosen_size, self.set_size)
        if not video:
            yield Row("vdepth", T("位深"), depth)
            yield Row("vheight", T("分辨率"), size)
            yield Row("vfps", T("帧率"), fps)
            yield Row("vrate", T("码率"), rate)
            used = {id(s.clip): 0.0 for s in p.scenes()}
            for s in p.scenes():
                used[id(s.clip)] += s.end - s.start
            converted = [c for c in p.converted if id(c) in used]
            for i, clip in enumerate(converted[:3]):
                yield Row(f"convert{i}", "" if i else T("转码"), clip.file.name,
                          f"{readable(render.difference(clip, p.reference))} · {brief(used[id(clip)])}", "amber")
            if len(converted) > 3:
                yield Row("convert3", "", T("另 {} 个文件", len(converted) - 3), "", "amber")
            return
        target = video.media(media).video
        depths = [(d, video_depth(compress.PIXELS[d][1])) for d in video.depths(stream)]
        yield self.choice("vdepth", T("位深"), depths, video.picked_depth(stream),
                          lambda d: self.compress("video", depth=d), source_note(video_depth(target["pix_fmt"]), depth))
        full = replace(video, height=0).media(media).video
        heights = [0, *(h for h in HEIGHTS if h < min(full["width"], full["height"]))]
        shape = lambda h: "{width}×{height}".format_map(replace(video, height=h).media(media).video)
        height = video.height if video.height in heights else 0
        yield self.choice("vheight", T("分辨率"), [(h, shape(h)) for h in heights], height,
                          lambda h: self.compress("video", height=h), source_note(shape(height), size))
        speeds = [(False, fps)]
        if ffmpeg.frame_rate(stream) >= 47:
            speeds.append((True, f"{round(ffmpeg.frame_rate(stream) / 2, 2):g}p"))
        half = video.half and len(speeds) > 1
        yield self.choice("vfps", T("帧率"), speeds, half, lambda value: self.compress("video", half=value),
                          source_note(dict(speeds)[half], fps))
        now = video.mbps(target)

        def change(step):
            rest = [m for m in MBPS if (m - now) * step > 0]
            if rest:
                self.compress("video", rate=min(rest, key=lambda m: abs(m - now)))

        yield Row("vrate", T("码率"), f"{now:g} Mbps", source_note(f"{now:g} Mbps", rate), change=change,
                  ends=(now > MBPS[0], now < MBPS[-1]),
                  enter=lambda: self.edit("options", f"{now:g}", lambda text: self.compress(
                      "video", rate=number(text, "Mbps"))), typed=True)

    def audio_settings(self, track):
        p, e = self.project, self.project.export
        main = next((t for t in p.tracks if t in e.mix), p.tracks[0]) if track == "mix" else track
        sound = Sound(**e.sound) if e.sound else None
        return p.clips(main)[0].media.audio[0], render._sound(p, track, self.target, sound, {main: 0}, e.fill)

    def sound_rows(self):
        p, e = self.project, self.project.export
        tracks, chosen = p.tracks, p.sound
        yield Row(label=T("音频"), tone="glacier")
        yield self.choice("audio", T("音轨"), [(t, track_name(t)) for t in (*tracks, *["mix"] * (len(tracks) > 1))], chosen,
                          partial(self.set_export, "audio"))
        for track in tracks if chosen == "mix" else ():
            gain = e.mix.get(track)
            yield Row(f"mix-{track}", f"  {track_name(track)}", T("不加入") if gain is None else decibels(gain), check=gain is not None,
                      change=lambda step, t=track, g=gain: self.set_mix(t, 0.0 if g is None else g + step * STEP),
                      enter=lambda t=track, g=gain: self.edit(
                          "options", "" if g is None else f"{g:.1f}",
                          lambda text: self.set_mix(t, number(text) if text else None)), typed=True)
        source, sound = self.audio_settings(chosen)
        rate = int(source["sample_rate"])
        lossless = ["flac", "alac"] if p.sound_only else ["flac" if p.format == "mkv" else "alac"]
        codecs = [(c, c.upper()) for c in ("pcm", *lossless, "aac")]
        can_copy = p.cut_only and not p.sound_only
        if can_copy:
            codecs.insert(0, ("", T("无重编码")))
        copy_audio = can_copy and not e.sound
        yield self.choice("acodec", T("编码"), codecs, "" if copy_audio else sound.codec,
                          lambda codec: self.compress("sound", codec=codec),
                          " · ".join(sound_format(source)) if copy_audio else "")
        if not copy_audio:
            if sound.codec == "aac":
                yield self.choice("akbps", T("码率"), [(k, f"{k} kbps") for k in KBPS[::-1]], sound.kbps,
                                  lambda kbps: self.compress("sound", kbps=kbps))
            else:
                depths = [(d, f"{d}-bit{' float' if d == 32 else ''}") for d in reversed(DEPTHS)
                          if d != 32 or sound.codec == "pcm"]
                original = sound_format(source)[-2]
                yield self.choice("adepth", T("位深"), depths, sound.depth,
                                  lambda depth: self.compress("sound", depth=depth),
                                  source_note(dict(depths)[sound.depth], original))
            top = Sound(sound.codec).sample_rate(rate)
            rates = sorted({top, sound.rate, *(r for r in SAMPLE_RATES if r < top)}, reverse=True)
            yield self.choice("arate", T("采样率"), [(r, kilohertz(r)) for r in rates], sound.rate,
                              lambda r: self.compress("sound", rate=0 if r == top else r),
                              source_note(kilohertz(sound.rate), kilohertz(rate)))
        others = [t for t in tracks if t != chosen]
        if not p.sound_only and others:
            attach = [t for t in others if t in e.attach]
            cycle = [[], *([t] for t in others), *[others] * (len(others) > 1)]

            def change(step):
                at = cycle.index(attach) + step if attach in cycle else 0
                if 0 <= at < len(cycle):
                    self.set_export("attach", cycle[at])

            at = cycle.index(attach) if attach in cycle else 1
            yield Row("attach", T("附带音轨"), T("、").join(track_name(t) for t in attach) or T("无"), check=bool(attach),
                      ends=(at > 0, at < len(cycle) - 1),
                      change=change, enter=lambda: self.choose(
                          T("附带音轨"), [(t, track_name(t), "") for t in others], attach, partial(self.set_export, "attach"), True))
        mix = [t for t in tracks if t in e.mix] if chosen == "mix" else [chosen]
        silent = sum(b - a for t in mix if t in MICS for a, b, _, clip in render._pieces(p, t, 0.0, p.end, False) if clip is None)
        if silent >= 0.5 and any(t in ORIGINALS for t in tracks):
            yield self.choice("fill", T("无录音段"), [(False, T("静音")), (True, T("原声"))], e.fill, partial(self.set_export, "fill"),
                              T("共 {}", brief(silent)))

    def clipping(self):
        p = self.project
        if not p.tracks or p.sound == "mix" or (p.cut_only and not p.sound_only and not p.export.sound):
            return ""
        if self.audio_settings(p.sound)[1].float:
            return ""
        peak = levels.peak_after(p, p.sound)
        return T("音频将削波 {:+.1f} dBFS", peak) if peak > 0.05 else ""

    def show_estimate(self):
        p = self.project
        try:
            options = self.export_options()
            check, needs = (pipeline.picks_summary, pipeline.picks_needs) if p.split else (pipeline.summary, pipeline.needs)
            check(p, **options)  # 检查设置
            size, extra = needs(p, **options)
        except BootlegError as e:
            self.query_one("#estimate").update(Content.assemble((str(e), "$coral")))
            return
        parts = [T("约 {}", render.show_size(size))]
        if options.get("video") and p.videos and compress.hardware(Video(**options["video"]).codec) == "videotoolbox":
            ranges = [(k.start, k.end) for k in p.picks] if p.split else [(options["start"] or 0.0, min(options["end"] or p.end, p.end))]
            seconds = sum(render.encode_time(p, *span, Video(**options["video"]), options["fast"]) for span in ranges)
            parts.append(T("约 {:.1f} 小时", seconds / 3600) if seconds >= 7200 else
                         T("约 {} 分钟", round(seconds / 60)) if seconds >= 90 else T("约 {} 秒", max(1, round(seconds))))
        if extra >= 1e8:
            parts.append(T("临时文件 {}", render.show_size(extra)))
        text, tone = " · ".join(parts), "secondary"
        if options["output"].parent.is_dir():
            free = render.free_space(options["output"])
            text += T(" · 可用 {}", render.show_size(free))
            tone = "amber" if free < size + extra else tone
        warning = self.clipping()
        self.query_one("#estimate").update(Content.assemble(
            (warning + " · " if warning else "", "$amber"), (text, f"${tone}")))

    @property
    def target(self):
        return self.output or self.project.default_output

    def export_options(self):
        return dict(output=self.target, **self.project.export_options())

    def changed(self):
        """导出设置改完：保存，更新文件名和显示。"""
        self.save()
        self.rename_output()
        self.show_export()

    def rename_output(self):
        """用户自己起的名字只换扩展名；默认的名字随设置变。"""
        if self.output:
            self.output = self.output.with_suffix("." + self.project.extension)

    def set_export(self, name, value):
        setattr(self.project.export, name, value)
        self.changed()

    def set_video(self, codec):
        p, e = self.project, self.project.export
        if codec == "off":
            self.set_export("format", "wav")
            return
        if p.sound_only:
            e.format = self.container or ("" if p.videos else "mov")
        self.compress("video", codec=codec if p.videos else "")

    def compress(self, kind, **changes):
        """切换编码时恢复上次的设置；只改一项时保留其余参数的自动值。"""
        p = self.project
        saved = getattr(p.export, kind)
        codec = changes.get("codec")
        if codec == "":
            new = {}
        elif kind == "video":
            base = self.compression.get(codec, saved)
            new = vars(Video(**{**base, **changes}))
        else:
            current = self.audio_settings(p.sound)[1].codec
            base = self.compression.get(codec, saved)
            params = {"codec": current, **base, **changes}
            if params["codec"] in ("flac", "alac") and params.get("depth") == 32:
                params["depth"] = 0
            new = vars(Sound(**params))
        setattr(p.export, kind, new)
        self.changed()

    def set_size(self, size):
        self.project.size = "auto" if size == self.project.sizes[0] else size
        self.changed()

    def set_mix(self, track, gain):
        self.project.export.mix = {t: g for t in TRACKS if (
            g := gain if t == track else self.project.export.mix.get(t)) is not None}
        self.changed()

    def set_range(self, text):
        """开始和结束，中间用 - 或空格隔开；空着表示从头、到尾。"""
        p = self.project
        parts = re.split(r"\s*[-–—~]\s*|\s+", text) if text else ["", ""]
        if len(parts) != 2:
            raise BootlegError(T("无效范围 {!r}，格式如 3:10 - 1:45:00", text))
        start, end = (parse_time(x) if x else None for x in parts)
        if (start or 0) >= min(p.end if end is None else end, p.end):
            raise BootlegError(T("无效范围：开始须早于结束，且在总长 {} 以内", brief(p.end)))
        p.export.start = parts[0] if start else ""
        p.export.end = "" if end is None or end >= round(p.end) or parts[1] == brief(p.end) else parts[1]
        self.changed()

    def set_output(self, text):
        path = Path(text.strip(QUOTES) or self.project.default_output).expanduser()
        if not WINDOWS and "\\" in text and (folder := Path(text.replace("\\", ""))).is_dir():  # 从访达拖入的文件夹
            path = folder
        path = path.absolute()
        if self.project.split and path.suffix.lower()[1:] not in (*FORMATS, "wav", "flac", "m4a"):  # 填的是文件夹
            path = path.with_name(f"{path.name}.{self.project.extension}")
        if path.is_dir():
            path /= self.project.default_output.name
        suffix = path.suffix.lower()[1:]
        if suffix not in (*FORMATS, "wav", "flac", "m4a"):
            raise BootlegError(T("不支持的扩展名 {}，可用 mov、mkv、mp4、wav、flac、m4a", path.suffix or T("（空）")))
        if suffix not in FORMATS and not self.project.tracks:
            raise BootlegError(T("没有音轨"))
        self.project.follow_output(path, self.compression.get("aac"))
        self.output = None if path == self.project.default_output else path
        self.changed()

    @work
    async def action_export(self):
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        if self.page != EXPORT:  # 先看参数
            self.go(EXPORT)
            return
        self.end_edit()
        p = copy.deepcopy(self.project)
        try:
            options = self.export_options()
            output = options["output"]
            if (p.cut_only and not p.sound_only and not p.export.video and not p.export.sound
                    and options["start"] is None and options["end"] is None):
                raise BootlegError(T("未设定范围，输出与源文件相同"))
            (pipeline.picks_summary if p.split else pipeline.summary)(p, **options)  # 先发现设置错误，免得白问一次覆盖
        except BootlegError as e:
            self.write(str(e), "coral")
            return
        old = [path for _, path in p.pick_files(output) if path.exists()] if p.split else []
        if (old or not p.split and output.exists()) and not await self.push_screen_wait(Confirm(
                T("{} 个文件已存在，是否覆盖？\n{}", len(old), short(old[0].parent)) if old else
                T("文件已存在，是否覆盖？\n{}", short(output)), T("覆盖"))):
            return
        lack = pipeline.shortage(p, split=p.split, **options)
        if lack and not await self.push_screen_wait(Confirm(lack, T("仍然导出"))):
            return
        if not self.busy:
            self.start_job(T("导出"), lambda log, on_progress: (pipeline.export_picks if p.split else pipeline.export)(
                p, overwrite=True, log=log, run=self.runner(on_progress), force=True, **options), self.exported)

    def exported(self, output):
        self.outputs.append(output)
        self.write(T("导出完成  {}", output.name), "mint")
        desktop.notify(T("导出完成：{}", output.name))
        self.show_estimate()
        if desktop.MAC or WINDOWS:
            self.query_one("#reveal").display = True
            if self.page == EXPORT and len(self.screen_stack) == 1 and not self.editing:
                self.call_after_refresh(self.query_one("#reveal").focus)

    def action_reveal(self):
        desktop.reveal(self.outputs[-1])

    # ---- 预览 ----

    def action_listen(self):
        """空格：文件页试听选中录音的对齐，其他情况从光标处预览。"""
        if self.page == FILES and not self.project.files:
            return
        p = self.project
        if self.page == FILES and self.ready and self.clip and not self.clip.media.video and any(
                t in ORIGINALS for t in p.tracks):
            self.action_check()
        else:
            self.action_preview()

    def action_preview(self):
        """播放、暂停。"""
        if len(self.screen_stack) > 1:
            return
        if self.live and self.live.alive and not self.live.paused:
            self.live.play(False)
            return
        if self.refuse_while_busy():
            return
        self.end_edit()
        if not self.ready:
            self.write(T("未对齐"))
            return
        p = copy.deepcopy(self.project)
        try:
            options = self.listening()
        except BootlegError as e:
            self.write(str(e), "coral")
            return
        at, clip = self.cursor_time, self.clip if self.page == FILES else None
        if clip and not (clip.position <= at < clip.to_timeline(clip.media.duration)):
            at = clip.position
        at = max(0.0, min(at, p.end - 1))
        folder = self.player_folder()
        if at != self.cursor_time:
            self.move_cursor(at)
        if self.live and self.live.alive:
            self.live.play()
        else:
            self.start_job(T("预览"), lambda log, on_progress: self.open_window(
                p, folder, at, options, on_progress), self.watch_window)

    def listening(self):
        """现在要听的声音：与导出相同，在播放窗口里按过 a 就用选的那个。"""
        p = self.project
        options = {k: v for k, v in p.export_options().items() if k in ("audio", "mix", "fill")}
        options["mix"] = {t: g for t, g in p.export.mix.items() if t in p.tracks}
        if len(options["mix"]) < 2:
            options["mix"] = None
        if self.heard and self.heard[0] == p.sound and self.heard[1] in [*p.tracks, *["mix"] * bool(options["mix"])]:
            options["audio"] = self.heard[1]
        return options

    def open_window(self, p, folder, at, options, on_progress):
        live = player.Player()
        try:
            live.show(p, folder, at=at, **options)
            live.wait(lambda: on_progress(0.0))
        except BaseException:
            live.close()
            raise
        return live

    def watch_window(self, live):
        if self.live:  # 上一个窗口刚被关掉
            self.live.close()
        self.live, self.presses, self.stale = live, 0, True
        live.forward("1", "2", "3", "4", "i", "o", *MOVES)
        live.play()
        self.ticker.resume()
        self.write(T("预览    空格暂停，a 切换音轨，左右方向键快进快退，q 关闭"))

    def follow(self):
        """播放窗口开着时，每 0.1 秒让光标跟上画面、让播放窗口跟上改动。"""
        live = self.live
        if not live.alive:
            live.close()
            self.live = None
            self.ticker.pause()
            return
        if not self.ready:  # 加了文件还没对齐
            if not live.paused:
                live.play(False)
            return
        if (self.stale or live.pressed != self.presses) and not self.busy and not self.updating:
            self.stale = False
            try:
                options = self.listening()
                if live.pressed != self.presses:
                    self.presses = live.pressed
                    options["audio"] = player.following(self.project, options["audio"], options["mix"])
                    self.heard = self.project.sound, options["audio"]
                    live.say(player.name(options["audio"]))
                self.updating = True
                self.update_window(live, copy.deepcopy(self.project), self.preview_folder.name, options)
            except BootlegError:  # 混音还没设置完，先不变
                pass
        while live.typed and len(self.screen_stack) == 1 and not self.editing:
            key = live.typed.pop(0)
            if key.isdigit():
                self.attempt(self.switch, int(key))
            else:
                move = self.canvas.action_move if "T" in key else self.nudge  # 方向键
                self.attempt(*{"i": (self.trim, 0), "o": (self.trim, 1)}.get(key) or (move, MOVES[key]))
        # 正在选择或输入时光标不动，切换点才会落在打开选单时的位置
        time = live.moved
        if time is not None and time != self.cursor_time and len(self.screen_stack) == 1 and not self.editing:
            self.cursor_time = min(time, self.project.end)
            self.show_cursor()

    @work(thread=True)
    def update_window(self, live, p, folder, options):
        try:
            live.show(p, folder, **options)
        except BootlegError as e:
            self.call_from_thread(self.write, str(e), "coral")
        finally:
            self.updating = False

    def action_check(self):
        """文件页听选中的文件，其他页听要导出的机位；电平页听选中的机位。"""
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        self.end_edit()
        if not self.ready:
            self.write(T("未对齐"))
            return
        if self.live:
            self.live.play(False)
        p, folder = self.project, self.player_folder()
        only, track = self.clip if self.page == FILES else None, self.track if self.page == LEVELS else None
        self.start_job(T("试听对齐"), lambda log, on_progress: render.render_check(p, folder, track, only, log=log), self.play)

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

    # ---- 后台任务 ----

    def start_job(self, label, job, done):
        self.cancel.clear()
        self.busy = True
        self.query_one(Status).progress(label, 0.0)
        self.show_keys()
        self.run_job(label, job, done)

    @work(thread=True)
    def run_job(self, label, job, done):
        def on_progress(fraction, step=""):
            if self.cancel.is_set():
                raise ffmpeg.Cancelled(T("已取消"))
            text = f"{label}  {step}" if step else label
            if fraction >= 0.9995:  # 画面和声音都写完了，ffmpeg 还在整理文件
                text += T("（收尾）")
            self.call_from_thread(self.query_one(Status).progress, text, fraction)

        result = error = None
        tone = "coral"
        try:
            result = job(log=lambda text: self.call_from_thread(self.write, text),
                         on_progress=on_progress)
        except ffmpeg.Cancelled as e:
            error, tone = str(e), "secondary"
        except BootlegError as e:
            error = str(e)
        except Exception as e:  # 界面不能因为后台异常而崩溃
            error = T("意外错误：{}: {}", type(e).__name__, e)
        self.call_from_thread(self.finish_job, done, result, error, tone)

    def finish_job(self, done, result, error, tone):
        self.busy = False
        self.query_one(Status).clear()
        if self.quitting:
            if isinstance(result, player.Player):  # 刚打开、还没接手的窗口
                result.close()
            self.exit()
        elif error:
            self.write(error, tone)
            if done == self.exported and not self.cancel.is_set():
                desktop.notify(T("导出没有完成"))
            self.refresh_all()  # 没做成的设置要恢复原样
        else:
            done(result)
            self.show_keys()

    def action_cancel(self):
        if self.editing:
            self.end_edit(discard=True)
        elif self.busy:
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
        else:
            getattr(self, f"action_{id}")()

    def action_add(self):
        self.browse(MEDIA)

    @work
    async def browse(self, extensions):
        folder = self.clip.file.resolve().parent if self.clip else Path.cwd()
        paths = await self.push_screen_wait(Picker(folder, extensions))
        if paths:
            self.add_files(paths)

    def action_help(self):
        if len(self.screen_stack) == 1:
            self.push_screen(LogView([*map(key_line, T(KEYS).splitlines())], T("按键"), end=False))

    def action_log(self):
        if len(self.screen_stack) == 1:
            self.push_screen(LogView(self.messages))

    def write(self, text, tone="secondary"):
        self.messages.append(text)
        self.query_one(Status).say(text, tone)


def main():
    app = BootlegApp()
    app.run()
    for output in app.outputs:
        print(T("输出    {}", output))
    return app.return_code or 0
