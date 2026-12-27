package tui

import (
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/project"
)

// ---- 选段或段落的列表，跟着光标走；焦点一直在时间线上 ----

// parts 和 edges 与 scenes 一样，查不到关键帧时当作没有。
func (m *model) parts() []project.Part {
	parts, _ := m.p.Parts(background)
	return parts
}

func (m *model) edges() []project.Edge {
	edges, _ := m.p.Edges(background)
	return edges
}

// both 表示选段和段落都有，列表可以切换。
func (m *model) both() bool { return len(m.p.Picks) > 0 && len(m.parts()) > 1 }

// listed 是列表里的内容，picks 或 parts；一段视频、没有选段时没有列表，为空。
func (m *model) listed() string {
	switch {
	case m.both():
		return pick(m.showParts, "parts", "picks")
	case len(m.p.Picks) > 0:
		return "picks"
	case len(m.parts()) > 1:
		return "parts"
	}
	return ""
}

// part 是列表里的一行；tone 是名称的颜色。
type part struct {
	start, length      float64
	number, name, tone string
}

func (m *model) partRows() (out []part) {
	if m.listed() == "picks" {
		for i, k := range m.p.Picks {
			out = append(out, part{k.Start, k.End - k.Start, m.p.PickNumber(i), or(k.Name, lang.T("未命名")), pick(k.Name != "", "text", "muted")})
		}
		return out
	}
	parts, several := m.parts(), len(m.p.Lanes()) > 1
	digits := len(strconv.Itoa(len(parts)))
	for i, x := range parts {
		number := strconv.Itoa(i + 1)
		row := part{x.Start, x.End - x.Start, strings.Repeat(" ", digits-len(number)) + number, pictureName(x.Picture), "muted"}
		if x.Scene != nil {
			row.name, row.tone = pick(several, laneName(true, x.Scene.Video), x.Scene.Clip.Name()), "text"
		}
		out = append(out, row)
	}
	return out
}

// partCount 是列表完整显示要几行；没有可列的为 0。
func (m *model) partCount() int {
	if m.listed() == "" {
		return 0
	}
	return len(m.partRows()) + pick(m.both(), 1, 0)
}

// partTop 是列表的第一行显示第几项：当前项尽量在中间。
func (m *model) partTop(height, count int) int {
	return max(0, min(m.partAt()-height/2, count-height))
}

// partAt 是列表里的第几项：光标所在的，或前面最近的。
func (m *model) partAt() int {
	if e := m.edge(); m.isTuned(e) && (e.Kind == project.EdgePart) == (m.listed() == "parts") {
		return e.Index
	}
	at := -1
	for _, x := range m.partRows() {
		if x.start <= m.cursor+1e-6 {
			at++
		}
	}
	return max(0, at)
}

func (m *model) drawParts(width, height int) string {
	m.partHeight = height
	if m.listed() == "" || height < 1 {
		return ""
	}
	t, rows := m.theme, m.partRows()
	var out []string
	if m.both() {
		tab := func(kind, name string) string {
			return t.paint(pick(m.listed() == kind, "bold lavender on sel", "secondary"), " "+lang.T(name)+" ") + " "
		}
		out = append(out, "  "+tab("picks", "选段")+tab("parts", "段落")+t.paint("secondary", "  v ")+t.paint("muted", lang.T("切换")))
		height--
	}
	names, at := 0, m.partAt()
	for _, x := range rows {
		names = max(names, ansi.StringWidth(x.name))
	}
	names = min(names, max(8, width-30))
	top := m.partTop(height, len(rows))
	for i := top; i < min(len(rows), top+height); i++ {
		x, now := rows[i], i == at
		out = append(out, t.paint("bold orchid", pick(now, "> ", "  "))+t.paint("muted", x.number+"  ")+
			t.paint(pick(now, "mint", x.tone), fit(ansi.Truncate(x.name, names, "…"), names+2))+
			t.paint(pick(now, "text", "secondary"), right(brief(x.start, 0), 8))+t.paint("muted", right(brief(x.length, 0), 9)))
	}
	return strings.Join(out, "\n")
}

func right(text string, width int) string { return strings.Repeat(" ", max(0, width-len(text))) + text }

// clickPart 点列表里的第 line 行。
func (m *model) clickPart(line int) {
	height := m.partHeight
	if m.both() {
		if line == 0 {
			m.swapList()
			return
		}
		line, height = line-1, height-1
	}
	if rows := m.partRows(); line+m.partTop(height, len(rows)) < len(rows) {
		m.setCursor(rows[line+m.partTop(height, len(rows))].start)
	}
}

func (m *model) swapList() {
	if m.page == timePage && m.both() {
		m.showParts = !m.showParts
	}
}

// ---- 边界 ----

// isTuned 表示 e 是刚切换、标记或微调过的边界；播放时光标可能还没到或已经过了它，接着微调的仍是它。
func (m *model) isTuned(e project.Edge) bool {
	return m.tuned != nil && m.tuned.Kind == e.Kind && m.tuned.Index == e.Index
}

// edge 是正在调的边界：刚切换、标记或微调过的，否则是光标处或前面最近的一处。
func (m *model) edge() project.Edge {
	edges := m.edges()
	if len(edges) == 0 {
		return project.Edge{}
	}
	if i := slices.IndexFunc(edges, m.isTuned); i >= 0 {
		before, after := 0.0, math.Inf(1)
		for _, e := range edges {
			if e.Time < edges[i].Time-0.002 {
				before = max(before, e.Time)
			} else if e.Time > edges[i].Time+0.002 {
				after = min(after, e.Time)
			}
		}
		if before <= m.cursor && m.cursor < after {
			return edges[i]
		}
	}
	last := edges[0].Time
	for _, e := range edges {
		if e.Time <= m.cursor+1e-6 {
			last = e.Time
		}
	}
	order := []int{project.EdgeIn, project.EdgeOut, project.EdgePart}
	if m.listed() == "parts" {
		order = []int{project.EdgePart, project.EdgeIn, project.EdgeOut}
	}
	edges = slices.DeleteFunc(edges, func(e project.Edge) bool { return e.Time < last-0.0005 || e.Time > last })
	return slices.MinFunc(edges, func(a, b project.Edge) int { return slices.Index(order, a.Kind) - slices.Index(order, b.Kind) })
}

// onEdge 表示光标停在边界上；播放中光标一直在走，算在刚过去的边界上。
func (m *model) onEdge() bool {
	return m.page == timePage && (m.playing() || abs(m.edge().Time-m.cursor) < 0.002)
}

func (m *model) playing() bool {
	w := m.live.window
	return w != nil && w.Alive() && !w.Paused()
}

// now 是光标处，播放中是正在放的地方。
func (m *model) now() float64 {
	if m.playing() {
		at, _ := m.live.window.Moved()
		return at
	}
	return m.cursor
}

// edgeName 是边界的名称和说明。
func (m *model) edgeName(e project.Edge) (name, note string) {
	p := m.p
	if e.Kind != project.EdgePart {
		name = lang.T(pick(e.Kind == project.EdgeIn, "开头", "结尾"))
		if len(p.Picks) > 0 {
			k := p.Picks[e.Index]
			return lang.T("选段") + " " + p.PickNumber(e.Index) + " " + name, dots(k.Name, brief(k.End-k.Start, 0))
		}
		start, end := p.Range()
		if cut := pick(e.Kind == project.EdgeIn, start, p.End()-end); cut > 0.0005 {
			note = lang.F("裁切 %s", brief(cut, 3))
		}
		return name, note
	}
	parts := m.parts()
	x := parts[e.Index]
	if x.Scene == nil {
		return m.gapName(), dots(pictureName(x.Picture), brief(x.End-x.Start, 0))
	}
	s := x.Scene
	if len(p.Lanes()) < 2 {
		return lang.T("素材"), s.Clip.Name()
	}
	note = laneName(true, s.Video)
	if last := parts[e.Index-1].Scene; last != nil {
		note = lang.F("视频 %d → %d", last.Video, s.Video)
	}
	// 切换点挪到关键帧上时，与这一段的开头可能差几秒
	ours := slices.ContainsFunc(p.Cuts, func(c project.Cut) bool {
		return c.Video == s.Video && abs(c.Start-s.Start) < project.Early && c.Start < s.End
	})
	return pick(ours, lang.T("切换点"), lang.T("自动切换")), note + m.lost(s)
}

// lost 在选的那一路这里没有画面、自动换成了别的时，写明。
func (m *model) lost(s *project.Scene) string {
	wanted := 1
	if i := m.p.CutAt(s.Start); i >= 0 {
		wanted = m.p.Cuts[i].Video
	}
	if s.Video == wanted {
		return ""
	}
	return lang.F(" · 视频 %d 无画面", wanted)
}

// where 是光标不在边界上时，它在哪个选段、哪路画面里。
func (m *model) where() string {
	p, name := m.p, ""
	if i := slices.IndexFunc(p.Picks, func(k project.Pick) bool { return k.Start <= m.cursor && m.cursor < k.End }); i >= 0 {
		name = strings.TrimSpace(lang.T("选段") + " " + p.PickNumber(i) + " " + p.Picks[i].Name)
	}
	if s, inside := m.scene(); inside {
		return dots(name, pick(len(p.Lanes()) < 2, s.Clip.Name(), laneName(true, s.Video)+m.lost(&s)))
	}
	picture := ""
	if gap := m.gap(); gap > 0 {
		picture = m.visuals()[gap-1].Picture
	}
	return dots(name, pick(p.HasVideo(), lang.T("空档"), ""), pictureName(picture))
}

// dots 用圆点隔开不为空的几项。
func dots(items ...string) string {
	return strings.Join(slices.DeleteFunc(items, func(x string) bool { return x == "" }), " · ")
}

// drawEdge 是底部一行：光标的时间，和它在哪处边界上、哪段画面里。
func (m *model) drawEdge(width int) string {
	time, name, note := m.cursor, "", m.where()
	if m.onEdge() {
		e := m.edge()
		time = e.Time
		name, note = m.edgeName(e)
		name = "  " + name
	}
	t := m.theme
	return ansi.Truncate(t.paint("text", brief(time, 3))+t.paint("secondary", name)+t.paint("muted", "  "+note), width, "…")
}

// ---- 微调、标记 ----

// tune 在 kind 这种边界改到了 time 以后保存。停着时光标跟过去；播放中不打断，光标不动。
func (m *model) tune(time float64, kind int, message, note string) {
	stepped := m.stepped
	if !m.playing() {
		m.setCursor(time)
	}
	m.stepped, m.tuned = stepped, nil
	for _, e := range m.edges() {
		if m.tuned == nil && e.Kind == kind && abs(e.Time-time) < 0.002 {
			m.tuned = &e
		}
	}
	if message == "" && m.tuned != nil {
		name, _ := m.edgeName(*m.tuned)
		message = name + " " + brief(time, 3)
	}
	m.say(message + note)
	m.save()
}

// nudge 移动光标；在边界上时移动的是边界，连续按合成一步撤销。放大后每次移动得少，最少五分之一。
func (m *model) nudge(seconds float64) {
	seconds *= max(0.2, m.scale())
	if !m.onEdge() {
		m.setCursor(m.cursor + seconds)
		return
	}
	e := m.edge()
	time, err := m.p.MoveEdge(background, e, seconds)
	if err != nil {
		m.fail(err)
		return
	}
	m.stepping = "edge " + strconv.Itoa(e.Kind) + " " + strconv.Itoa(e.Index)
	m.tune(time, e.Kind, "", "")
	m.stepping = ""
}

// trim 从光标处开始，或到光标处结束；在已有的一段之外再标就是新的选段。
func (m *model) trim(kind int) {
	now := m.now()
	var time float64
	var err error
	if kind == project.EdgeIn {
		time, err = m.p.MarkIn(background, now)
	} else {
		time, err = m.p.MarkOut(now)
	}
	if err != nil {
		m.fail(err)
		return
	}
	m.tune(time, kind, "", aligned(time-now))
}

// aligned 说明挪到关键帧上时差了多少。
func aligned(seconds float64) string {
	if abs(seconds) < 0.02 {
		return ""
	}
	return lang.F(" 对齐到关键帧，偏移 %+.2f 秒", seconds)
}

func (m *model) deletePick() {
	i := m.partAt()
	number := m.p.PickNumber(i)
	m.p.Unmark(i)
	m.tuned = nil
	m.say(lang.F("已删除选段 %s", number))
	m.save()
}

func (m *model) editPick() {
	i := m.partAt()
	m.edit(lang.T("选段")+" "+m.p.PickNumber(i), lang.T("名称，用作文件名"), m.p.Picks[i].Name, func(name string) error {
		m.p.Picks[i].Name = strings.Join(strings.Fields(name), " ")
		m.save()
		return nil
	})
}

var numbering = regexp.MustCompile(`^\d+\s*[.、．)）]\s*`)

// namePicks 用粘贴的名单填名称：一行填当前选段，多行从第一段起依次填；去掉行首的编号。
func (m *model) namePicks(text string) {
	var names []string
	for line := range strings.Lines(text) {
		if line = strings.TrimSpace(line); line != "" {
			names = append(names, strings.Join(strings.Fields(numbering.ReplaceAllString(line, "")), " "))
		}
	}
	first, picks := pick(len(names) == 1, m.partAt(), 0), m.p.Picks
	count := min(len(names), len(picks)-first)
	for i := range count {
		picks[first+i].Name = names[i]
	}
	message := lang.F("已填写 %d 个名称", count)
	if len(names) > count {
		message += lang.F("，多出 %d 行", len(names)-count)
	}
	m.say(message)
	m.save()
}
