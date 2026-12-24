"""规格不同的片段：导出用硬件编码转换，预览改用小画面；没有硬件编码器时仍能完成。"""

import subprocess

import pytest

from bootleg import compress, ffmpeg, render
from test_mixed import SMALL, assert_same_picture, folder, frames, make, source  # noqa: F401
from test_project import HEVC, X264

BIG = [*X264, "-vf", "scale=1920:1080", "-preset", "ultrafast"]


@pytest.mark.parametrize("codec, pixels, encoder", [
    ("hevc", "yuv420p10le", "hevc_videotoolbox"), ("hevc", "yuv420p", "hevc_videotoolbox"),
    ("h264", "yuv420p", "h264_videotoolbox"), ("h264", "yuv422p10le", "libx264"), ("prores", "yuv422p10le", "prores_ks")])
def test_encoder_choice(monkeypatch, codec, pixels, encoder):
    stream = {"codec_name": codec, "pix_fmt": pixels, "width": 3840, "height": 2160, "avg_frame_rate": "30/1"}
    monkeypatch.setattr(render, "hardware", lambda: True)
    monkeypatch.setattr(compress, "hardware", lambda: True)
    assert render._convert_encoder(stream)[0] == encoder
    monkeypatch.setattr(render, "hardware", lambda: False)
    assert "videotoolbox" not in render._convert_encoder(stream)[0]


def test_without_hardware_encoder(folder, tmp_path, monkeypatch):
    monkeypatch.setattr(render, "hardware", lambda: False)
    monkeypatch.setattr(compress, "hardware", lambda: False)
    p, paths = make(folder, tmp_path, {"A": SMALL, "B": HEVC, "C": HEVC}, "mp4")
    out = render.export(p, tmp_path / "o.mp4", end=60)
    assert_same_picture(out, folder / "A.mp4", 0)


def test_preview_is_small_only_where_needed(folder, tmp_path):
    p, paths = make(folder, tmp_path, {"A": BIG, "B": X264, "C": X264}, "mp4")
    p.size = p.sizes[1]  # 成片用大画面，后面两段要转换
    assert p.chosen_size == "1920x1080" and len(p.converted) == 2
    steps = []

    def run(cmd, output, duration, step=""):
        steps.append(step)
        subprocess.run(cmd, check=True)

    said = []
    show = lambda at: render.render_preview(p, tmp_path, at, 10, log=said.append, run=run)
    show(2)
    video = ffmpeg.probe(tmp_path / "preview.mkv").video
    assert video["height"] == 1080 and not any("压缩" in s for s in steps)  # 原样取出
    assert not any("720p" in s for s in said)
    show(50)
    video = ffmpeg.probe(tmp_path / "preview.mkv").video
    assert video["height"] == 720 and not any("转换" in s for s in steps) and any("720p" in s for s in said)
    count = len(frames(tmp_path / "preview.mkv"))
    assert abs(count - 10 * ffmpeg.frame_rate(video)) <= 2
