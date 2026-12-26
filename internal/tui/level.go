package tui

import (
	"context"
	"fmt"
	"regexp"
	"slices"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
)

const notch = 0.5 // dB；←→ 调增益时的一格

func (m *model) showLevel() {
	p, tracks := m.p, m.p.Tracks()
	if !contains(tracks, m.track) {
		m.track = "original"
		for _, t := range slices.Concat(project.Mics, project.Originals) {
			if contains(tracks, t) {
				m.track = t
				break
			}
		}
	}
	m.tracks = segment{tracks, nil, m.track}
	for _, t := range tracks {
		m.tracks.names = append(m.tracks.names, title(t))
	}
	if len(tracks) == 0 {
		m.level.show([]row{{id: "none", label: lang.T("音频"), value: lang.T("无")}})
		return
	}
	s, err := p.Summary(background, m.track)
	if err != nil {
		m.fail(err)
		return
	}
	l := p.Levels[m.track]
	auto := func(item string) string { return pick(contains(l.Auto, item), lang.T("自动"), "") }
	peak, spots := project.DB(max(s.Peaks[0]*l.Gains()[0], s.Peaks[1]*l.Gains()[1])), len(s.Spots())
	repair := choice(m, "declip", lang.T("削波修复"), []bool{false, true}, []string{lang.T("关"), lang.T("开")}, l.Declip, m.setDeclip)
	repair.note, repair.noteTone = lang.T("无削波"), "muted"
	if spots > 0 {
		repair.note, repair.noteTone = lang.F("%d 处削波", spots), "coral"
	}
	m.level.show([]row{
		{id: "gain", label: lang.T("增益"), value: decibels(l.Gain), note: auto("gain"),
			change: func(step int) { m.adjust(project.Adjustment{Gain: new(number.Round(l.Gain+float64(step)*notch, 1))}) },
			enter: func() {
				m.edit(lang.T("增益"), lang.T("单位 dB"), fmt.Sprintf("%.1f", l.Gain+0), func(text string) error {
					gain, err := readNumber(text, "dB")
					if err != nil {
						return err
					}
					return m.tryAdjust(project.Adjustment{Gain: &gain})
				})
			}, typed: true},
		{id: "balance", label: lang.T("声道平衡"), value: "L " + decibels(l.Left) + " / R " + decibels(l.Right), note: auto("balance"),
			change: m.lean, enter: func() {
				m.edit(lang.T("声道平衡"), lang.T("L / R，单位 dB"), fmt.Sprintf("%.1f / %.1f", l.Left+0, l.Right+0), m.setBalance)
			}, typed: true},
		repair,
		{id: "peak", label: lang.T("输出峰值"), value: fullScale(peak), note: lang.F("源 %s", fullScale(project.DB(max(s.Peaks[0], s.Peaks[1])))),
			tone: pick(peak > 0.05, "amber", "mint")},
	})
}

func (m *model) tryAdjust(a project.Adjustment) error {
	if err := m.p.Adjust(background, m.track, a); err != nil {
		return err
	}
	m.save()
	m.refresh()
	return nil
}

func (m *model) adjust(a project.Adjustment) {
	if err := m.tryAdjust(a); err != nil {
		m.fail(err)
	}
}

// lean 是 ←→ 调平衡：往一侧偏，就降低另一侧。
func (m *model) lean(step int) {
	l := m.p.Levels[m.track]
	top, difference := max(l.Left, l.Right), number.Round(l.Right-l.Left+float64(step)*notch, 1)
	m.adjust(project.Adjustment{Left: new(top + min(0, -difference)), Right: new(top + min(0, difference))})
}

var separators = regexp.MustCompile(`[/\s,，]+`)

func (m *model) setBalance(text string) error {
	var values []float64
	for _, part := range separators.Split(text, -1) {
		if part == "" {
			continue
		}
		value, err := readNumber(part, "dB")
		if err != nil {
			return err
		}
		values = append(values, value)
	}
	if len(values) != 2 {
		return media.Errorf("无效数值 '%s'，格式为 L / R，如 0 / -1.5", text)
	}
	return m.tryAdjust(project.Adjustment{Left: &values[0], Right: &values[1]})
}

func (m *model) setDeclip(on bool) {
	if !on {
		m.adjust(project.Adjustment{Declip: &on})
		return
	}
	if m.busy() {
		return
	}
	track, p := m.track, m.p.Clone()
	m.start(lang.T("削波修复"), func(ctx context.Context, j *job) (func(), error) {
		clips := p.Clips(track)
		for i, c := range clips {
			r := project.Report{Log: j.log, Progress: func(f float64) { j.progress((float64(i)+f)/float64(len(clips)), "") }}
			if _, err := p.Measure(ctx, c, true, r); err != nil {
				return nil, err
			}
		}
		return func() {
			if err := m.p.Adjust(background, track, project.Adjustment{Declip: &on}); err != nil {
				m.fail(err)
				return
			}
			m.save()
			m.refresh()
			m.done(lang.F("%s 削波修复完成", title(track)))
		}, nil
	})
}

// choice 是从几项里选一项的参数行：←→ 换，回车打开菜单；导出页以外只有两项时回车直接换。
func choice[T comparable](m *model, id, name string, values []T, names []string, now T, apply func(T)) row {
	at := max(0, slices.Index(values, now))
	x := row{id: id, label: name, value: names[at], first: at == 0, last: at == len(values)-1}
	if len(values) < 2 {
		return x
	}
	x.change = func(step int) {
		if to := at + step; to >= 0 && to < len(values) {
			apply(values[to])
		}
	}
	x.enter = func() {
		if len(values) == 2 && m.page != exportPage {
			apply(values[1-at])
			return
		}
		var options []option
		for i, v := range values {
			options = append(options, option{names[i], "", func() { apply(v) }})
		}
		m.choose(name, "", options, at)
	}
	return x
}
