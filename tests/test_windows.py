"""Windows 上才走的代码：能在别的系统上验证的部分。"""

import io
import json
import subprocess
from pathlib import Path

import pytest

from bootleg import align, desktop, ffmpeg, lang, player, project, settings, temp, tui, widgets, windows
from bootleg.ffmpeg import BootlegError
from test_project import created, folder, show, source  # noqa: F401
from test_tui import SIZE


def test_split_paths():
    assert windows.split_paths(r'"C:\my show\A 1.mp4" D:\b.wav "E:\c.wav"') == [r"C:\my show\A 1.mp4", r"D:\b.wav", r"E:\c.wav"]


def test_dropped_files(tmp_path, monkeypatch):
    monkeypatch.setattr(widgets, "WINDOWS", True)
    files = [tmp_path / name for name in ("a b.mp4", "c.wav")]
    for f in files:
        f.touch()
    assert widgets.parse_paths(f'"{files[0]}" {files[1]}') == files
    assert widgets.parse_paths(str(files[0])) == files[:1]


@pytest.mark.parametrize("name, safe", [('a/b:c?"d"', "a-b-c-d-"), ("曲名. ", "曲名"), ("x|y<z>", "x-y-z-"), ("普通 name", "普通 name")])
def test_names(name, safe, monkeypatch):
    monkeypatch.setattr(project, "WINDOWS", True)
    p = project.Project(Path("/x/p.toml"), [], [], [])
    p.picks = [project.Pick(1, 2, name)]
    assert p.pick_files(Path("/x/out.mov"))[0][1] == Path(f"/x/out/01 {safe}.mov")


def test_missing_programs(monkeypatch):
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda name: None if name == "mpv" else name)
    monkeypatch.setattr(ffmpeg, "WINDOWS", False)
    with pytest.raises(BootlegError, match="找不到 mpv.*brew install ffmpeg mpv"):
        ffmpeg.check_tools()
    monkeypatch.setattr(ffmpeg, "WINDOWS", True)
    with pytest.raises(BootlegError, match="找不到 mpv.*winget"):
        ffmpeg.check_tools()
    assert ffmpeg.shown(["ffmpeg", "-i", r"C:\a b\c.mp4"]) == r'ffmpeg -i "C:\a b\c.mp4"'


def test_system_queries(monkeypatch):
    monkeypatch.setattr(temp, "WINDOWS", True)
    monkeypatch.setattr(temp, "running", lambda pid: pid == 5)
    assert temp._running(5) and not temp._running(6)
    monkeypatch.setattr(lang, "WINDOWS", True)
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(key, raising=False)
    for name, want in (("zh-Hans-CN", "zh"), ("en-US", "en")):
        monkeypatch.setattr(lang, "language", lambda: name)
        assert lang.system() == want


def test_desktop(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop, "MAC", False)
    monkeypatch.setattr(desktop, "WINDOWS", True)
    monkeypatch.setattr(desktop, "_open", lambda command, **options: calls.append((command, options)))
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    desktop.notify("it's 完成\"; rm")
    desktop.reveal(r"D:\my show\out.mov")
    assert calls[0][1]["env"]["BOOTLEG_TEXT"] == "it's 完成\"; rm" and "完成" not in "".join(calls[0][0])
    assert calls[1][0] == r'explorer /select,"D:\my show\out.mov"'


def test_window_connects_to_the_pipe(monkeypatch):
    """mpv 先建管道，再连上去；读到的事件照常处理，退出时让 mpv 关闭。"""
    commands, sent = [], []

    class Process:
        code = None

        def __init__(self, command, **options):
            assert "pass_fds" not in options
            commands.append(command)

        def poll(self):
            return self.code

        def wait(self, timeout=None):
            self.code = 0

    class Fake(io.BytesIO):
        sendall = staticmethod(lambda data: sent.append(json.loads(data)["command"]))

        def makefile(self, mode):
            return io.BytesIO(b'{"event":"property-change","name":"pause","data":false}\n')

    def connect(name, alive):
        assert commands[0][-1] == f"--input-ipc-server={name}" and name.startswith("\\\\.\\pipe\\handy-bootleg-") and alive()
        return Fake()

    monkeypatch.setattr(player, "WINDOWS", True)
    monkeypatch.setattr(player.subprocess, "Popen", Process)
    monkeypatch.setattr(player, "Pipe", connect)
    live = player.Player()
    live.close()
    assert sent[0] == ["observe_property", 1, "time-pos"] and sent[-1] == ["quit"]


def test_pipe(monkeypatch):
    """管道还没建好时重试；mpv 已经退出就不等了；对方关闭后读到结尾。"""
    class Job:
        def __init__(self, data):
            self.data = data

        def GetOverlappedResult(self, wait):
            assert wait
            return len(self.data), 0

        def getbuffer(self):
            return self.data + b"\0" * 9

    class Api:
        GENERIC_READ, GENERIC_WRITE, OPEN_EXISTING, FILE_FLAG_OVERLAPPED = 1, 2, 3, 0x40000000
        tries, chunks, written, closed = 0, [b'{"a":', b'1}\n{"b"', b":2}\n"], [], 0

        def CreateFile(self, name, access, share, security, how, flags, template):
            assert access == 3 and flags == 0x40000000
            self.tries += 1
            if self.tries < 3:
                raise FileNotFoundError
            return 7

        def ReadFile(self, handle, size, overlapped):
            assert handle == 7 and overlapped
            if not self.chunks:
                raise BrokenPipeError
            return Job(self.chunks.pop(0)), 0

        def WriteFile(self, handle, data, overlapped):
            self.written.append(data)
            return Job(data), 0

        def CloseHandle(self, handle):
            self.closed += 1

    api = Api()
    monkeypatch.setitem(__import__("sys").modules, "_winapi", api)
    pipe = windows.Pipe("x", lambda: True)
    assert api.tries == 3
    pipe.sendall(b"hello")
    with pipe.makefile("rb") as lines:
        assert [json.loads(x) for x in lines] == [{"a": 1}, {"b": 2}]
    pipe.close()
    assert api.written == [b"hello"] and api.closed == 1
    api.tries = -9
    with pytest.raises(FileNotFoundError):
        windows.Pipe("x", lambda: False)


async def test_changing_drives(tmp_path, monkeypatch):
    for name in ("C", "D"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(widgets, "WINDOWS", True)
    monkeypatch.setattr(widgets, "drives", lambda: ["/", str(tmp_path / "D")])
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        app.push_screen(tui.Picker(Path("/"), widgets.MEDIA))
        await pilot.pause(0.2)
        await pilot.press("backspace")
        await pilot.pause(0.2)
        assert isinstance(app.screen, widgets.Menu)
        await pilot.press("down", "enter")
        await pilot.pause(0.2)
        assert Path(app.screen.query_one(widgets.MediaTree).path) == tmp_path / "D"
        await pilot.press("backspace")  # 不在最上级时照常到上一级
        assert Path(app.screen.query_one(widgets.MediaTree).path) == tmp_path


def test_paths_in_project_files(show):  # noqa: F811
    """反斜杠在工程文件里要能原样读回来。"""
    import tomllib
    name = r"D:\new\table\é.mp4"
    assert tomllib.loads(f"file = {project._toml(name)}")["file"] == name


def test_memory_and_folder(monkeypatch):
    assert align.windows is windows
    monkeypatch.setattr(settings, "WINDOWS", True)
    assert settings.suggested() == r"~\Videos\bootleg"
