"""常驻播放器：把整条时间线交给 mpv，直接读原片，不生成片段；播放、跳转和当前位置通过管道来往。"""

import json
import math
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

from . import ffmpeg, levels, render, temp
from .compress import Video
from .ffmpeg import BootlegError
from .lang import T
from .project import ORIGINALS, TRACK_NAMES
from .windows import WINDOWS, Pipe

SILENT = {"sample_fmt": "s16", "sample_rate": 48000, "channels": 2}
PCM = {"u8": "pcm_u8", "s16": "pcm_s16le", "s32": "pcm_s32le", "flt": "pcm_f32le", "dbl": "pcm_f64le"}
FILL_SECONDS, FILL_FPS = 60, 10  # 黑场和图片做成一小段视频，不够长就重复
OPTIONS = ["--no-config", "--idle=yes", "--force-window=yes", "--keep-open=yes", "--pause=yes", "--hr-seek=yes",
           "--hr-seek-demuxer-offset=0.01",  # 正好跳到关键帧时，刚载入后可能越过它停到下一个
           # 解不出多少帧才改用软件解码：Mac 上跳转后头几帧解不出是正常的，不要因此改用软件；
           # Windows 的显卡不支持这种素材时，这些帧会丢掉，设大了会停到后面的关键帧
           "--hwdec=auto-safe", f"--hwdec-software-fallback={3 if WINDOWS else 60}",
           "--focus-on=never", "--ontop=yes", "--autofit=50%", "--auto-window-resize=no",
           "--osc=no", "--osd-bar=no"]  # 不显示进度条，位置看时间线


def _entry(path, start, length):
    name = str(path)
    return f"%{len(name.encode())}%{name},{start:.6f},{length:.6f}"


def _repeat(path, length):
    return [_entry(path, 0, min(FILL_SECONDS, length - i)) for i in range(0, math.ceil(length), FILL_SECONDS)]


def _still(project, picture, folder):
    """黑场或图片，做成一小段成片画幅的视频。"""
    changed = picture.stat().st_mtime if picture else 0
    path = Path(folder, f"still-{abs(hash((picture, changed)))}.mp4")
    if not path.exists():
        s = Video("h264", height=720).media(render._source(project)).video
        size = f"{s['width']}:{s['height']}"
        source = (["-loop", "1", "-framerate", str(FILL_FPS), "-i", str(render._still(picture, path.with_suffix(".png")))]
                  if picture else ["-f", "lavfi", "-i", f"color=black:s={size.replace(':', 'x')}:r={FILL_FPS}"])
        ffmpeg._output(["ffmpeg", "-v", "error", *source, "-t", str(FILL_SECONDS), "-vf",
                        f"scale={size}:force_original_aspect_ratio=decrease,pad={size}:-1:-1:black,setsar=1,format=yuv420p",
                        "-c:v", "libx264", "-preset", "ultrafast", "-g", str(FILL_FPS), "-y", str(path)],
                       T("无法生成空档画面"))
    return path


def _silence(sound, folder):
    """一小段静音，解码后的格式与音轨 sound 相同。"""
    kind, rate, channels = _format(sound)
    layout = sound.get("channel_layout") or {1: "mono", 2: "stereo"}.get(channels, f"{channels}c")
    codec, ext = PCM.get(kind, "wavpack"), "wav" if kind in PCM else "wv"
    path = Path(folder, f"silence-{kind}-{rate}-{layout}.{ext}")
    if not path.exists():
        exact = [] if kind in PCM else ["-sample_fmt", kind]
        ffmpeg._output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={rate}:cl={layout}",
                        "-t", str(FILL_SECONDS), "-c:a", codec, *exact, "-y", str(path)], T("无法准备要听的声音"))
    return path


def _format(sound):
    return sound.get("sample_fmt"), int(sound["sample_rate"]), sound["channels"]


def _parts(project, track, fill):
    """混音时把一条音轨按来源和格式拆成几条，同一条里别处为静音：{名字: 各段}。

    mpv 遇到格式变化会重建整个混音滤镜，各条音轨就对不齐了，所以每条从头到尾格式不变。
    """
    pieces = render._pieces(project, track, 0.0, project.end, fill)
    kind = lambda piece: (piece[2], _format(piece[3].media.audio[0])) if piece[3] else None
    return {f"{track}/{i}": [piece if kind(piece) == k else (*piece[:3], None) for piece in pieces]
            for i, k in enumerate(dict.fromkeys(filter(None, map(kind, pieces))))}


def timeline(project, folder, fill=False, mix=()):
    """整条时间线的 mpv 播放列表（EDL）：第一条是画面，之后每条音轨一条，再是混音要用的。"""
    parts = [(s.start, s.clip, None) for s in project.scenes()] if project.videos else []
    parts += [(a, None, picture if picture and picture.is_file() else None) for a, _, picture in project.visuals()]
    parts.sort(key=lambda part: part[0])
    if parts[0][0] > 1e-6:
        parts.insert(0, (0.0, None, None))
    picture = []
    # 很短的间隙没有列出来，前一段延长过去，停在最后一帧，与导出一致
    for (a, clip, still), b in zip(parts, [*(p[0] for p in parts[1:]), project.end]):
        if clip:
            picture.append(_entry(clip.file.resolve(), clip.to_file(a) + clip.media.start_time, b - a))
        else:
            picture += _repeat(_still(project, still, folder), b - a)
    streams = [";".join(picture)]
    lanes = {t: render._pieces(project, t, 0.0, project.end, fill) for t in project.tracks}
    for track in mix:
        lanes |= _parts(project, track, fill)
    for name, pieces in lanes.items():
        like, sound = next((clip for *_, clip in pieces if clip), None), []
        for a, b, _, clip in pieces:
            if not clip:
                sound += _repeat(_silence(like.media.audio[0] if like else SILENT, folder), b - a)
                continue
            rate = int(clip.media.audio[0]["sample_rate"])
            # 录音机走时偏差：切成小段，每段开头重新对准，错开的只有一两个采样
            step = max(0.25, 1 / (rate * abs(clip.drift))) if clip.drift else b - a
            count = max(1, math.ceil((b - a) / step))
            for i in range(count):
                # 先把接缝取整再相减，否则几百段的误差会累积
                x, y = (round(a + (b - a) * n / count, 6) for n in (i, i + 1))
                sound.append(_entry(clip.file.resolve(), max(0.0, clip.to_file(x)) + clip.media.start_time, y - x))
        streams.append(f"!track_meta,title={name};{';'.join(sound)}")
    return "edl://" + ";!new_stream;".join(streams)


def sound_filter(project, track, pieces, mixing=False):
    """这条音轨的电平和极性，与 render._track 一致；用原声补上的部分各用各的。"""
    reference = False if mixing else project.clips(track)[0].inverted
    gains = []  # [(到什么时候为止, 左, 右)]
    declip = False
    for _, b, source, clip in pieces:
        if not clip:
            continue
        declip = declip or project.levels[source].declip
        gain = levels.channel_gains(project.levels[source])
        if clip.media.audio[0]["channels"] == 1:
            gain = gain * math.sqrt(2)  # 单声道变成立体声时会低 3 dB
        if clip.inverted != reference and (mixing or source != track):
            gain = -gain
        if gains and tuple(gains[-1][1:]) == tuple(gain):
            gains.pop()
        gains.append((b, *gain))
    steps = [levels.DECLIP] if declip else []
    steps.append("aformat=sample_fmts=dblp:channel_layouts=stereo")
    if len(gains) == 1:
        steps.append("pan=stereo|" + "|".join(f"c{i}={gains[0][i + 1]:.9f}*c{i}" for i in (0, 1)))
    elif gains:
        sides = []
        for i in (0, 1):
            value = f"{gains[-1][i + 1]:.9f}"
            for until, *gain in reversed(gains[:-1]):
                value = f"if(lt(t,{until:.6f}),{gain[i]:.9f},{value})"
            sides.append(f"val({i})*{value}")
        steps.append(f"aeval='{'|'.join(sides)}':c=same")
    return ",".join(steps)


class Player:
    """一个 mpv 窗口。读取线程只更新 time、paused 等状态，界面自己来取。"""

    def __init__(self, *options):
        command = ["mpv", *OPTIONS, f"--title={T('handy_bootleg 预览')}", *options]
        quiet = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)
        if WINDOWS:  # 这里的 mpv 不能接过现成的管道，只能由它建一个，再连上去
            pipe = rf"\\.\pipe\handy-bootleg-{os.getpid()}-{time.monotonic_ns()}"
            self.process = subprocess.Popen([*command, f"--input-ipc-server={pipe}"], **quiet)
            try:
                self.pipe = Pipe(pipe, lambda: self.alive)
            except OSError:
                self.process.kill()
                raise BootlegError(T("播放窗口没有打开，请检查 mpv 和素材文件")) from None
        else:
            self.pipe, theirs = socket.socketpair()
            with theirs:
                self.process = subprocess.Popen([*command, f"--input-ipc-client=fd://{theirs.fileno()}"],
                                                pass_fds=[theirs.fileno()], **quiet)
        self.time, self.paused, self.ended = 0.0, True, False
        self.settled = False  # 载入或跳转已经完成；完成之前 time 是要去的地方
        self.next = None  # 上一次跳转还没完成时，接下来要去的地方
        self.target = None  # 跳转以后还没有播放过：要去的地方，画面停在离它最近的一帧
        self.failed = False
        self.pressed = 0  # 在播放窗口里按了几次 a
        self.typed = []  # 在播放窗口里按的、要由界面处理的键
        self.list = self.sound = self.tracks = None
        self.lock, self.sending = threading.RLock(), threading.Lock()  # 播放列表很长，发到一半时别的命令不能插进来
        self.aligned = None  # 混音里的各条音轨是从哪一刻对齐的
        self.asked, self.heard = 1, 1  # 最近一次载入或跳转的编号；mpv 答复到了哪一次
        self.send("observe_property", 1, "time-pos")
        self.send("observe_property", 2, "pause")
        self.send("observe_property", 3, "eof-reached")
        self.send("keybind", "a", "script-message next-track")
        threading.Thread(target=self._read, daemon=True).start()

    @property
    def alive(self):
        return self.process.poll() is None

    def send(self, *command, id=0):
        try:
            with self.sending:
                self.pipe.sendall(json.dumps({"command": command, "request_id": id}).encode() + b"\n")
        except OSError:  # 窗口刚被关掉
            pass

    def _read(self):
        with self.pipe.makefile("rb") as lines:
            for line in lines:
                with self.lock:
                    self._receive(json.loads(line))

    def _receive(self, message):
        event, name, data = (message.get(k) for k in ("event", "name", "data"))
        if name == "time-pos" and data is not None:
            if self.settled:
                self.time = data
        elif name == "pause":
            self.paused = data
            if not data:
                self.target = None
        elif name == "eof-reached":
            self.ended = bool(data)
        elif event == "playback-restart" and self.heard == self.asked:  # 更早一次的消息可能刚刚才到
            if self.settled and self.aligned is not None:  # 在播放窗口里跳转了，混音要重新对齐
                self.send("get_property", "time-pos", id=-1)
            self._arrived()
        elif message.get("request_id") == -1 and data is not None:
            if self.aligned is not None and self.settled and abs(data - self.aligned) > (0.05 if self.paused else 0.5):
                self.seek(data)
        elif event == "client-message" and message["args"] == ["next-track"]:
            self.pressed += 1
        elif event == "client-message" and message["args"][0] == "key":
            self.typed.append(message["args"][1])
        elif event == "end-file" and message.get("reason") == "error":
            self.failed = True
        elif event == "file-loaded":
            self.send("get_property", "track-list", id=1)
        elif message.get("request_id", 0) > 1:
            self.heard = message["request_id"]
        elif message.get("request_id") == 1 and data:
            self.tracks = {t["title"]: t["id"] for t in reversed(data) if t["type"] == "audio" and "title" in t}
            self._listen()

    def show(self, project, folder, audio, mix=None, fill=False, at=0.0):
        """显示这个工程；画面和素材没变时只换声音，不打断播放。audio 是音轨或 mix。"""
        if audio == "mix":
            peak = render._mix_peak(project, mix, lambda text: None)
            sound = [(name, f"{sound_filter(project, t, pieces, True)},volume={gain}dB:precision=double")
                     for t, gain in mix.items() for name, pieces in _parts(project, t, fill).items()
                     ], levels.TARGET_PEAK - peak if peak > 0 else 0.0
            edl = timeline(project, folder, fill, mix)
        else:
            sound = [(audio, sound_filter(project, audio, render._pieces(project, audio, 0.0, project.end, fill)))
                     ] if audio in project.tracks else [], 0.0
            edl = timeline(project, folder, fill)
        with self.lock:
            self._show(edl, sound, at, project.end)

    def _show(self, edl, sound, at, end):
        before, self.sound = self.sound, sound
        if edl != self.list:
            if self.list:  # 素材或切换点变了，从现在的位置接着放
                at = max(0.0, min(self.time, end - 0.1))
            self.list, self.tracks, self.next = edl, None, None
            self._leave(at)
            self.aligned = None
            self.asked += 1
            self.send("loadfile", edl, "replace", -1, {"start": f"{at:.6f}", "aid": "no", "lavfi-complex": ""}, id=self.asked)
        elif self.tracks is not None and sound != before:
            self._listen()

    def wait(self, tick=lambda: None):
        """等画面出来。"""
        while not self.settled:
            if self.failed or not self.alive:
                raise BootlegError(T("播放窗口没有打开，请检查 mpv 和素材文件"))
            tick()
            time.sleep(0.02)

    def _listen(self):
        """按 self.sound 选音轨、设滤镜。"""
        tracks, _ = self.sound
        if len(tracks) < 2:
            self.aligned = None
            self.send("set_property", "lavfi-complex", "")
            for track, chain in tracks:
                self.send("set_property", "af", f"lavfi=[{chain}]")
                self.send("set_property", "aid", self.tracks[track])
            return
        self.send("set_property", "af", "")
        self.send("set_property", "aid", "no")
        at = self.next if self.next is not None else self.time
        if self.settled:
            self._seek(at)
        else:
            self.next = at

    def _mix(self, start):
        """混音的滤镜。amix 不看时间，跳转后各条音轨送来的第一块声音又有先有后，所以都从 start 裁起；
        换文件的接缝处会多或少几个采样，由 aresample 按时间补齐或裁掉。"""
        tracks, lower = self.sound
        graph = [f"[aid{self.tracks[t]}]atrim=start={start:.6f},aresample=async=1:min_hard_comp=0.0001,{chain}[m{i}]" for i, (t, chain) in enumerate(tracks)]
        graph.append("".join(f"[m{i}]" for i in range(len(tracks)))
                     + f"amix=inputs={len(tracks)}:normalize=0,volume={lower:.4f}dB:precision=double[ao]")
        self.send("set_property", "lavfi-complex", ";".join(graph))

    def seek(self, time):
        """跳到 time；连续移动时只去最后一处。"""
        with self.lock:
            if self.settled:
                self._seek(time)
            else:
                self.next = self.time = self.target = time

    def _seek(self, time):
        self._leave(time)
        self.next = None
        if len(self.sound[0]) > 1 and self.tracks:
            if self.aligned is None:  # 刚接上混音的几条音轨时，mpv 第一次跳转会越过起点，停到下一个关键帧，所以再跳一次
                self.next = time
            self.aligned = time
            self._mix(time)
        self.asked += 1
        self.send("seek", time, "absolute+exact", id=self.asked)

    def _leave(self, time):
        self.settled, self.time, self.target = False, time, time if self.paused else None

    def _arrived(self):
        self.settled = True
        if self.next is not None:
            time, self.next = self.next, None
            self.seek(time)

    @property
    def moved(self):
        """播放到或在窗口里跳到的位置；还停在上一次要去的地方时为 None。"""
        if not self.settled or (self.target is not None and abs(self.time - self.target) < 0.1):
            return None
        return self.time

    def play(self, on=True):
        self.paused = not on
        self.send("set_property", "pause", not on)

    def forward(self, *keys):
        """播放窗口在前面时，这些键也交给界面；按住时连续送。"""
        for key in keys:
            self.send("keybind", key, f"repeatable script-message key {key}")

    def say(self, text):
        self.send("show-text", text, 1500)

    def close(self):
        self.send("quit")
        try:
            self.process.wait(2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.pipe.close()


def following(project, audio, mix):
    """按 a 以后听哪个：依次是每条音轨，设置了混音时还有混音。"""
    names = [*project.tracks, *["mix"] * bool(mix)]
    return names[(names.index(audio) + 1) % len(names)] if audio in names else audio


def name(audio):
    return T(TRACK_NAMES.get(audio, "混音"))


def play(project, at=0.0, duration=None, audio="mic1", mix=None, fill=False):
    """命令行的预览：从 at 播放到结尾，给了 duration 就只播放这么长。"""
    mix = render._check_audio(project, audio, (), mix)
    if at >= project.end:
        raise BootlegError(T("时间范围无效：起点必须早于终点，且在总长 {:.3f} 秒以内", project.end))
    with temp.Space(project.path.parent) as folder:
        player = Player()
        try:
            player.show(project, folder, audio, mix, fill, at)
            player.wait()
            player.play()
            print(T("预览    空格暂停，a 切换音轨，左右方向键快进快退，q 关闭"))
            pressed = 0
            while player.alive and not player.ended and (duration is None or player.time < at + duration):
                if player.pressed != pressed:
                    pressed = player.pressed
                    audio = following(project, audio, mix)
                    player.show(project, folder, audio, mix, fill)
                    player.say(name(audio))
                time.sleep(0.05)
        finally:
            player.close()
