package tui

import (
	"fmt"
	"path/filepath"
	"slices"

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

// editScene 是回车：列着选段时填名称，否则编辑光标处的空档、画面或视频源。
func (m *model) editScene() {
	if m.listed() == "picks" {
		m.editPick()
		return
	}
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
	now := m.now()
	time, err := m.p.Switch(background, now, video)
	if err != nil {
		m.fail(err)
		return
	}
	m.tune(time, project.EdgePart, lang.F("切换点 %s %s", brief(time, 3), laneName(true, video)), aligned(time-now))
}

func (m *model) unswitch() {
	time := m.cursor
	if e := m.edge(); m.isTuned(e) { // 刚切换过，光标可能还没到
		time = max(time, e.Time)
	}
	i := m.p.CutAt(time)
	if i < 0 || len(m.p.Lanes()) < 2 {
		m.say(lang.T("光标处没有切换点"))
		return
	}
	start := m.p.Cuts[i].Start
	m.p.Unswitch(time)
	m.say(lang.F("已删除切换点 %s", brief(start, 3)))
	m.save()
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
