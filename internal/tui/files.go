package tui

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"handy_bootleg/internal/desktop"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
	"handy_bootleg/internal/settings"
	"handy_bootleg/internal/temp"
)

var (
	materials = []string{".mkv", ".mp4", ".mov", ".m4v", ".mts", ".m2ts", ".ts", ".avi", ".webm", ".toml",
		".wav", ".flac", ".mp3", ".m4a", ".aac", ".aif", ".aiff", ".ogg", ".opus", ".wma", ".w64"}
	pictures = []string{".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif", ".gif", ".jfif"}
)

// ---- 列表 ----

func (m *model) showFiles() {
	p := m.p
	if len(p.Files()) == 0 {
		m.files.show(m.startRows())
		return
	}
	if !slices.Contains(p.Files(), m.clip) {
		m.clip = nil
	}
	var items []row
	for i, clips := range slices.Concat(p.Videos[:], p.Mics[:]) {
		if len(clips) == 0 {
			continue
		}
		video, name := i < project.Lanes, laneName(i < project.Lanes, i%project.Lanes+1)
		if p.Path == "" {
			name = pick(video, lang.T("视频"), lang.T("录音"))
		}
		items = append(items, row{label: name, tone: pick(video, "lavender", "glacier")})
		clips = slices.Clone(clips)
		slices.SortStableFunc(clips, func(a, b *project.Clip) int {
			if a.Placed != b.Placed {
				return pick(a.Placed, -1, 1)
			}
			return cmp.Compare(a.Position, b.Position)
		})
		for _, c := range clips {
			x := row{id: c.File, label: c.Name(), value: brief(c.Media.Duration, 0), note: clipDetail(c), state: "mint",
				enter: func() { m.fileMenu(c) }}
			switch {
			case !c.Placed && p.Path != "" && m.job == nil:
				x.value, x.tone, x.state = lang.T("未匹配"), "coral", "coral"
			case !c.Placed:
				x.state = "muted"
			case c.Match == project.Named:
				x.state = "amber"
			}
			items = append(items, x)
		}
	}
	m.files.show(items)
	if m.clip != nil {
		m.files.selectID(m.clip.File)
	}
	if x := m.files.current(); x != nil {
		m.clip = p.Files()[slices.IndexFunc(p.Files(), func(c *project.Clip) bool { return c.File == x.id })]
	}
}

// startRows 是还没有素材时的内容：添加、最近的工程、几项设置。
func (m *model) startRows() []row {
	items := []row{{id: "add", label: lang.T("添加文件"), enter: m.addMenu}}
	if recent := settings.Recent(); len(recent) > 0 {
		items = append(items, row{label: lang.T("最近工程")})
		for _, path := range recent {
			when := ""
			if info, err := os.Stat(path); err == nil {
				when = info.ModTime().Format("01-02 15:04")
			}
			items = append(items, row{id: path, label: stem(path), value: when, note: short(filepath.Dir(path)), enter: func() { m.open(path) }})
		}
	}
	place := lang.T("未设定")
	if folder := settings.Folder(); folder != nil {
		place = or(short(*folder), lang.T("素材所在目录"))
	}
	look := choice(m, "appearance", lang.T("外观"), appearances, mapped(lookNames, lang.T), settings.Appearance(), m.setAppearance)
	tongue := choice(m, "language", lang.T("语言"), languages, mapped(tongues, lang.T), settings.Language(), m.setLanguage)
	items = append(items, row{label: lang.T("设置")},
		row{id: "folder", label: lang.T("工程目录"), value: place, enter: func() { m.askPlace("", m.refresh) }}, look, tongue)
	if left := temp.Leftovers(); len(left) > 0 {
		items = append(items, row{id: "leftovers", label: lang.T("残留临时文件"), value: render.ShowSize(float64(temp.Size(left))),
			note: lang.T("上次中断的任务，回车删除"), tone: "amber", enter: func() {
				temp.Clean(temp.Leftovers())
				m.refresh()
				m.done(lang.T("残留临时文件已删除"))
			}})
	}
	return items
}

func clipDetail(c *project.Clip) string {
	var parts []string
	if c.Placed {
		parts = append(parts, lang.F("起始 %s", brief(c.Position, 3)))
	}
	if c.IsVideo() {
		parts = append(parts, videoFormat(c)...)
	} else {
		parts = append(parts, soundFormat(c.Sound())...)
	}
	if c.Placed && c.Match != "" {
		match := c.Matching()
		if strings.Contains(match, "/") { // “高 20/20”
			words := strings.Fields(match)
			match = lang.F("匹配 %s", words[len(words)-1])
		}
		parts = append(parts, match)
	}
	if c.Drift != 0 {
		parts = append(parts, lang.F("漂移 %+.1f ppm", c.Drift*1e6))
	}
	if c.Inverted {
		parts = append(parts, lang.T("反相"))
	}
	return strings.Join(parts, " · ")
}

// ---- 一个文件 ----

func (m *model) fileMenu(c *project.Clip) {
	now, group := 0, pick(c.IsVideo(), m.p.Videos, m.p.Mics)
	var options []option
	if !c.IsVideo() || len(m.p.VideoClips()) > 1 {
		now = slices.IndexFunc(group[:], func(clips []*project.Clip) bool { return slices.Contains(clips, c) })
		for i := range project.Lanes {
			options = append(options, option{laneName(c.IsVideo(), i+1), "", func() {
				if i != now && !m.busy() {
					m.p.Move(c, i)
					m.settle("", "")
				}
			}})
		}
	}
	if m.p.Path != "" {
		at := ""
		if c.Placed {
			at = brief(c.Position, 3)
		}
		options = append(options, option{lang.T("起始位置"), at, func() {
			m.edit(lang.T("起始位置"), c.Name(), at, func(text string) error { return m.place(c, text) })
		}})
	}
	options = append(options, option{lang.T("移出工程"), "", m.removeClip})
	m.choose(c.Name(), "", options, now)
}

func (m *model) place(c *project.Clip, text string) error {
	if m.job != nil {
		return errBusy
	}
	rest, before := strings.CutPrefix(text, "-")
	seconds, err := project.ParseTime(rest)
	if err != nil {
		return err
	}
	c.Place(pick(before, -seconds, seconds))
	m.settle(lang.F("%s 起始 %s", c.Name(), brief(c.Position, 3)), "secondary")
	return nil
}

func (m *model) removeClip() {
	if m.clip == nil || m.busy() {
		return
	}
	m.p.Remove(m.clip)
	m.say(lang.F("已移出 %s", m.clip.Name()))
	m.clip = nil
	m.settle("", "")
	m.home()
}

// ---- 添加和打开 ----

func (m *model) addMenu() { m.browse(lang.T("添加文件"), materials, true, m.addFiles) }

func (m *model) addFiles(paths []string) {
	if m.busy() {
		return
	}
	images, added := 0, 0
	for _, path := range paths {
		images += pick(project.IsImage(path), 1, 0)
	}
	if images > 1 {
		m.fail(media.Errorf("一次只能放一张图片"))
		return
	}
	for _, path := range paths {
		if media.Ext(path) == ".toml" {
			m.open(path)
			return
		}
		if project.IsImage(path) {
			if err := m.addPicture(path); err != nil {
				m.fail(err)
			}
			continue
		}
		c, err := m.p.Add(background, path)
		if err != nil {
			m.fail(err)
			continue
		}
		m.clip = c
		added++
	}
	if added > 0 {
		m.ready, m.problem = false, ""
		m.say(lang.F("已添加 %d 个文件", added))
		m.goTo(filesPage)
	}
}

func (m *model) addPicture(path string) error {
	switch {
	case m.ready && m.page == exportPage && !m.p.HasVideo() && len(m.p.Pictures) == 1:
		return m.setPicture(path, 1)
	case m.ready && m.page == timePage && m.gap() > 0:
		return m.setPicture(path, m.gap())
	}
	return media.Errorf("%s", pick(m.p.HasVideo(), lang.T("图片只能放在时间线的空档"), lang.T("图片只能放在时间线页")))
}

func (m *model) open(path string) {
	p, err := project.Load(background, path)
	if err != nil {
		m.fail(err)
		return
	}
	m.p, m.clip, m.history, m.output = p, nil, nil, ""
	clear(m.videos)
	clear(m.sounds)
	m.container = ""
	settings.Remember(path)
	m.settle(lang.F("已打开 %s", filepath.Base(path)), "secondary")
}

// ---- 对齐 ----

func (m *model) align() {
	if m.job != nil {
		return
	}
	if len(m.p.Files()) == 0 {
		m.say(lang.T("未添加素材"))
		return
	}
	if m.p.Path != "" {
		m.realign(m.p.Path)
		return
	}
	clips := m.p.VideoClips()
	if len(clips) == 0 {
		clips = m.p.MicClips()
	}
	first := project.Resolve(slices.MinFunc(clips, func(a, b *project.Clip) int { return cmp.Compare(a.Name(), b.Name()) }).File)
	if settings.Folder() == nil {
		m.askPlace(first, m.align)
		return
	}
	path, err := newPath(first)
	if err != nil {
		m.fail(err)
	} else if _, err := os.Stat(path); err == nil {
		m.confirm(lang.T("工程文件已存在，是否覆盖？"), short(path), lang.T("覆盖"), func() { m.realign(path) })
	} else {
		m.realign(path)
	}
}

// newPath 是新工程的路径。
func newPath(first string) (string, error) {
	folder := *settings.Folder()
	if folder == "" {
		return strings.TrimSuffix(first, filepath.Ext(first)) + ".toml", nil
	}
	if err := os.MkdirAll(folder, 0o755); err != nil {
		settings.SetFolder(nil)
		if cause := errors.Unwrap(err); cause != nil {
			err = cause
		}
		return "", media.Errorf("工程目录不可用：%s（%v）", folder, err)
	}
	// 相机的文件名常常重复：别的演出用掉的名字要避开，同一个素材的工程才问要不要覆盖
	for n := 1; ; n++ {
		path := filepath.Join(folder, stem(first)+pick(n > 1, fmt.Sprintf(" %d", n), "")+".toml")
		if mine, err := project.Lists(path, first); mine || errors.Is(err, os.ErrNotExist) { // 读不出来的，更不能覆盖
			return path, nil
		}
	}
}

func (m *model) realign(path string) {
	p := m.p.Clone()
	p.Path = path
	m.start(lang.T("对齐"), func(ctx context.Context, j *job) (func(), error) {
		if err := p.Realign(ctx, j.report()); err != nil {
			return nil, err
		}
		return func() {
			settings.Remember(path)
			m.p.Path, m.p.Cuts, m.p.Picks, m.p.Videos, m.p.Mics = path, p.Cuts, p.Picks, p.Videos, p.Mics
			m.clip = nil
			m.reporting = len(p.Files()) > 1
			m.settle(lang.T("对齐完成"), "mint")
			if m.p.CutOnly() {
				m.landing = exportPage
			}
		}, nil
	})
}

// settle 在素材或位置变了之后调用：保存，检查，补上缺的测量，然后开放后三页。
func (m *model) settle(message, tone string) {
	p := m.p
	m.ready, m.landing, m.problem = false, -1, ""
	if p.Path == "" || len(p.Files()) == 0 {
		m.page = filesPage
		m.refresh()
		return
	}
	var missing []*project.Clip
	for _, c := range p.Files() {
		if !c.Placed {
			missing = append(missing, c)
		}
	}
	err := p.Check()
	if len(missing) > 0 {
		m.clip = missing[0]
		err = media.Errorf("%d 个文件未匹配，需指定起始位置或移出工程", len(missing))
	}
	if err != nil {
		m.save()
		m.problem = err.Error()
		m.messages, m.message = append(m.messages, m.problem), ""
		m.goTo(filesPage)
		if len(missing) > 0 {
			m.report()
		}
		return
	}
	copied := p.Clone()
	m.start(lang.T("测量电平"), func(ctx context.Context, j *job) (func(), error) {
		if err := copied.MeasureAll(ctx, j.report()); err != nil {
			return nil, err
		}
		_, err := copied.Scenes(ctx) // 顺便在后台查好关键帧，免得界面停顿
		return func() { m.settled(message, tone) }, err
	})
	m.refresh()
}

func (m *model) settled(message, tone string) {
	if m.p.SoundOnly() && len(m.p.Tracks()) == 0 { // 移出了最后一条录音，只剩无声视频
		m.p.Export.Format = m.container
		m.renameOutput()
	}
	for _, t := range m.p.Tracks() {
		if len(m.p.Levels[t].Auto) > 0 {
			if err := m.p.Adjust(background, t, project.Adjustment{}); err != nil {
				m.fail(err)
			}
		}
	}
	m.save()
	m.view = [2]float64{0, m.p.End()}
	m.cursor = min(m.cursor, m.p.End())
	m.ready = true
	if message != "" {
		m.write(message, tone)
	}
	m.refresh()
	if m.landing >= 0 {
		m.goTo(m.landing)
	}
	m.report()
}

// ---- 保存和撤销 ----

func (m *model) save() {
	text := m.p.Text()
	n := len(m.history)
	merge := n > 1 && m.stepping != "" && m.stepping == m.stepped
	m.stepped = m.stepping
	if n == 0 || m.history[n-1] != text {
		if merge && m.history[n-2] == text { // 连续调整又回到了原值
			m.history = m.history[:n-1]
			m.stepped = ""
		} else {
			if merge {
				n--
			}
			m.history = append(slices.Clone(m.history[max(0, n-99):n]), text)
		}
	}
	if err := m.p.Save(); err != nil {
		m.fail(err)
	}
	m.live.stale = true
}

// undo 回到上一次保存的样子。
func (m *model) undo() {
	if m.busy() {
		return
	}
	past := slices.Clone(m.history)
	if n := len(past); n > 0 && past[n-1] == m.p.Text() {
		past = past[:n-1]
	}
	if len(past) == 0 {
		m.say(lang.T("没有可撤销的操作"))
		return
	}
	last := len(past) - 1
	p, err := project.Parse(background, m.p.Path, past[last], m.p.Files())
	if err != nil {
		m.fail(fmt.Errorf(lang.T("无法撤销：%w"), err))
		return
	}
	m.p, m.clip, m.history, m.stepped = p, nil, past[:last], ""
	m.renameOutput()
	m.say(lang.F("已撤销，还可撤销 %d 步", last))
	m.settle("", "")
}

// auto 是 a：文件页添加文件，电平页把当前项设为自动。
func (m *model) auto() {
	switch {
	case m.page == filesPage:
		m.addMenu()
	case m.page == levelPage && m.level.current() != nil:
		switch m.level.current().id {
		case "gain":
			m.adjust(project.Adjustment{AutoGain: true})
		case "balance":
			m.adjust(project.Adjustment{AutoBalance: true})
		}
	}
}

// exported 记下导出的文件，发出通知。
func (m *model) exported(output string) {
	m.outputs = append(m.outputs, output)
	m.done(lang.F("导出完成 %s", filepath.Base(output)))
	desktop.Notify(lang.F("导出完成：%s", filepath.Base(output)))
	m.showEstimate()
	if m.page == exportPage && m.canReveal() && len(m.dialogs) == 0 {
		m.focus = "reveal"
	}
}
