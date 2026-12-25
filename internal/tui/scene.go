package tui

import (
	"fmt"
	"path/filepath"
	"slices"
	"strings"

	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
)

// scenes 和 visuals 在测量时已经查过关键帧，这里都是现成的；查不到时当作没有。
func (m *model) scenes() []project.Scene {
	scenes, _ := m.p.Scenes(background)
	return scenes
}

func (m *model) visuals() []project.Visual {
	visuals, _ := m.p.Visuals(background)
	return visuals
}

// gap 是光标所在的空档（没有视频时是第几张画面），从 1 开始；不在空档里为 0。
func (m *model) gap() int {
	end := m.p.End()
	return 1 + slices.IndexFunc(m.visuals(), func(v project.Visual) bool {
		return v.Start <= m.cursor && m.cursor < v.End || m.cursor >= v.End && v.End >= end
	})
}

// scene 是光标处的画面；在空档里时为最后一段。
func (m *model) scene() (project.Scene, bool) {
	scenes := m.scenes()
	for _, s := range scenes {
		if s.Start <= m.cursor && m.cursor < s.End {
			return s, true
		}
	}
	if len(scenes) == 0 {
		return project.Scene{}, false
	}
	return scenes[len(scenes)-1], false
}

func pictureName(path string) string {
	if path == "" {
		return lang.T("黑场")
	}
	return filepath.Base(path)
}

// gapName 是“空档”或“画面”：没有视频时，全部画面都可以换。
func (m *model) gapName() string { return pick(m.p.HasVideo(), lang.T("空档"), lang.T("画面")) }

// drawScene 说明光标处的内容，两行。
func (m *model) drawScene(width int) string {
	p, t := m.p, m.theme
	var rows []row
	if gap := m.gap(); gap > 0 {
		v := m.visuals()[gap-1]
		rows = []row{{label: m.gapName(), value: fmt.Sprintf("%d/%d", gap, len(m.visuals())),
			note: brief(v.Start, 0) + "–" + brief(v.End, 0) + " · " + brief(v.End-v.Start, 0)},
			{label: pick(p.HasVideo(), lang.T("填充"), lang.T("内容")), value: pictureName(v.Picture)}}
	} else if s, _ := m.scene(); s.Clip != nil {
		rows = []row{{label: lang.T("片段"), value: s.Clip.Name(), note: brief(s.Start, 0) + "–" + brief(s.End, 0)}}
		if len(p.Lanes()) > 1 {
			var notes []string
			wanted := 1
			if i := p.CutAt(m.cursor); i >= 0 {
				wanted = p.Cuts[i].Video
				notes = append(notes, lang.F("切换点 %s", brief(p.Cuts[i].Start, 3)))
			}
			if s.Video != wanted {
				notes = append(notes, lang.F("%s 无画面", laneName(true, wanted)))
			}
			rows = append(rows, row{label: lang.T("视频源"), value: laneName(true, s.Video), note: strings.Join(notes, " · ")})
		}
	}
	var out []string
	for i, r := range rows {
		last := i == 1
		out = append(out, ansi.Truncate(t.paint("line", "┃ ")+t.paint("bold orchid", pick(last, "> ", "  "))+
			t.paint(pick(last, "text", "secondary"), fit(r.label, labelWidth()+2))+t.paint(pick(last, "mint", "text"), r.value)+
			t.paint("muted", pick(r.note != "", "  "+r.note, "")), width, "…"))
	}
	return strings.Join(out, "\n")
}

// editScene 是回车：编辑光标处的空档、画面或视频源。
func (m *model) editScene() {
	p, gap := m.p, m.gap()
	if gap > 0 {
		picture := m.visuals()[gap-1].Picture
		fill := func(path string) {
			if err := m.setPicture(path, gap); err != nil {
				m.fail(err)
			}
		}
		options := []option{{lang.T("黑场"), "", func() { fill("") }},
			{lang.T("图片…"), pick(picture != "", filepath.Base(picture), ""), func() {
				m.browse(lang.T("选择图片"), pictures, false, m.addFiles)
			}}}
		if !p.HasVideo() {
			options = append(options, option{lang.T("在光标处分段"), "", m.split})
			if gap > 1 {
				options = append(options, option{lang.T("并入上一段"), "", func() {
					p.Pictures = slices.Delete(slices.Clone(p.Pictures), gap-1, gap)
					m.save()
					m.refresh()
				}})
			}
		}
		m.choose(fmt.Sprintf("%s %d", m.gapName(), gap), "", options, pick(picture != "", 1, 0))
		return
	}
	if len(p.Lanes()) < 2 {
		m.say(lang.T("光标处没有可编辑的内容"))
		return
	}
	s, inside := m.scene()
	now := 0
	var options []option
	for i, l := range p.Lanes() {
		here := slices.ContainsFunc(l.Clips, func(c *project.Clip) bool { return c.Position <= m.cursor && m.cursor < c.End() })
		current := inside && s.Video == l.Number
		if current {
			now = i
		}
		options = append(options, option{laneName(true, l.Number), pick(here, "", lang.T("无画面")), func() {
			if !current {
				m.switchTo(l.Number)
			}
		}})
	}
	if p.CutAt(m.cursor) >= 0 {
		options = append(options, option{lang.T("删除切换点"), "", m.unswitch})
	}
	m.choose(lang.T("视频源"), lang.F("从 %s 起", m.stamp(m.cursor)), options, now)
}

// switchTo 从光标处改用第 video 路视频。
func (m *model) switchTo(video int) {
	if !slices.ContainsFunc(m.p.Lanes(), func(l project.Lane) bool { return l.Number == video }) {
		m.fail(media.Errorf("没有%s", laneName(true, video)))
		return
	}
	time, err := m.p.Switch(background, m.cursor, video)
	if err != nil {
		m.fail(err)
		return
	}
	text := lang.F("切换点 %s %s", brief(time, 3), laneName(true, video))
	if moved := time - m.cursor; abs(moved) >= 0.02 {
		text += lang.F(" 对齐到关键帧，偏移 %+.2f 秒", moved)
	}
	m.save()
	m.say(text)
	m.moveCursor(time + 1e-6)
	m.refresh()
}

func (m *model) unswitch() {
	i := m.p.CutAt(m.cursor)
	if i < 0 || len(m.p.Lanes()) < 2 {
		m.say(lang.T("光标处没有切换点"))
		return
	}
	start := m.p.Cuts[i].Start
	m.p.Unswitch(m.cursor)
	m.save()
	m.say(lang.F("已删除切换点 %s", brief(start, 3)))
	m.refresh()
}

// setPicture 让第 gap 个空档或画面显示 path，空为黑场。
func (m *model) setPicture(path string, gap int) (err error) {
	if m.p.HasVideo() {
		err = m.p.SetGap(background, path, gap)
	} else {
		err = m.p.ChangePicture(m.p.Pictures[gap-1].Start, path)
	}
	if err != nil {
		return err
	}
	m.say(fmt.Sprintf("%s %d %s", m.gapName(), gap, pictureName(path)))
	m.save()
	m.refresh()
	return nil
}

// split 在没有视频时，从光标处开始换一张画面，先放黑场。
func (m *model) split() {
	if m.cursor > m.p.End()-0.05 || slices.ContainsFunc(m.p.Pictures, func(x project.Picture) bool { return abs(x.Start-m.cursor) < 0.05 }) {
		m.fail(media.Errorf("光标处已经是分段的边界"))
		return
	}
	if err := m.p.ChangePicture(m.cursor, ""); err != nil {
		m.fail(err)
		return
	}
	m.save()
	m.refresh()
}
