"""检查结果：把分散在各处的情况汇总成一张清单，需要处理的排在前面。"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import levels, render, settings, temp
from .ffmpeg import BootlegError
from .project import MANUAL, MICS, NAMED, ORIGINALS, STAMPED, TRACK_NAMES

ORDER = "!·✓"  # 需要处理、供参考、没问题


@dataclass
class Finding:
    mark: str
    text: str
    hint: str = ""  # 界面里按回车会做什么
    action: tuple = ()  # ("clip", 文件) ("gain", 音轨) ("gap", 编号) ("time", 秒) ("level", 音轨, 秒) ("open", 工程) ("place",) ("clean",)


def start():
    """还没有素材时：最近的工程，以及新工程放在哪里。"""
    found = [Finding("·", f"{path.stem}   {datetime.fromtimestamp(path.stat().st_mtime):%m-%d %H:%M}   {_short(path.parent)}",
                     "继续", ("open", path)) for path in settings.recent()]
    if left := temp.leftovers():
        found.insert(0, Finding("!", f"上次中断留下的中间文件，共 {render.show_size(temp.size(left))}", "删除", ("clean",)))
    folder = settings.folder()
    if folder is not None:
        found.append(Finding("·", f"新工程放在{' ' + _short(folder) if folder else '素材旁边'}", "更改", ("place",)))
    return found


def _short(folder):
    folder, home = Path(folder), Path.home()
    return f"~/{folder.relative_to(home)}" if folder.is_relative_to(home) else str(folder)


def collect(p):
    """需要先测量过电平（有文件没有位置时除外）。"""
    clips = p.files
    missing = [c for c in clips if c.position is None]
    if missing:
        return [Finding("!", f"{c.file.name} 对不上", "填写位置", ("clip", c)) for c in missing]
    try:
        p.check()
    except BootlegError as e:
        return [Finding("!", str(e))]
    found = [*_files(p, clips), *_picture(p), *_sound(p)]
    return sorted(found, key=lambda f: ORDER.index(f.mark))


def _files(p, clips):
    named = [c for c in clips if c.match == NAMED]
    if named:
        yield Finding("!", f"{len(named)} 个录音无法比对，按文件名首尾相接，请核对",
                      "去核对", ("time", named[0].position))
    elif len(clips) > 1:
        yield Finding("✓", f"{len(clips)} 个文件全部有位置")
    stamped = [c.file.name for c in clips if c.match == STAMPED]
    if stamped:
        yield Finding("✓", f"按录音机时间戳定位：{'、'.join(stamped)}")
    for clip in clips:
        if clip.match == MANUAL:
            yield Finding("·", f"{clip.file.name} 的位置是手动填写的", "去查看", ("clip", clip))
    for track in MICS:
        for a, b in zip(p.clips(track), p.clips(track)[1:]):
            if abs(a.to_timeline(a.media.duration) - b.position) < 1e-4:
                yield Finding("✓", f"{a.file.name} 与 {b.file.name} 无缝衔接")


def _picture(p):
    if not p.videos:
        yield Finding("·", "没有视频：可以只导出声音，或配上黑场、图片", "去配图", ("gap", 1))
        return
    scenes = p.scenes()
    filled = {}  # 没有切换点要求、自动换上另一路的
    for scene in scenes:
        cut = p.cut_at(scene.start)
        if scene.video != (cut.video if cut else min(p.lanes)):
            filled.setdefault(scene.video, []).append(scene)
    for video, parts in filled.items():
        yield Finding("·", f"{len(parts)} 处共 {render.clock(sum(s.end - s.start for s in parts))} "
                      f"没有主画面，自动用视频{video}", "去查看", ("time", parts[0].start))
    for clip in [c for c in p.converted if any(s.clip is c for s in scenes)]:
        yield Finding("·", f"{clip.file.name} 规格不同，导出视频时只转换这一段："
                      f"{render.difference(clip, p.reference)}", "去查看", ("time", clip.position))
    for i, (a, b, picture) in enumerate(p.visuals(), 1):
        yield Finding("·", f"画面空档 {i}（{render.clock(b - a)}）：{picture.name if picture else '黑场'}",
                      "去设置", ("gap", i))
    if not p.gap_list():
        yield Finding("✓", "画面没有空档")


def _sound(p):
    mics = [t for t in p.tracks if t not in ORIGINALS]
    used = {p.export.audio, *p.export.attach, *(p.export.mix if p.export.audio == "mix" else ())}
    clean = True
    for track in p.tracks:
        name = TRACK_NAMES[track]
        peak = levels.peak_after(p, track)
        if peak > 0.05 and (track in mics or not mics or track in used):
            clean = False
            if p.export.sound.get("depth") == 32 and p.export.sound["codec"] == "pcm":
                yield Finding("·", f"{name}峰值 {levels.signed(peak)} dB，float 会保留，但直接播放会爆", "增益设为自动",
                              ("gain", track))
                continue
            yield Finding("!", f"{name}导出会削顶（峰值 {levels.signed(peak)} dB）", "增益设为自动",
                          ("gain", track))
        if track in ORIGINALS and mics:
            continue
        spots = levels.clip_spots(levels.summary(p, track)[2])
        if spots and not p.levels[track].declip:
            yield Finding("·", f"{name}录音本身有 {len(spots)} 处爆音", "去查看", ("level", track, spots[0]))
        gaps = [(a, b) for a, b, _, clip in render._pieces(p, track, 0.0, p.end, False)
                if clip is None and b - a >= 0.5]
        if gaps and track not in ORIGINALS:
            yield Finding("·", f"{name}有 {len(gaps)} 处共 {render.clock(sum(b - a for a, b in gaps))} 没有录音",
                          "去查看", ("time", gaps[0][0]))
        if any(c.mixed_phase for c in p.clips(track)):
            yield Finding("·", f"{name}与原声只有部分频段反相，不适合混在一起")
    if p.tracks and clean:
        yield Finding("✓", "导出不会削顶")
