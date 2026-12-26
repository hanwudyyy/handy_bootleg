"""检查结果：把分散在各处的情况汇总成一张清单，需要处理的排在前面。"""

from dataclasses import dataclass

from . import levels, render
from .compress import Sound
from .ffmpeg import BootlegError
from .lang import T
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
    rows = [(T("文件"), T("{}/{} 已对齐", len(clips) - len(missing) - len(named), len(clips)),
             "glacier" if missing or named else "mint")]
    rows += [(T("未匹配"), name, "coral") for name in missing]
    rows += [(T("无法比对"), T("{}，按文件名排列", name), "amber") for name in named]
    if missing:
        return rows
    mics = [t for t in p.tracks if t not in ORIGINALS]
    for track in mics or p.tracks:
        if (peak := levels.peak_after(p, track)) > 0.05:
            rows.append((T(TRACK_NAMES[track]), T("峰值 {:+.1f} dBFS，削波", peak), "amber"))
    if gaps := p.gap_list():
        rows.append((T("视频"), T("空档 {} 处，", len(gaps)) + (
            f"{render.clock(gaps[0][0])}–{render.clock(gaps[0][1])}" if len(gaps) == 1 else
            T("共 {}", render.clock(sum(b - a for a, b in gaps)))), "glacier"))
    return rows


def collect(p):
    """需要先测量过电平（有文件没有位置时除外）。"""
    clips = p.files
    missing = [c for c in clips if c.position is None]
    if missing:
        return [Finding("!", T("{} 对不上", c.file.name)) for c in missing]
    try:
        p.check()
    except BootlegError as e:
        return [Finding("!", str(e))]
    found = [*_files(p, clips), *_picture(p), *_sound(p)]
    return sorted(found, key=lambda f: ORDER.index(f.mark))


def _files(p, clips):
    named = [c for c in clips if c.match == NAMED]
    if named:
        yield Finding("!", T("{} 个录音无法比对，按文件名首尾相接，请核对", len(named)))
    elif len(clips) > 1:
        yield Finding("✓", T("{} 个文件全部有位置", len(clips)))
    stamped = [c.file.name for c in clips if c.match == STAMPED]
    if stamped:
        yield Finding("✓", T("按录音机时间戳定位：{}", T("、").join(stamped)))
    for clip in clips:
        if clip.match == MANUAL:
            yield Finding("·", T("{} 的位置是手动填写的", clip.file.name))
    for track in MICS:
        for a, b in zip(p.clips(track), p.clips(track)[1:]):
            if abs(a.to_timeline(a.media.duration) - b.position) < 1e-4:
                yield Finding("✓", T("{} 与 {} 无缝衔接", a.file.name, b.file.name))


def _picture(p):
    if not p.videos:
        yield Finding("·", T("没有视频：可以只导出声音，或配上黑场、图片"))
        return
    scenes = p.scenes()
    filled = {}  # 没有切换点要求、自动换上另一路的
    for scene in scenes:
        cut = p.cut_at(scene.start)
        if scene.video != (cut.video if cut else min(p.lanes)):
            filled.setdefault(scene.video, []).append(scene)
    for video, parts in filled.items():
        yield Finding("·", T("{} 处共 {} 没有主画面，自动用视频{}",
                                 len(parts), render.clock(sum(s.end - s.start for s in parts)), video))
    for clip in [c for c in p.converted if any(s.clip is c for s in scenes)]:
        yield Finding("·", T("{} 规格不同，导出视频时只转换这一段：{}", clip.file.name, render.difference(clip, p.reference)))
    for i, (a, b, picture) in enumerate(p.visuals(), 1):
        yield Finding("·", T("画面空档 {}（{}）：{}", i, render.clock(b - a), picture.name if picture else T("黑场")))
    if not p.gap_list():
        yield Finding("✓", T("画面没有空档"))


def _sound(p):
    mics = [t for t in p.tracks if t not in ORIGINALS]
    used = {p.sound, *([] if p.sound_only else p.export.attach)}
    sound = Sound(**p.export.sound) if p.export.sound else None
    clean = True
    for track in p.tracks:
        name = T(TRACK_NAMES[track])
        peak = levels.peak_after(p, track)
        if (peak > 0.05 and (track in mics or not mics or track in used)
                and not render._copied(p, track, p.default_output, sound, track != p.sound)):
            if render._sound(p, track, p.default_output, sound, None, p.export.fill).float:
                yield Finding("·", T("{}峰值 {} dB，float 会保留，但直接播放会爆", name, levels.signed(peak)))
            else:
                clean = False
                yield Finding("!", T("{}导出会削顶（峰值 {} dB）", name, levels.signed(peak)))
        if track in ORIGINALS and mics:
            continue
        spots = levels.clip_spots(levels.summary(p, track)[2])
        if spots and not p.levels[track].declip:
            yield Finding("·", T("{}录音本身有 {} 处爆音", name, len(spots)))
        gaps = [(a, b) for a, b, _, clip in render._pieces(p, track, 0.0, p.end, False)
                if clip is None and b - a >= 0.5]
        if gaps and track not in ORIGINALS:
            yield Finding("·", T("{}有 {} 处共 {} 没有录音", name, len(gaps), render.clock(sum(b - a for a, b in gaps))))
        if any(c.mixed_phase for c in p.clips(track)):
            yield Finding("·", T("{}与原声只有部分频段反相，不适合混在一起", name))
    if p.tracks and clean:
        yield Finding("✓", T("导出不会削顶"))
