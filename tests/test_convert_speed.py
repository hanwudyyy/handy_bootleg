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
    monkeypatch.setattr(render, "hardware", lambda codec="h265": "videotoolbox")
    monkeypatch.setattr(compress, "hardware", lambda codec="h265": "videotoolbox")
    assert render._convert_encoder(stream)[0] == encoder
    monkeypatch.setattr(render, "hardware", lambda codec="h265": None)
    assert "videotoolbox" not in render._convert_encoder(stream)[0]


def test_depth_fallback(monkeypatch):
    monkeypatch.setattr(compress, "_encoders", lambda: ["hevc_nvenc", "hevc_qsv"])
    monkeypatch.setattr(compress, "_probe", lambda family, codec, depth: family == "qsv" or depth != "422-10")
    stream = dict(codec_name="hevc", pix_fmt="yuv422p10le", width=1920, height=1080, avg_frame_rate="25/1")
    assert compress.Video().depths(stream) == ["420-10", "420-8"]
    assert render._convert_encoder(stream)[0] == "libx265"
    assert render._convert_encoder(dict(stream, pix_fmt="yuv420p10le"))[0] == "hevc_nvenc"
    assert render._convert_encoder(dict(stream, codec_name="h264", pix_fmt="yuv420p"))[0] == "libx264"
    monkeypatch.setattr(compress, "_probe", lambda *args: args[-1] == "420-8")
    assert compress.Video().depths(stream) == ["420-8"]
    assert render._convert_encoder(dict(stream, pix_fmt="yuv420p10le"))[0] == "libx265"


def test_without_hardware_encoder(folder, tmp_path, monkeypatch):
    monkeypatch.setattr(render, "hardware", lambda codec="h265": None)
    monkeypatch.setattr(compress, "hardware", lambda codec="h265": None)
    p, paths = make(folder, tmp_path, {"A": SMALL, "B": HEVC, "C": HEVC}, "mp4")
    out = render.export(p, tmp_path / "o.mp4", end=60)
    assert_same_picture(out, folder / "A.mp4", 0)
