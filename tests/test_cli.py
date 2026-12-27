"""只用命令行走完整个流程；导出沿用工程里保存的设置。"""

import re
import shutil

import pytest

from bootleg import cli, ffmpeg, project, tui
from test_multicam import cameras, show, source  # noqa: F401
from test_project import error_ms, stereo
from test_tui import SIZE, aligned, change, finish, type_in


@pytest.fixture
def run(show, capsys, monkeypatch):
    """run(命令…) → 输出文字；默认要求成功。"""
    monkeypatch.chdir(show)

    def run(*args, code=0):
        capsys.readouterr()
        assert cli.main([str(a) for a in args]) == code
        said = capsys.readouterr()
        return said.err if code else said.out
    return run


def names(path):
    p = project.load(path)
    return {t: {c.file.name for c in getattr(p, t)} for t in (*project.VIDEOS, *project.MICS) if getattr(p, t)}


def test_whole_workflow(run, show, source):
    text = run("new", "s.toml", "P.mp4", "mic.wav", "A.mp4", "B.mp4")  # 顺序随意，自动判断归属
    lanes = names("s.toml")
    assert {frozenset(lanes["video"]), frozenset(lanes["video2"])} == {frozenset({"A.mp4", "B.mp4"}), frozenset({"P.mp4"})}
    assert lanes["mic1"] == {"mic.wav"} and "检查结果" in text

    run("add", "s.toml", "C.mp4")
    assert sum("C.mp4" in files for files in names("s.toml").values()) == 1
    assert "已经添加过" in run("add", "s.toml", "C.mp4", code=1)

    run("clip", "s.toml", "P", "--track", "video3")  # 可以不写扩展名
    assert names("s.toml")["video3"] == {"P.mp4"}
    run("add", "s.toml", shutil.copy(show / "mic.wav", show / "again.wav"))
    assert names("s.toml")["video3"] == {"P.mp4"}  # 手动指定的归属不会再变
    run("clip", "s.toml", "again.wav", "--remove")
    assert (show / "again.wav").exists() and "again.wav" not in str(names("s.toml"))

    before = project.load("s.toml").mic1[0].position
    run("clip", "s.toml", "mic.wav", "--position=-0:12.5")
    moved = project.load("s.toml").mic1[0]
    assert moved.position == -12.5 != before and moved.match == project.MANUAL
    for args, message in ((["nothing.wav", "--remove"], "现有："), (["mic.wav"], "请指定"),
                          (["mic.wav", "--track", "video2"], "是录音"), (["mic.wav", "--remove", "--track", "mic2"], "请指定")):
        assert message in run("clip", "s.toml", *args, code=1)


def test_export_without_options(run, show, source):
    """什么都不写也能导出，文件名和界面一样；再导出一次要加 -y。"""
    run("new", "s.toml", "A.mp4", "B.mp4", "mic.wav")
    text = run("export", "s.toml", "--end", "20")
    out = show / "A_synced.mov"
    assert out.exists() and re.search(r"总长 +0:00:20", text) and re.search(r"大小 +约", text)
    assert abs(error_ms(stereo(out), source, 10, 10)) <= 1
    assert "已存在" in run("export", "s.toml", "--end", "20", code=1)


def test_no_recording(run, show):
    """几段视频、没有录音也能建工程；只有一个视频时导出就是裁剪。"""
    text = run("new", "v.toml", "A.mp4", "B.mp4")  # 时间不重叠，又没有录音可以比对
    assert "对不上  A.mp4、B.mp4" in text and "bootleg clip v.toml" in text
    run("clip", "v.toml", "A", "--position", "0")
    assert "空档 1（15.0 秒）" in run("clip", "v.toml", "B", "--position", "0:45")
    run("export", "v.toml", "--end", "10", "-o", "v.mkv")
    run("new", "one.toml", "A.mp4")
    assert "只裁剪" in run("export", "one.toml", "--start", "3", "--end", "10")
    assert ffmpeg.probe(show / "A_cut.mov").audio[0]["codec_name"] == ffmpeg.probe(show / "A.mp4").audio[0]["codec_name"]
    assert "请给出" in run("new", "none.toml", code=1)


async def test_uses_what_the_interface_saved(show, capsys):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await change(app, pilot, "format", "MP4")
        await change(app, pilot, "adepth", "24-bit")
        await change(app, pilot, "adepth", "16-bit")
        await change(app, pilot, "attach", "原声")
        await type_in(app, pilot, "range", "- 0:08")
        await pilot.press("f6")
        await finish(app, pilot)
        assert app.outputs, app.messages[-1]
        expected = app.outputs[0]
        path = app.project.path
    saved = path.read_text()
    assert cli.main(["export", str(path), "-y", "-o", str(show / "same.mp4")]) == 0
    same = show / "same.mp4"
    assert expected.name == "A_synced.mp4" and expected.stat().st_size == same.stat().st_size
    assert [s["codec_name"] for s in ffmpeg.probe(same).audio] == ["pcm_s16le"] * 2

    def made(*args):
        assert cli.main(["export", str(path), "-y", *args]) == 0
        return ffmpeg.probe(next(show.glob("x.*")) if "-o" in args else expected)

    assert len(made("--attach", "none").audio) == 1
    assert made("--audio-codec", "lossless").audio[0]["codec_name"] == "alac"
    assert made("--audio-depth", "32").audio[0]["codec_name"] == "pcm_f32le"
    assert abs(made("--end", "5").duration - 5) < 0.1
    assert made("--audio", "original").audio[0]["codec_name"] == "pcm_s16le"
    assert made("--video-codec", "h264").video["codec_name"] == "h264"
    assert made("-o", str(show / "x.m4a")).audio[0]["codec_name"] == "aac"
    (show / "x.m4a").unlink()
    assert made("-o", str(show / "x.wav")).audio[0]["codec_name"] == "pcm_s16le"
    assert path.read_text() == saved  # 命令行的参数只管这一次


def test_preview_uses_saved_sound(run, show, monkeypatch):
    run("new", "s.toml", "A.mp4", "mic.wav")
    p = project.load("s.toml")
    p.export.audio = "original"
    p.save()
    seen = []
    monkeypatch.setattr(cli.player, "play", lambda p, at, duration, **options: seen.append((at, duration, options)))
    run("preview", "s.toml", "--at", "0:05")
    run("preview", "s.toml", "--audio", "mic1", "--fill", "original")
    assert seen[0] == (5, None, dict(audio="original", mix=None, fill=False))
    assert seen[1][2]["audio"] == "mic1" and seen[1][2]["fill"]


def test_single_camera_encoding(run, show):
    run("new", "one.toml", "A.mp4")
    run("export", "one.toml", "--video-codec", "h265", "--video-encoder", "software", "--end", "3")
    made = ffmpeg.probe(show / "A_synced.mov")
    assert made.video["codec_name"] == "hevc" and made.audio[0]["codec_name"] == "aac"
    run("export", "one.toml", "--end", "3", "-o", "a.flac", "--audio-depth", "16")
    made = ffmpeg.probe(show / "a.flac")
    assert not made.video and made.audio[0]["bits_per_raw_sample"] == "16"
    for ext, codec in (("mkv", "flac"), ("mov", "alac"), ("m4a", "alac")):
        run("export", "one.toml", "-o", f"x.{ext}", "--audio-codec", "lossless", "--audio-depth", "24", "--end", "3")
        made = ffmpeg.probe(show / f"x.{ext}")
        assert made.audio[0]["codec_name"] == codec and made.audio[0]["bits_per_raw_sample"] == "24"
        assert bool(made.video) == (ext != "m4a")
    assert "copy" in run("export", "one.toml", "--video-codec", "copy", "--video-fps", "half", code=1)
    assert "时间范围无效" in run("export", "one.toml", "--start", "1:00:00", "--dry-run", code=1)
    run("sync", "A.mp4", "mic.wav", "--offset", "0", "--end", "2", "-y")
    made = ffmpeg.probe(show / "A_synced.mov")
    assert made.video["codec_name"] == "h264" and made.audio[0]["codec_name"] == "pcm_s16le"


def test_override_saved_encoding(tmp_path):
    p = project.Project(tmp_path / "p.toml", [project.Clip(tmp_path / "v.mov", 0)], [], [])
    p.export.format = "mov"
    p.export.video = {"codec": "h264", "half": True, "software": True, "depth": "422-10"}
    p.export.sound = {"codec": "pcm", "depth": 32, "rate": 44100}
    parser = cli.build_parser()
    args = parser.parse_args(["export", str(p.path), "--video-fps", "source", "--video-encoder", "hardware",
                              "--audio-codec", "lossless"])
    cli._compression(p, vars(args))
    assert p.export.video == {"codec": "h264", "half": False, "software": False, "depth": "422-10"}
    assert p.export.sound == {"codec": "alac", "rate": 44100}
    cli._compression(p, vars(parser.parse_args(["export", str(p.path), "--audio-codec", "source"])))
    assert p.export.sound == {}
    with pytest.raises(ffmpeg.BootlegError):
        cli._compression(p, vars(parser.parse_args(["export", str(p.path), "--audio-codec", "source", "--audio-rate", "48000"])))
