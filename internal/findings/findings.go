// Package findings 把分散在各处的情况汇总成一张清单，需要处理的排在前面。
package findings

import (
	"context"
	"errors"
	"math"
	"path/filepath"
	"slices"
	"strings"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

// Finding 是一条检查结果。
type Finding struct {
	Mark string // ! 需要处理，· 供参考，✓ 没问题
	Text string
}

type list []Finding

func (l *list) add(mark, format string, args ...any) {
	*l = append(*l, Finding{mark, lang.F(format, args...)})
}

// Row 是对齐结果里的一行；Tone 是 ok、note、warn 或 bad。
type Row struct{ Name, Text, Tone string }

// Report 是对齐结果，只列事实。全部文件都有位置时，需要先测量过电平。
func Report(ctx context.Context, p *project.Project) ([]Row, error) {
	clips := p.Files()
	var missing, named []Row
	for _, c := range clips {
		if !c.Placed {
			missing = append(missing, Row{lang.T("未匹配"), c.Name(), "bad"})
		} else if c.Match == project.Named {
			named = append(named, Row{lang.T("无法比对"), lang.F("%s，按文件名排列", c.Name()), "warn"})
		}
	}
	tone, problems := "ok", len(missing)+len(named)
	if problems > 0 {
		tone = "note"
	}
	rows := slices.Concat([]Row{{lang.T("文件"), lang.F("%d/%d 已对齐", len(clips)-problems, len(clips)), tone}}, missing, named)
	if len(missing) > 0 {
		return rows, nil
	}
	tracks := p.Tracks()
	if mics := slices.DeleteFunc(slices.Clone(tracks), project.IsOriginal); len(mics) > 0 {
		tracks = mics
	}
	for _, t := range tracks {
		peak, err := p.PeakAfter(ctx, t)
		if err != nil {
			return nil, err
		}
		if peak > 0.05 {
			rows = append(rows, Row{lang.T(project.TrackNames[t]), lang.F("峰值 %+.1f dBFS，削波", peak), "warn"})
		}
	}
	gaps, err := p.GapList(ctx)
	if len(gaps) == 0 || err != nil {
		return rows, err
	}
	seconds := 0.0
	for _, g := range gaps {
		seconds += g.End - g.Start
	}
	where := lang.F("共 %s", render.Clock(seconds))
	if len(gaps) == 1 {
		where = render.Clock(gaps[0].Start) + "–" + render.Clock(gaps[0].End)
	}
	return append(rows, Row{lang.T("视频"), lang.F("空档 %d 处，%s", len(gaps), where), "note"}), nil
}

// Collect 需要先测量过电平（有文件没有位置时除外）。
func Collect(ctx context.Context, p *project.Project) ([]Finding, error) {
	var found list
	for _, c := range p.Files() {
		if !c.Placed {
			found.add("!", "%s 对不上", c.Name())
		}
	}
	if len(found) > 0 {
		return found, nil
	}
	if err := p.Check(); err != nil {
		if wrong := (media.Error{}); errors.As(err, &wrong) {
			return list{{"!", wrong.Text}}, nil
		}
		return nil, err
	}
	found.files(p)
	if err := found.picture(ctx, p); err != nil {
		return nil, err
	}
	if err := found.sound(ctx, p); err != nil {
		return nil, err
	}
	const order = "!·✓"
	slices.SortStableFunc(found, func(a, b Finding) int { return strings.Index(order, a.Mark) - strings.Index(order, b.Mark) })
	return found, nil
}

func (l *list) files(p *project.Project) {
	clips, named := p.Files(), 0
	var stamped []string
	for _, c := range clips {
		switch c.Match {
		case project.Named:
			named++
		case project.Stamped:
			stamped = append(stamped, c.Name())
		}
	}
	if named > 0 {
		l.add("!", "%d 个录音无法比对，按文件名首尾相接，请核对", named)
	} else if len(clips) > 1 {
		l.add("✓", "%d 个文件全部有位置", len(clips))
	}
	if len(stamped) > 0 {
		l.add("✓", "按录音机时间戳定位：%s", strings.Join(stamped, lang.T("、")))
	}
	for _, c := range clips {
		if c.Match == project.Manual {
			l.add("·", "%s 的位置是手动填写的", c.Name())
		}
	}
	for _, track := range project.Mics {
		clips := p.Clips(track)
		for i := 1; i < len(clips); i++ {
			if a, b := clips[i-1], clips[i]; math.Abs(a.ToTimeline(a.Media.Duration)-b.Position) < 1e-4 {
				l.add("✓", "%s 与 %s 无缝衔接", a.Name(), b.Name())
			}
		}
	}
}

func (l *list) picture(ctx context.Context, p *project.Project) error {
	if !p.HasVideo() {
		l.add("·", "没有视频：可以只导出声音，或配上黑场、图片")
		return nil
	}
	scenes, err := p.Scenes(ctx)
	if err != nil {
		return err
	}
	type total struct {
		video, count int
		seconds      float64
	}
	var filled []total // 没有切换点要求、自动换上另一路的
	for _, s := range scenes {
		wanted := p.Lanes()[0].Number
		if i := p.CutAt(s.Start); i >= 0 {
			wanted = p.Cuts[i].Video
		}
		if s.Video == wanted {
			continue
		}
		i := slices.IndexFunc(filled, func(t total) bool { return t.video == s.Video })
		if i < 0 {
			i, filled = len(filled), append(filled, total{video: s.Video})
		}
		filled[i].count++
		filled[i].seconds += s.End - s.Start
	}
	for _, t := range filled {
		l.add("·", "%d 处共 %s 没有主画面，自动用视频%d", t.count, render.Clock(t.seconds), t.video)
	}
	for _, c := range p.Converted() {
		if slices.ContainsFunc(scenes, func(s project.Scene) bool { return s.Clip == c }) {
			l.add("·", "%s 规格不同，导出视频时只转换这一段：%s", c.Name(), render.Difference(c, p.Reference()))
		}
	}
	gaps, err := p.Visuals(ctx)
	if err != nil {
		return err
	}
	for i, g := range gaps {
		l.add("·", "画面空档 %d（%s）：%s", i+1, render.Clock(g.End-g.Start), PictureName(g.Picture))
	}
	if len(gaps) == 0 {
		l.add("✓", "画面没有空档")
	}
	return nil
}

// PictureName 是图片的文件名，path 为空表示黑场。
func PictureName(path string) string {
	if path == "" {
		return lang.T("黑场")
	}
	return filepath.Base(path)
}

func (l *list) sound(ctx context.Context, p *project.Project) error {
	tracks, export := p.Tracks(), &p.Export
	used := []string{p.Sound()}
	if !p.SoundOnly() {
		used = append(used, export.Attach...)
	}
	mics, clean := slices.ContainsFunc(tracks, project.IsMic), true
	for _, track := range tracks {
		name, mic := lang.T(project.TrackNames[track]), project.IsMic(track)
		peak, err := p.PeakAfter(ctx, track)
		if err != nil {
			return err
		}
		if peak > 0.05 && (mic || !mics || slices.Contains(used, track)) && render.Copied(p, track, p.DefaultOutput(), export.Sound, track != p.Sound()) == nil {
			if render.SoundFor(p, track, p.DefaultOutput(), export.Sound, nil, export.Fill).Float() {
				l.add("·", "%s峰值 %s dB，float 会保留，但直接播放会爆", name, project.Signed(peak))
			} else {
				clean = false
				l.add("!", "%s导出会削顶（峰值 %s dB）", name, project.Signed(peak))
			}
		}
		if !mic && mics {
			continue
		}
		s, err := p.Summary(ctx, track)
		if err != nil {
			return err
		}
		if spots := s.Spots(); len(spots) > 0 && !p.Levels[track].Declip {
			l.add("·", "%s录音本身有 %d 处爆音", name, len(spots))
		}
		if _, missing := render.Pieces(p, track); mic {
			missing = slices.DeleteFunc(missing, func(s project.Span) bool { return s.End-s.Start < 0.5 })
			seconds := 0.0
			for _, m := range missing {
				seconds += m.End - m.Start
			}
			if len(missing) > 0 {
				l.add("·", "%s有 %d 处共 %s 没有录音", name, len(missing), render.Clock(seconds))
			}
		}
		if slices.ContainsFunc(p.Clips(track), func(c *project.Clip) bool { return c.MixedPhase }) {
			l.add("·", "%s与原声只有部分频段反相，不适合混在一起", name)
		}
	}
	if len(tracks) > 0 && clean {
		l.add("✓", "导出不会削顶")
	}
	return nil
}
