"""检查结果：把分散在各处的情况汇总成一张清单，需要处理的排在前面。"""

from dataclasses import dataclass

from . import levels, render
from .ffmpeg import BootlegError
from .project import MANUAL, MICS, NAMED, ORIGINALS, STAMPED, TRACK_NAMES

ORDER = "!·✓"  # 需要处理、供参考、没问题


@dataclass
class Finding:
    mark: str
    text: str


def report(p):
    """对齐结果：[(项目, 内容, 颜色)]，颜色见 widgets.GLYPHS。只列事实。"""
    clips = p.files
    missing = [c.file.name for c in clips if c.position is None]
    named = [c.file.name for c in clips if c.match == NAMED]
    rows = [("文件", f"{len(clips) - len(missing) - len(named)}/{len(clips)} 已对齐", "glacier" if missing or named else "mint")]
    rows += [("未匹配", name, "coral") for name in missing]
    rows += [("无法比对", f"{name}，按文件名排列", "amber") for name in named]
    if missing:
        return rows
    mics = [t for t in p.tracks if t not in ORIGINALS]
    for track in mics or p.tracks:
        if (peak := levels.peak_after(p, track)) > 0.05:
            rows.append((TRACK_NAMES[track], f"峰值 {peak:+.1f} dBFS，削波", "amber"))
    if gaps := p.gap_list():
        rows.append(("视频", f"空档 {len(gaps)} 处，" + (
            f"{render.clock(gaps[0][0])}–{render.clock(gaps[0][1])}" if len(gaps) == 1 else
            f"共 {render.clock(sum(b - a for a, b in gaps))}"), "glacier"))
    return rows


def collect(p):
    """需要先测量过电平（有文件没有位置时除外）。"""
    clips = p.files
    missing = [c for c in clips if c.position is None]
    if missing:
        return [Finding("!", f"{c.file.name} 对不上") for c in missing]
    try:
        p.check()
    except BootlegError as e:
        return [Finding("!", str(e))]
    found = [*_files(p, clips), *_picture(p), *_sound(p)]
    return sorted(found, key=lambda f: ORDER.index(f.mark))


def _files(p, clips):
    named = [c for c in clips if c.match == NAMED]
    if named:
        yield Finding("!", f"{len(named)} 个录音无法比对，按文件名首尾相接，请核对")
    elif len(clips) > 1:
        yield Finding("✓", f"{len(clips)} 个文件全部有位置")
    stamped = [c.file.name for c in clips if c.match == STAMPED]
    if stamped:
        yield Finding("✓", f"按录音机时间戳定位：{'、'.join(stamped)}")
    for clip in clips:
        if clip.match == MANUAL:
            yield Finding("·", f"{clip.file.name} 的位置是手动填写的")
    for track in MICS:
        for a, b in zip(p.clips(track), p.clips(track)[1:]):
            if abs(a.to_timeline(a.media.duration) - b.position) < 1e-4:
                yield Finding("✓", f"{a.file.name} 与 {b.file.name} 无缝衔接")


def _picture(p):
    if not p.videos:
        yield Finding("·", "没有视频：可以只导出声音，或配上黑场、图片")
        return
    scenes = p.scenes()
    filled = {}  # 没有切换点要求、自动换上另一路的
    for scene in scenes:
        cut = p.cut_at(scene.start)
        if scene.video != (cut.video if cut else min(p.lanes)):
            filled.setdefault(scene.video, []).append(scene)
    for video, parts in filled.items():
        yield Finding("·", f"{len(parts)} 处共 {render.clock(sum(s.end - s.start for s in parts))} "
                      f"没有主画面，自动用视频{video}")
    for clip in [c for c in p.converted if any(s.clip is c for s in scenes)]:
        yield Finding("·", f"{clip.file.name} 规格不同，导出视频时只转换这一段："
                      f"{render.difference(clip, p.reference)}")
    for i, (a, b, picture) in enumerate(p.visuals(), 1):
        yield Finding("·", f"画面空档 {i}（{render.clock(b - a)}）：{picture.name if picture else '黑场'}")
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
                yield Finding("·", f"{name}峰值 {levels.signed(peak)} dB，float 会保留，但直接播放会爆")
                continue
            yield Finding("!", f"{name}导出会削顶（峰值 {levels.signed(peak)} dB）")
        if track in ORIGINALS and mics:
            continue
        spots = levels.clip_spots(levels.summary(p, track)[2])
        if spots and not p.levels[track].declip:
            yield Finding("·", f"{name}录音本身有 {len(spots)} 处爆音")
        gaps = [(a, b) for a, b, _, clip in render._pieces(p, track, 0.0, p.end, False)
                if clip is None and b - a >= 0.5]
        if gaps and track not in ORIGINALS:
            yield Finding("·", f"{name}有 {len(gaps)} 处共 {render.clock(sum(b - a for a, b in gaps))} 没有录音")
        if any(c.mixed_phase for c in p.clips(track)):
            yield Finding("·", f"{name}与原声只有部分频段反相，不适合混在一起")
    if p.tracks and clean:
        yield Finding("✓", "导出不会削顶")
