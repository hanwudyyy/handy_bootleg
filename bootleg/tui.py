"""全屏终端界面：文件、电平、时间线、导出四页。只负责显示和输入，处理都在其他模块；控件在 widgets.py。"""

import copy
import itertools
import math
import re
import subprocess
import threading
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path

from rich.cells import cell_len
from textual import work
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.widgets import Button, ContentSwitcher, Static

from . import desktop, ffmpeg, findings, levels, pipeline, project, render, settings, temp
from .compress import DEPTHS, HEIGHTS, KBPS, SAMPLE_RATES, Sound, Video, hardware
from .ffmpeg import BootlegError
from .levels import clip_spots
from .project import (
    IMAGES, METHODS, MICS, ORIGINALS, TRACKS, VIDEOS, Clip, Project, parse_time,
)
from .widgets import (
    INDENT, LABEL, MEDIA, NAMES, PALETTES, THEMES, Bar, Canvas, Confirm, Field, Listing, LogView, Menu, Picker, Place,
    Report, Row, Rows, Segment, Status, Timeline, Underline, Waves, keys, parse_paths,
)

PAGES = ("文件", "电平", "时间线", "导出")
FILES, LEVELS, TIMELINE, EXPORT = range(4)
FORMATS = ("mkv", "mp4", "mov")
APPEARANCES = {"auto": "跟随系统", "dark": "深色", "light": "浅色"}
CODECS = {"h264": "H.264", "hevc": "H.265", "prores": "ProRes", "mjpeg": "MJPEG", "av1": "AV1", "vp9": "VP9",
          "aac": "AAC", "mp3": "MP3", "flac": "FLAC", "alac": "ALAC", "ac3": "AC-3", "eac3": "E-AC-3", "opus": "Opus"}
MBPS = (1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200)  # ←→ 调码率时的各档
STEP = 0.5  # dB；←→ 调增益时的一格
MIN_VIEW = 10.0  # 秒；放大到这么窄为止

KEYS = """\
通用
  tab  shift+tab    下一页、上一页
  ↑ ↓               选择
  ← →               更改当前项；时间线和波形上移动光标
  shift+← →         每次移动 10 格
  回车              编辑、确定
  esc               取消编辑；处理中则取消任务
  空格              文件页：试听对齐，L 原声，R 录音
                    其他页：从光标处预览 30 秒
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
  n                 下一空档
  1–4               从光标处切换到该路视频
  delete            删除光标处生效的切换点

电平、时间线
  + -               缩放
  home  end         开头、结尾

功能键
  F1 按键  F2 上一页  F3 下一页  F4 预览
  F5 对齐  F6 导出    F7 试听对齐"""


def brief(seconds, digits=0):
    """0:12.340、42:10、1:24:45。"""
    seconds, sign = round(abs(seconds), digits), "-" if round(seconds, digits) < 0 else ""
    hours, minutes, rest = int(seconds // 3600), int(seconds // 60 % 60), seconds % 60
    rest = f"{rest:0{digits + 3 if digits else 2}.{digits}f}"
    return f"{sign}{hours}:{minutes:02}:{rest}" if hours else f"{sign}{minutes}:{rest}"


def number(text, unit="dB"):
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise BootlegError(f"无效数值 {text!r}，单位为 {unit}")
    return value


def decibels(value):
    return f"{value + 0.0:.1f} dB" if abs(value) < 0.05 else f"{value:+.1f} dB"


def full_scale(value):
    return f"{'0.0' if abs(value) < 0.05 else levels.signed(value)} dBFS"


def short(path):
    path, home = Path(path), Path.home()
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def kilohertz(rate):
    return f"{rate / 1000:g} kHz"


def video_format(clip):
    """编码、尺寸、帧率、码率。"""
    s = clip.media.video
    turned = ffmpeg.rotation(s) in (90, 270)
    width, height = (s["height"], s["width"]) if turned else (s["width"], s["height"])
    fields = s.get("field_order", "progressive") not in ("progressive", "unknown")
    rate = f"{round(ffmpeg.frame_rate(s) * (2 if fields else 1), 2):g}{'i' if fields else 'p'}"
    return [CODECS.get(s["codec_name"], s["codec_name"]), f"{width}×{height}", rate, f"{bitrate(clip):.3g} Mbps"]


def readable(text):
    """“160x120 hevc yuv420p10le”一类的规格换成常用写法。"""
    def word(w):
        if m := re.fullmatch(r"yuvj?(\d)(\d)(\d)p(\d*).*", w):
            return f"{m[1]}:{m[2]}:{m[3]} {m[4] or 8}-bit"
        return CODECS.get(w) or re.sub(r"^(\d+)x(\d+)$", r"\1×\2", w)
    return " ".join(map(word, text.split()))


def bitrate(clip):
    return clip.file.stat().st_size * 8e-6 / clip.media.duration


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
        Binding("plus,equals_sign", "zoom(0.5)"), Binding("minus", "zoom(2.0)"), Binding("n", "next"),
        *(Binding(str(i), f"switch({i})") for i in range(1, len(VIDEOS) + 1)),
        Binding("delete,backspace", "delete"),
    ]

    def action_zoom(self, factor):
        if self.query(Canvas):
            self.app.zoom(factor)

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
            self.app.action_unswitch()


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
        Binding("question_mark", "help"),
        Binding("space", "listen"),
        Binding("l", "log"),
        Binding("a", "auto"),
        Binding("t", "appearance(1)"),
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
    #scene { height: 2; margin-top: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    .foot { height: 1; margin: 1 0; }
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
        self.clip = None  # 文件页选中的文件
        self.track = "mic1"  # 电平页选中的音轨
        self.view = (0.0, 1.0)
        self.cursor_time = 0.0
        self.output = None  # 用户自己填的导出路径
        self.compression = {"video": vars(Video("h264")), "sound": vars(Sound())}  # 重编码最近一次的参数
        self.containers = {"encode": "mp4"}  # 各导出方式最近用的容器
        self.editing = None  # 正在编辑的 (列表, 原来的文字, 生效时调用的函数)
        self.messages = []
        self.history = []  # 每次保存的工程内容，最后一个是现在的
        self.stepping = self.stepped = None  # 正在、上次用 ←→ 调整的是哪一行；连续调整合成一步撤销
        self.cancel = threading.Event()
        self.busy = self.quitting = self.reporting = False
        self.player = self.preview_folder = None
        self.outputs = []

    def compose(self):
        with Horizontal(id="top"):
            yield Static("handy_bootleg", id="title")
            for i, name in enumerate(PAGES):
                yield Bar(name, id=f"tab{i}")
            yield Static(id="where")
        yield Underline()
        with ContentSwitcher(id="pages", initial="page0"):
            with Page(id="page0"):
                with VerticalScroll(can_focus=False):
                    yield Listing(id="files")
                with Horizontal(classes="foot", id="alignrow"):
                    yield Button("对齐", id="align")
                    yield Static(id="problem")
            with Page(id="page1"):
                yield Segment(id="track")
                yield Waves(id="waves")
                yield Rows(id="level")
            with Page(id="page2"):
                yield Timeline(id="timeline")
                yield Static(id="scene")
            with Page(id="page3"):
                yield Segment(id="method")
                with VerticalScroll(can_focus=False):
                    yield Rows(id="options")
                with Horizontal(classes="foot"):
                    yield Button("导出", id="export")
                    yield Button("在访达中显示", id="reveal")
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

    def on_unmount(self):
        self.stop_player()
        if self.preview_folder:
            self.preview_folder.cleanup()

    # ---- 换页与焦点 ----

    def go(self, page):
        self.end_edit()
        self.stepped = None
        if page != FILES and not self.ready:
            self.write("正在处理" if self.busy else "未对齐" if self.project.files else "未添加素材")
            return
        self.page = page
        self.query_one("#pages").current = f"page{page}"
        self.refresh_all()
        self.home()

    def home(self):
        """焦点回到这一页的主要部分。"""
        todo = self.project.files and not self.ready and not self.problem
        self.query_one(("#align" if todo else "#files", "#level", "#timeline", "#method")[self.page]).focus()

    def action_tab(self, step):
        if len(self.screen_stack) > 1:
            self.screen.focus_next() if step > 0 else self.screen.focus_previous()
        else:
            self.action_step(step)

    def action_step(self, step):
        if len(self.screen_stack) == 1 and 0 <= self.page + step < len(PAGES):
            self.query_one(Status).say("")
            self.go(self.page + step)

    def action_row(self, step):
        """列表到头后，焦点移到上面或下面的控件；正在编辑时先生效。"""
        if self.editing:
            rows = self.editing[0]
            if self.commit():
                rows.action_step(step)
            return
        chain = self.screen.focus_chain
        if self.focused in chain and 0 <= (at := chain.index(self.focused) + step) < len(chain):
            chain[at].focus()
            if isinstance(chain[at], Rows):
                chain[at].action_edge(0 if step > 0 else -1)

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
            if len(values) == 2:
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
        self.call_after_refresh(self.place_field)

    def place_field(self):
        if not self.editing:
            return
        rows, field = self.editing[0], self.query_one("#edit")
        line = max((y for y, (i, _) in enumerate(rows.lines()) if i == rows.at), default=0)
        x = rows.region.x + INDENT + LABEL
        base = self.screen.content_region.offset
        field.styles.offset = (x - base.x, rows.region.y + line - base.y)
        field.styles.width = rows.region.right - x
        field.display = True
        field.focus()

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
        focus, more = self.focused, ("?", "按键")
        if self.editing:
            pairs = [("回车", "确定"), ("esc", "取消")]
        elif self.page == FILES and not self.project.files:
            pairs = [("↑↓", "选择"), ("回车", "打开"), ("a", "添加文件"), ("ctrl+q", "退出"), more]
        elif self.page == FILES:
            pairs = [("↑↓", "选择"), ("回车", "对齐" if focus and focus.id == "align" else "编辑"), ("a", "添加"),
                     *[("空格", "试听"), ("tab", "换页")] * self.ready, more]
        elif self.page == TIMELINE:
            pairs = [("←→", "移动"), ("+-", "缩放"), ("n", "下一空档" if self.project.videos else "下一画面"),
                     ("回车", "编辑"), ("空格", "预览"), ("tab", "换页"), more]
        elif isinstance(focus, Waves):
            pairs = [("←→", "移动"), ("+-", "缩放"), ("n", "下一处削波"), ("空格", "试听"), ("tab", "换页"), more]
        elif isinstance(focus, Button):
            pairs = [("↑", "选择"), ("回车", str(focus.label)), ("空格", "预览"), ("tab", "换页"), more]
        elif self.page == LEVELS:
            pairs = [("↑↓", "选择"), ("←→", "调整"), ("a", "自动"), ("空格", "试听"), ("tab", "换页"), more]
        else:
            pairs = [("↑↓", "选择"), ("←→", "更改"), ("回车", "编辑"), ("空格", "预览"), ("tab", "换页"), more]
        if self.busy:
            pairs = [("esc", "取消任务"), more]
        self.query_one("#keys").update(keys(*pairs))

    def selected(self, rows):
        """列表里选中的行变了。"""
        self.stepped = None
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
        self.write(f"外观  {APPEARANCES[settings.appearance()]}")

    # ---- 文件 ----

    def show_files(self):
        p, rows = self.project, self.query_one("#files")
        self.query_one("#alignrow").display = bool(p.files) and not self.ready
        self.query_one("#problem").update(Content.assemble(
            (self.problem, "$coral") if self.problem else f"{sum(c.position is None for c in p.files)} 个文件未对齐"))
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
                items.append(Row(label=("视频" if video else "录音") if p.path is None else
                                 f"{'视频' if video else '机位'} {lane}", tone="lavender" if video else "glacier"))
            for clip in clips:
                lost = p.path and clip.position is None and not self.busy
                items.append(Row(str(clip.file), clip.file.name, "未匹配" if lost else brief(clip.media.duration),
                                 self.clip_detail(clip), "coral" if lost else "", enter=partial(self.file_menu, clip),
                                 state="coral" if lost else "pending" if clip.position is None else
                                 "amber" if clip.match == project.NAMED else "mint"))
        rows.show(items)
        if self.clip:
            rows.at = next(i for i, row in enumerate(items) if row.id == str(self.clip.file))
        self.selected(rows)

    def start_rows(self):
        """还没有素材时：添加、最近的工程、几项设置。"""
        items = [Row("add", "添加文件", enter=self.action_add)]
        if recent := settings.recent():
            items.append(Row(label="最近工程"))
            items += [Row(str(path), path.stem, f"{datetime.fromtimestamp(path.stat().st_mtime):%m-%d %H:%M}",
                          short(path.parent), enter=partial(self.open_project, path)) for path in recent]
        items.append(Row(label="设置"))
        folder = settings.folder()
        items.append(Row("folder", "工程目录", "未设定" if folder is None else short(folder) if folder else "素材所在目录",
                         enter=self.choose_place))
        items.append(self.choice("appearance", "外观", [*APPEARANCES.items()], settings.appearance(), self.set_appearance))
        if left := temp.leftovers():
            items.append(Row("leftovers", "残留临时文件", render.show_size(temp.size(left)), "上次中断的任务，回车删除", "amber",
                             enter=self.clean))
        return items

    def clean(self):
        temp.clean(temp.leftovers())
        self.show_files()
        self.write("残留临时文件已删除", "mint")

    def clip_detail(self, clip):
        parts = [] if clip.position is None else [f"起始 {brief(clip.position, 3)}"]
        if clip.media.video:
            parts += video_format(clip)
        else:
            parts += sound_format(clip.media.audio[0])
        if clip.position is not None and clip.match:
            parts.append(f"匹配 {clip.match.split()[-1]}" if "/" in clip.match else clip.match)
        if clip.drift:
            parts.append(f"漂移 {clip.drift * 1e6:+.1f} ppm")
        return " · ".join(parts + ["反相"] * clip.inverted)

    def lane(self, clip):
        """文件在第几路视频或第几个机位，从 0 开始。"""
        names = VIDEOS if clip.media.video else MICS
        return next(i for i, name in enumerate(names) if any(c is clip for c in getattr(self.project, name)))

    def file_menu(self, clip):
        name = "视频" if clip.media.video else "机位"
        options = [(i, f"{name} {i + 1}", "") for i in range(4)] if name == "机位" or len(self.project.videos) > 1 else []
        if self.project.path:
            options.append(("position", "起始位置", "" if clip.position is None else brief(clip.position, 3)))
        options.append(("remove", "移出工程", ""))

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
        rows.current.note = "起始位置"
        rows.refresh()
        self.edit("files", "" if clip.position is None else brief(clip.position, 3), partial(self.set_position, clip))

    def set_position(self, clip, text):
        if self.busy:
            raise BootlegError("正在处理")
        seconds = parse_time(text.removeprefix("-"))
        self.project.place(clip, -seconds if text.startswith("-") else seconds)
        self.settle(f"{clip.file.name}  起始 {brief(clip.position, 3)}")

    def refuse_while_busy(self):
        if self.busy:
            self.write("正在处理")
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
            self.write("一次只能放一张图片", "coral")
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
            self.write(f"已添加 {added} 个文件")
            self.go(FILES)

    def add_picture(self, path):
        p = self.project
        if self.ready and self.page == EXPORT and not p.videos and len(p.pictures) == 1:
            self.set_picture(path, 1)
        elif self.ready and self.page == TIMELINE and self.gap:
            self.set_picture(path)
        else:
            raise BootlegError("图片只能放在时间线的空档" if p.videos else "图片只能放在时间线页")

    def open_project(self, path):
        try:
            p = project.load(path)
            for clip in p.files:
                clip.media  # 现在就发现缺失的文件
        except BootlegError as e:
            self.write(str(e), "coral")
            return
        self.project, self.clip, self.history, self.output = p, None, [], None
        settings.remember(path)
        self.settle(f"已打开 {path.name}")

    def action_remove(self):
        if self.clip is None or self.refuse_while_busy():
            return
        self.project.remove(self.clip)
        self.write(f"已移出 {self.clip.file.name}")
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
            self.write("未添加素材")
            return
        if p.path is None:
            first = min(p.videos or p.mics, key=lambda c: c.file.name).file.resolve()
            if settings.folder() is None and not await self.ask_place(first):
                return
            p.path = self.new_path(first)
            if p.path is None:
                return
            if p.path.exists() and not await self.push_screen_wait(Confirm(
                    f"工程文件已存在，是否覆盖？\n{short(p.path)}", "覆盖")):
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
            self.show_files()

    def new_path(self, first):
        """新工程的路径；文件夹不能用时返回 None。"""
        folder = settings.folder()
        if not folder:
            return first.with_suffix(".toml")
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.write(f"工程目录不可用：{folder}（{e.strerror}）", "coral")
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
        self.settle("对齐完成", "mint")
        if self.project.cut_only:
            self.landing = EXPORT

    landing = None  # 测量完成后自动前往的页

    def report(self):
        """对齐结果只在对齐之后显示一次。"""
        if self.reporting:
            self.reporting = False
            self.push_screen(Report([(re.sub(r"(\d)", r" \1", name), text, tone)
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
                raise BootlegError(f"{len(missing)} 个文件未匹配，需指定起始位置或移出工程")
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

        self.start_job("测量电平", job, lambda _: self.settled(message, tone))

    def settled(self, message, tone):
        p = self.project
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
        if text != next(reversed(self.history), None):
            merge = self.stepping and self.stepping == self.stepped and len(self.history) > 1
            self.history = [*(self.history[:-1] if merge else self.history[-99:]), text]
        self.stepped = self.stepping
        try:
            self.project.save()
        except OSError as e:
            self.write(f"工程保存失败：{e}", "coral")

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
            self.write("没有可撤销的操作")
            return
        try:
            p = project.load(before.path, past.pop())
            known = {c.file.resolve(): c for c in before.files}
            for clip in p.files:
                if same := known.get(clip.file.resolve()):  # 文件没变，读过的信息接着用
                    vars(clip).update({k: v for k, v in vars(same).items() if k not in vars(Clip(clip.file))})
                clip.media
        except BootlegError as e:
            self.write(f"无法撤销：{e}", "coral")
            return
        self.project, self.clip, self.history, self.stepped = p, None, past, None
        self.rename_output()
        self.write(f"已撤销，还可撤销 {len(past)} 步")
        self.settle()

    # ---- 光标与缩放 ----

    def stamp(self, time):
        """光标处的时间；放大后多显示一位小数。"""
        a, b = self.view
        return brief(time, int(b - a < 100))

    def move_cursor(self, time, reach=0.0):
        """移动光标；reach 秒以内有空档、又没有正好落在空档里时，落到那个空档的开头。"""
        end = self.project.end
        self.cursor_time = min(max(0.0, time), end)
        if reach and not self.gap:
            near = [a for a, b, _ in self.project.visuals()
                    if a < self.cursor_time + reach and b > self.cursor_time - reach]
            if near:
                self.cursor_time = min(near, key=lambda a: abs(a - self.cursor_time))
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

    def show_scene(self):
        """光标处的内容，两行。"""
        p, time = self.project, self.cursor_time
        gaps, gap = p.visuals(), self.gap
        if gap:
            a, b, picture = gaps[gap - 1]
            rows = [("空档" if p.videos else "画面", f"{gap}/{len(gaps)}", f"{brief(a)}–{brief(b)} · {brief(b - a)}"),
                    ("填充" if p.videos else "内容", picture.name if picture else "黑场", "")]
        else:
            scene = next((s for s in p.scenes() if s.start <= time < s.end), None) or p.scenes()[-1]
            rows = [("片段", scene.clip.file.name, f"{brief(scene.start)}–{brief(scene.end)}")]
            if len(p.lanes) > 1:
                cut = p.cut_at(time)
                wanted = cut.video if cut else 1
                rows.append(("视频源", f"视频 {scene.video}", " · ".join(
                    ([f"切换点 {brief(cut.start, 3)}"] if cut else [])
                    + ([f"视频 {wanted} 无画面"] if scene.video != wanted else []))))
        self.query_one("#scene").update(Content("\n").join(Content.assemble(
            ("┃ ", "$line"), ("> " if i else "  ", "bold $orchid"), (f"{name:　<{LABEL // 2}}", "$text" if i else "$secondary"),
            (value, "$mint" if i else "$text"), (f"  {note}", "$muted")) for i, (name, value, note) in enumerate(rows)))
        self.query_one("#timeline").refresh(layout=True)
        self.query_one("#waves").refresh()
        self.query_one("#track").note = self.stamp(time)
        self.query_one("#track").refresh()

    def action_scene(self):
        """回车：编辑光标处的空档、画面或视频源。"""
        p, gap = self.project, self.gap
        if gap:
            picture = p.visuals()[gap - 1][2]
            options = [("black", "黑场", ""), ("image", "图片…", picture.name if picture else "")]
            if not p.videos:
                options += [("split", "在光标处分段", "")] + [("merge", "并入上一段", "")] * (gap > 1)

            def apply(chosen):
                if chosen[0] == "black":
                    self.set_picture(None)
                elif chosen[0] == "image":
                    self.browse(IMAGES)
                else:
                    getattr(self, chosen[0])()

            self.choose(f"{'空档' if p.videos else '画面'} {gap}", options, ["image" if picture else "black"], apply)
        elif len(p.lanes) > 1:
            now = next((s.video for s in p.scenes() if s.start <= self.cursor_time < s.end), None)
            options = [(n, f"视频 {n}", "" if any(c.position <= self.cursor_time < c.end for c in clips) else "无画面")
                       for n, clips in p.lanes.items()]
            options += [("unswitch", "删除切换点", "")] * bool(p.cut_at(self.cursor_time))
            self.choose(f"视频源 · 从 {self.stamp(self.cursor_time)} 起", options, [now],
                        lambda chosen: self.action_unswitch() if chosen[0] == "unswitch" else
                        self.switch(chosen[0]) if chosen[0] != now else None)
        else:
            self.write("光标处没有可编辑的内容")

    def switch(self, video):
        """从光标处改用第 video 路视频。"""
        p = self.project
        if video not in p.lanes:
            raise BootlegError(f"没有视频 {video}")
        time = p.switch(self.cursor_time, video)
        moved = time - self.cursor_time
        self.save()
        self.write(f"切换点 {brief(time, 3)}  视频 {video}"
                   + (f"  对齐到关键帧，偏移 {moved:+.2f} 秒" if abs(moved) >= 0.02 else ""))
        self.move_cursor(time + 1e-6)

    def action_unswitch(self):
        p = self.project
        cut = p.cut_at(self.cursor_time) if len(p.lanes) > 1 else None
        if cut is None:
            self.write("光标处没有切换点")
            return
        p.unswitch(self.cursor_time)
        self.save()
        self.write(f"已删除切换点 {brief(cut.start, 3)}")
        self.show_scene()

    def set_picture(self, path, gap=None):
        p, gap = self.project, gap or self.gap
        if p.videos:
            p.set_gap(path, gap)
        else:
            p.change_picture(p.pictures[gap - 1].start, path)
        self.write(f"{'空档' if p.videos else '画面'} {gap}  {path.name if path else '黑场'}")
        self.save()
        self.refresh_all()

    def split(self):
        """没有视频时，从光标处开始换一张画面，先放黑场。"""
        p = self.project
        if any(abs(x.start - self.cursor_time) < 0.05 for x in p.pictures) or self.cursor_time > p.end - 0.05:
            raise BootlegError("光标处已经是分段的边界")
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
        self.query_one("#track").show([(t, NAMES[t]) for t in p.tracks], self.track, self.stamp(self.cursor_time))
        self.query_one("#waves").refresh()
        if not p.tracks:
            self.query_one("#level").show([Row("none", "音频", "无")])
            return
        level = p.levels[self.track]
        source, _, times = levels.summary(p, self.track)
        spots, peak = clip_spots(times), levels.peak_after(p, self.track)
        auto = lambda key: "自动" if key in level.auto else ""
        self.query_one("#level").show([
            Row("gain", "增益", decibels(level.gain), auto("gain"),
                change=lambda step: self.adjust(gain=round(level.gain + step * STEP, 1)),
                enter=lambda: self.edit("level", f"{level.gain + 0.0:.1f}", lambda text: self.adjust(gain=number(text)))),
            Row("balance", "声道平衡", f"L {decibels(level.left)} / R {decibels(level.right)}", auto("balance"),
                change=self.lean, enter=lambda: self.edit(
                    "level", f"{level.left + 0.0:.1f} / {level.right + 0.0:.1f}", self.set_balance)),
            self.choice("declip", "削波修复", [(False, "关"), (True, "开")], level.declip, self.set_declip,
                        f"{len(spots)} 处削波" if spots else "无削波", level.declip, "coral" if spots else "muted"),
            Row("peak", "输出峰值", full_scale(peak),
                f"源 {full_scale(levels.db(float(source.max())))}", "amber" if peak > 0.05 else "mint"),
        ])

    def switched(self, segment, value):
        """顶部的一排选项换了一项。"""
        self.stepped = None
        if segment.id == "track":
            self.track = value
            self.show_level()
        else:
            self.use_method(value)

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
            raise BootlegError(f"无效数值 {text!r}，格式为 L / R，如 0 / -1.5")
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
            self.write(f"{NAMES[track]}  削波修复完成", "mint")

        self.start_job("削波修复", job, done)

    # ---- 导出 ----

    def show_export(self):
        p = self.project
        method, e = p.method, p.export
        if e.video:
            self.compression["video"] = {**vars(Video()), **e.video}
        if e.sound and method == "encode":
            self.compression["sound"] = {**vars(Sound()), **e.sound}
        if method != "sound":
            self.containers[method] = p.format
        self.query_one("#method").show([(m, METHODS[m]) for m in p.methods], method)
        self.query_one("#options").show([
            *(self.video_rows() if method != "sound" else ()), *(self.sound_rows() if p.tracks else ()),
            Row(label="输出"),
            Row("format", "容器", p.extension.upper()) if method == "sound" else
            self.choice("format", "容器", [(f, f.upper()) for f in FORMATS], p.format, self.set_format),
            Row("range", "范围", f"{brief(parse_time(e.start or '0'))}–{brief(parse_time(e.end) if e.end else p.end)}",
                "" if e.start or e.end else "全长",
                enter=lambda: self.edit("options", f"{e.start or '0:00'} - {e.end or brief(p.end)}", self.set_range)),
            Row("output", "路径", short(self.target), enter=lambda: self.edit(
                "options", str(self.target), self.set_output)),
        ])
        self.show_estimate()

    def video_rows(self):
        p, e = self.project, self.project.export
        yield Row(label="视频")
        if not p.videos:
            pictures = [picture for *_, picture in p.visuals()]
            names = {picture.name for picture in pictures if picture}
            yield Row("pictures", "画面", "黑场" if not names else names.pop() if len(pictures) == 1
                      else f"{len(pictures)} 段，图片 {len(names)} 张", enter=partial(self.go, TIMELINE))
            yield Row("vcodec", "编码", "H.264", "25p")
            sizes = [(s, "照片原尺寸" if s == "photo" else s.replace("x", "×")) for s in p.sizes if s != "photo" or names or any(pictures)]
            size = p.chosen_size if p.chosen_size in dict(sizes) else sizes[0][0]
            yield self.choice("size", "分辨率", sizes, size, self.set_size)
            return
        source = " · ".join(video_format(p.reference))
        if p.method == "copy":
            yield Row("vcodec", "编码", "复制", source)
        else:
            yield self.choice(
                "vcodec", "编码", [("", "复制"), ("h265", "H.265"), ("h264", "H.264")], e.video.get("codec", ""),
                lambda codec: self.compress("video", codec=codec),
                source if not e.video else "硬件编码" if hardware() else "软件编码")
        if len(p.sizes) > 1:
            yield self.choice("size", "规格", [(s, readable(s)) for s in p.sizes], p.chosen_size, self.set_size)
        if e.video:
            media, video = render._source(p), Video(**e.video)
            target = video.media(media).video
            now = video.mbps(target)

            def change(step):
                rest = [m for m in MBPS if (m - now) * step > 0]
                if rest:
                    self.compress("video", rate=min(rest, key=lambda m: abs(m - now)))

            yield Row("vrate", "码率", f"{now:g} Mbps", f"源 {bitrate(p.reference):.3g} Mbps", change=change,
                      ends=(now > MBPS[0], now < MBPS[-1]),
                      enter=lambda: self.edit("options", f"{now:g}", lambda text: self.compress(
                          "video", rate=number(text, "Mbps"))))
            full = Video(video.codec).media(media).video
            heights = [0, *(h for h in HEIGHTS if h < min(full["width"], full["height"]))]
            shape = lambda h: "{width}×{height}".format_map(replace(video, height=h).media(media).video)
            now_height = video.height if video.height in heights else 0
            yield self.choice("vheight", "分辨率", [(h, shape(h)) for h in heights], now_height,
                              lambda h: self.compress("video", height=h), "" if now_height else "同源")
        else:
            used = {id(s.clip): 0.0 for s in p.scenes()}
            for s in p.scenes():
                used[id(s.clip)] += s.end - s.start
            converted = [c for c in p.converted if id(c) in used]
            for i, clip in enumerate(converted[:3]):
                yield Row(f"convert{i}", "" if i else "转码", clip.file.name,
                          f"{readable(render.difference(clip, p.reference))} · {brief(used[id(clip)])}", "amber")
            if len(converted) > 3:
                yield Row("convert3", "", f"另 {len(converted) - 3} 个文件", "", "amber")
        if hardware() and (e.video or p.converted):
            yield self.choice("fast", "编码速度", [(True, "快速"), (False, "标准")], e.fast, partial(self.set_export, "fast"))

    def sound_rows(self):
        p, e, method = self.project, self.project.export, self.project.method
        tracks, chosen = p.tracks, p.sound
        yield Row(label="音频", tone="glacier")
        yield self.choice("audio", "音轨", [(t, NAMES[t]) for t in (*tracks, *["mix"] * (len(tracks) > 1))], chosen,
                          partial(self.set_export, "audio"))
        for track in tracks if chosen == "mix" else ():
            gain = e.mix.get(track)
            yield Row(f"mix-{track}", f"  {NAMES[track]}", "不加入" if gain is None else decibels(gain), check=gain is not None,
                      change=lambda step, t=track, g=gain: self.set_mix(t, 0.0 if g is None else g + step * STEP),
                      enter=lambda t=track, g=gain: self.edit(
                          "options", "" if g is None else f"{g:.1f}",
                          lambda text: self.set_mix(t, number(text) if text else None)))
        main = chosen if chosen != "mix" else next((t for t in MICS if t in tracks), tracks[0])
        source = p.clips(main)[0].media.audio[0]
        rate = int(source["sample_rate"])
        lossless = "FLAC" if p.format == "mkv" else "ALAC"
        sound = Sound(**e.sound) if e.sound else Sound("pcm") if method == "sound" else None
        if p.cut_only:
            yield Row("acodec", "编码", "复制", " · ".join(sound_format(source)))
        elif not sound:
            sixteen = chosen != "mix" and render._is_sixteen_bit(p, chosen, rate, e.fill)
            note = f"{16 if sixteen else 24}-bit · {kilohertz(rate)}"
            deep = source["sample_fmt"].startswith(("flt", "dbl")) and source["codec_name"].startswith("pcm_")
            note = f"{note} · 源 {sound_format(source)[0]}" if deep else f"无损 · {note}"
            if method == "copy":
                yield Row("acodec", "编码", lossless, note)
        if method != "copy":
            options = [("pcm", "PCM"), ("aac", "AAC")]
            yield self.choice("acodec", "编码", options if method == "sound" else [("", lossless), *options[::-1]],
                              sound.codec if sound else "", lambda codec: self.compress("sound", codec=codec),
                              "" if sound else note)
        if sound:
            if sound.codec == "aac":
                yield self.choice("akbps", "码率", [(k, f"{k} kbps") for k in KBPS[::-1]], sound.kbps,
                                  lambda kbps: self.compress("sound", kbps=kbps))
            else:
                yield self.choice("adepth", "位深", [(d, f"{d}-bit{' float' if d == 32 else ''}") for d in DEPTHS],
                                  sound.depth, lambda depth: self.compress("sound", depth=depth),
                                  "源 " + " · ".join(sound_format(source)[:-1]))
                yield Row("abits", "码率", f"{sound.bits(rate) / 1000:g} kbps")
            top = Sound(sound.codec).sample_rate(rate)
            rates = [*(r for r in SAMPLE_RATES[::-1] if r < top), top]
            now = sound.sample_rate(rate)
            yield self.choice("arate", "采样率", [(r, kilohertz(r)) for r in rates], now,
                              lambda r: self.compress("sound", rate=0 if r == top else r),
                              "同源" if now == rate else f"源 {kilohertz(rate)}")
        others = [t for t in tracks if t != chosen]
        if method != "sound" and others:
            attach = [t for t in others if t in e.attach]
            copied = [t for t in attach if render._copied(p, t, self.target, sound)]
            cycle = [[], *([t] for t in others), *[others] * (len(others) > 1)]

            def change(step):
                at = cycle.index(attach) + step if attach in cycle else 0
                if 0 <= at < len(cycle):
                    self.set_export("attach", cycle[at])

            at = cycle.index(attach) if attach in cycle else 1
            yield Row("attach", "附带音轨", "、".join(NAMES[t] for t in attach) or "无", check=bool(attach),
                      ends=(at > 0, at < len(cycle) - 1),
                      note=" · ".join(["复制", *sound_format(p.clips(copied[0])[0].media.audio[0])]) if len(copied) == len(attach) == 1 else "",
                      change=change, enter=lambda: self.choose(
                          "附带音轨", [(t, NAMES[t], "") for t in others], attach, partial(self.set_export, "attach"), True))
        mix = [t for t in tracks if t in e.mix] if chosen == "mix" else [chosen]
        silent = sum(b - a for t in mix if t in MICS for a, b, _, clip in render._pieces(p, t, 0.0, p.end, False) if clip is None)
        if silent >= 0.5 and any(t in ORIGINALS for t in tracks):
            yield self.choice("fill", "无录音段", [(False, "静音"), (True, "原声")], e.fill, partial(self.set_export, "fill"),
                              f"共 {brief(silent)}")
        if chosen == "mix":
            peak = render._mix_peak(p, {t: e.mix[t] for t in mix}, lambda text: None) if mix else -math.inf
            peak = min(peak, levels.TARGET_PEAK) if peak > 0 else peak  # 混音超过 0 dB 时会自动压低
        else:
            peak = levels.peak_after(p, chosen)
        clipping = peak > 0.05 and not (sound and sound.float)
        yield Row("peak", "输出峰值", full_scale(peak), "削波" if clipping else "", "amber" if clipping else "mint", "amber")

    def show_estimate(self):
        p = self.project
        try:
            options = self.export_options()
            pipeline.summary(p, **options)  # 检查设置
            size, extra = pipeline.needs(p, **options)
        except BootlegError as e:
            self.query_one("#estimate").update(Content.assemble((str(e), "$coral")))
            return
        parts = [f"约 {render.show_size(size)}"]
        if p.export.video and p.method == "encode" and hardware():
            start, stop = options["start"] or 0.0, min(options["end"] or p.end, p.end)
            target = Video(**p.export.video).media(render._source(p)).video
            seconds = render.encode_time(p, start, stop, target, p.export.fast)
            parts.append(f"约 {round(seconds / 60)} 分钟" if seconds >= 90 else f"约 {max(1, round(seconds))} 秒")
        if extra >= 1e8:
            parts.append(f"临时文件 {render.show_size(extra)}")
        text, tone = " · ".join(parts), "secondary"
        if options["output"].parent.is_dir():
            free = render.free_space(options["output"])
            text += f" · 可用 {render.show_size(free)}"
            tone = "amber" if free < size + extra else tone
        self.query_one("#estimate").update(Content.assemble((text, f"${tone}")))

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

    def use_method(self, method):
        e = self.project.export
        if method == "copy":
            e.format, e.video, e.sound = self.containers.get("copy", self.project.video_format), {}, {}
        elif method == "encode":
            e.format = self.containers["encode"]
            e.video = dict(self.compression["video"]) if self.project.videos else {}
            e.sound = dict(self.compression["sound"]) if self.project.tracks else {}
        else:
            e.format, e.video, e.sound = "wav", {}, {}
        self.changed()

    def compress(self, kind, **changes):
        """改编码参数；codec 为空表示复制或无损。"""
        p, new = self.project, {}
        if changes.get("codec") != "":
            base = vars(Sound("pcm")) if kind == "sound" and p.method == "sound" else self.compression[kind]
            new = {**base, **getattr(p.export, kind), **changes}
            {"video": Video, "sound": Sound}[kind](**new)  # 检查内容
        setattr(p.export, kind, new)
        self.changed()

    def set_size(self, size):
        self.project.size = "auto" if size == self.project.sizes[0] else size
        self.changed()

    def set_format(self, name):
        self.project.export.format = name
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
            raise BootlegError(f"无效范围 {text!r}，格式如 3:10 - 1:45:00")
        start, end = (parse_time(x) if x else None for x in parts)
        if (start or 0) >= min(p.end if end is None else end, p.end):
            raise BootlegError(f"无效范围：开始须早于结束，且在总长 {brief(p.end)} 以内")
        p.export.start = parts[0] if start else ""
        p.export.end = "" if end is None or end >= round(p.end) or parts[1] == brief(p.end) else parts[1]
        self.changed()

    def set_output(self, text):
        path = Path(text or self.project.default_output).expanduser()
        if "\\" in text and (folder := Path(text.replace("\\", ""))).is_dir():  # 从访达拖入的文件夹
            path = folder
        path = path.absolute()
        if path.is_dir():
            path /= self.project.default_output.name
        suffix = path.suffix.lower()[1:]
        if suffix not in (*FORMATS, "wav", "m4a"):
            raise BootlegError(f"不支持的扩展名 {path.suffix or '（空）'}，可用 mkv、mp4、mov、wav、m4a")
        self.project.follow_output(path, self.compression["sound"])
        if self.project.format == "wav":
            self.project.export.video = {}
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
            if p.cut_only and options["start"] is None and options["end"] is None:
                raise BootlegError("未设定范围，输出与源文件相同")
            pipeline.summary(p, **options)  # 先发现设置错误，免得白问一次覆盖
        except BootlegError as e:
            self.write(str(e), "coral")
            return
        if output.exists() and not await self.push_screen_wait(
                Confirm(f"文件已存在，是否覆盖？\n{short(output)}", "覆盖")):
            return
        lack = pipeline.shortage(p, **options)
        if lack and not await self.push_screen_wait(Confirm(lack, "仍然导出")):
            return
        if not self.busy:
            self.start_job("导出", lambda log, on_progress: pipeline.export(
                p, overwrite=True, log=log, run=self.runner(on_progress), force=True, **options), self.exported)

    def exported(self, output):
        self.outputs.append(output)
        self.write(f"导出完成  {output.name}", "mint")
        desktop.notify(f"导出完成：{output.name}")
        self.show_estimate()
        if desktop.MAC:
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
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        self.end_edit()
        if not self.ready:
            self.write("未对齐")
            return
        p = copy.deepcopy(self.project)
        try:
            if not p.tracks:
                raise BootlegError("没有音频，无法预览")
            options = {k: v for k, v in p.export_options().items() if k in ("audio", "mix", "fill")}
        except BootlegError as e:
            self.write(str(e), "coral")
            return
        at = self.clip.position if self.page == FILES and self.clip else self.cursor_time
        at = max(0.0, min(at, p.end - 1))
        folder = self.player_folder()
        self.start_job("预览", lambda log, on_progress: render.render_preview(
            p, folder, at, log=log, run=self.runner(on_progress), **options), self.play)

    def action_check(self):
        """文件页听选中的文件，其他页听要导出的机位；电平页听选中的机位。"""
        if len(self.screen_stack) > 1 or self.refuse_while_busy():
            return
        self.end_edit()
        if not self.ready:
            self.write("未对齐")
            return
        p, folder = self.project, self.player_folder()
        only, track = self.clip if self.page == FILES else None, self.track if self.page == LEVELS else None
        self.start_job("试听对齐", lambda log, on_progress: render.render_check(p, folder, track, only, log=log), self.play)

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
                raise ffmpeg.Cancelled("已取消")
            text = f"{label}  {step}" if step else label
            if fraction >= 0.9995:  # 画面和声音都写完了，ffmpeg 还在整理文件
                text += "（收尾）"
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
            error = f"意外错误：{type(e).__name__}: {e}"
        self.call_from_thread(self.finish_job, done, result, error, tone)

    def finish_job(self, done, result, error, tone):
        self.busy = False
        self.query_one(Status).clear()
        if self.quitting:
            self.exit()
        elif error:
            self.write(error, tone)
            if done == self.exported and not self.cancel.is_set():
                desktop.notify("导出没有完成")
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
            self.push_screen(LogView([*map(key_line, KEYS.splitlines())], "按键", end=False))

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
        print(f"输出    {output}")
    return app.return_code or 0
