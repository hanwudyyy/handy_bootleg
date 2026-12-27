"""英文界面：译文齐全、每一页都没有漏掉的中文、文字放得下。"""

import ast
import re
import subprocess
from pathlib import Path

import pytest
from rich.cells import cell_len

from bootleg import cli, lang, settings, tui
from bootleg.windows import WINDOWS
from bootleg.english import ENGLISH
from test_project import folder, source  # noqa: F401
from test_tui import SIZE, drop, files, finish, reach, screen_text, write  # noqa: F401

CHINESE = re.compile("[一-鿿，。、；：（）？“”]")
INTERNAL = {r"[/\s,，]+", r"^\d+\s*[.、．)）]\s*"}  # 不给用户看的


def test_complete():
    """源码里每一句中文都有英文，也没有多余的译文；中文不写在 f-string 里，否则查不到。"""
    used = set()
    for path in Path(lang.__file__).parent.glob("*.py"):
        if path.name == "english.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        notes = {id(x.body[0].value) for x in ast.walk(tree) if isinstance(getattr(x, "body", None), list) and x.body
                 and isinstance(x.body[0], ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                assert not any(isinstance(v, ast.Constant) and CHINESE.search(v.value) for v in node.values), (path, node.lineno)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in notes:
                used |= {node.value} if CHINESE.search(node.value) else set()
    assert used - INTERNAL == set(ENGLISH)


def test_translations():
    """译文填的内容与原文相同，没有剩下中文。"""
    holes = lambda text: [x if x[0] in ":!}" else x[1:] for x in re.findall(r"\{([^}]*\})", text)]
    for text, english in ENGLISH.items():
        assert sorted(holes(text)) == sorted(holes(english)), text
        assert text.count("\n") == english.count("\n"), text
        assert text == "中文" or not CHINESE.search(english), text


@pytest.mark.parametrize("env, found", [
    ({"LC_ALL": "zh_CN.UTF-8", "LANG": "en_US.UTF-8"}, "zh"), ({"LANG": "en_US.UTF-8"}, "en"),
    ({"LANG": "ja_JP.UTF-8"}, "en"), ({"LC_ALL": "C.UTF-8", "LANG": "zh_CN.UTF-8"}, "zh"),
    pytest.param({}, "zh", marks=pytest.mark.skipif(WINDOWS, reason="读的是系统接口")),
])
def test_system(monkeypatch, env, found):
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(lang.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, '(\n    "zh-Hans-CN",\n    en\n)\n'))
    lang.use("auto")
    assert lang.current == found


def test_command_line(files, monkeypatch, capsys):
    monkeypatch.setenv("BOOTLEG_LANG", "en")
    toml = str(files / "show.toml")
    assert cli.main(["new", toml, *(str(files / n) for n in ("A.mp4", "B.mp4", "1a.wav", "2.wav"))]) == 0
    for args in (["show", toml], ["export", toml, "--dry-run"], ["level", toml, "mic1", "--gain", "3"], ["info", str(files / "A.mp4")]):
        assert cli.main(args) == 0
    assert cli.main(["show", "没有.toml"]) == 1
    printed = capsys.readouterr()
    assert "Error: The project file does not exist" in printed.err
    assert not CHINESE.search((printed.out + printed.err).replace("没有.toml", ""))
    text = Path(toml).read_text(encoding="utf-8")
    assert 'match = "高 ' in text  # 两种语言写出的工程文件相同，只有注释跟着语言
    assert not CHINESE.search("".join(line for line in text.splitlines(True) if line.startswith("#")))
    monkeypatch.setenv("BOOTLEG_LANG", "zh")
    assert cli.main(["show", toml]) == 0
    assert "高 " in capsys.readouterr().out


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_interface(files, monkeypatch, size):
    monkeypatch.chdir(files)
    app = tui.BootlegApp()

    async def look(pilot, where):
        await pilot.pause()
        for line in (screen_text(app) + "\n" + "\n".join(app.messages)).splitlines():
            assert not CHINESE.search(line.replace("中文", "")), (where, line)
        for id in ("#files", "#level", "#options"):
            for r in app.screen_stack[0].query_one(id).items:
                assert (id == "#files" and r.id) or cell_len(r.label) <= tui.label_width() - 2 * bool(r.id), (where, r.label)
        keys = app.screen_stack[0].query_one("#keys")
        assert cell_len(str(keys.render())) <= keys.size.width, (where, str(keys.render()))

    async with app.run_test(size=size) as pilot:
        await reach(app, pilot, "language")
        while settings.language() != "en":
            await pilot.press("right")
        app.messages.clear()  # 换语言之前的消息
        await look(pilot, "首页")
        await reach(app, pilot, "folder")
        await pilot.press("enter")
        await look(pilot, "工程目录")
        await pilot.press("escape", "a")
        await look(pilot, "选择文件")
        await pilot.press("escape")
        await drop(app, pilot, *(files / n for n in ("A.mp4", "B.mp4", "1a.wav", "1b.wav", "2.wav")))
        await look(pilot, "对齐前")
        await pilot.press("f5")
        await finish(app, pilot)
        await look(pilot, "对齐结果")
        assert "Alignment" in screen_text(app) and "Mic  " not in screen_text(app)
        await pilot.press("enter")
        await reach(app, pilot, str(app.project.videos[0].file))
        await look(pilot, "对齐后")
        await pilot.press("enter")
        await look(pilot, "文件菜单")
        await pilot.press("escape", "tab")
        await look(pilot, "电平")
        await reach(app, pilot, "gain")
        await pilot.press("enter")
        await write(pilot, app, "abc")
        await look(pilot, "无效增益")
        await pilot.press("escape", "tab")
        await look(pilot, "时间线")
        await pilot.press("n", "enter")
        await look(pilot, "空档")
        await pilot.press("escape", "tab")
        for name in ("No re-encoding", "H.265", "H.264", "Off"):
            assert app.focused.current.value == name
            await look(pilot, name)
            await pilot.press("right")
        await pilot.press("question_mark")
        await look(pilot, "按键")
        text = app.screen.query_one("VerticalScroll Static")
        assert text.size.height == tui.lang.T(tui.KEYS).count("\n") + 1, "按键说明折行了"
        await pilot.press("escape", "l")
        await look(pilot, "日志")
        await pilot.press("escape", "ctrl+z")
        await finish(app, pilot)
        await look(pilot, "撤销")
