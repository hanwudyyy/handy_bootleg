// Package tui 是全屏界面：文件、电平、时间线、导出四页。只负责显示和输入，处理都在其他包。
package tui

import (
	"cmp"
	"context"
	"slices"
	"strings"

	"charm.land/bubbles/v2/progress"
	"charm.land/bubbles/v2/spinner"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/desktop"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/settings"
)

const (
	filesPage = iota
	levelPage
	timePage
	exportPage
)

var (
	pages       = []string{"文件", "电平", "时间线", "导出"}
	appearances = []string{"auto", "dark", "light"}
	lookNames   = []string{"跟随系统", "深色", "浅色"}
	languages   = []string{"auto", lang.Chinese, lang.English}
	tongues     = []string{"跟随系统", "中文", "English"}
	background  = context.Background()
)

const keys = `通用
  tab  shift+tab	下一页、上一页，首尾相接
  ↑ ↓	选择，首尾相接
  ← →	更改当前项；时间线和波形上移动光标
  回车	编辑、确定
  0–9	直接输入当前项的数值
  esc	关闭对话框；处理中则取消任务
  空格	文件页：试听对齐，L 原声，R 录音
  	其他页：从光标处播放、暂停
  	播放窗口：a 切换音轨，q 关闭
  ctrl+z	撤销，可连续撤销
  t	外观：跟随系统、深色、浅色
  l	日志
  ctrl+q	退出

文件
  a	添加文件；也可以拖入
  delete	移出工程，不删除文件

电平
  a	当前项设为自动
  n	下一处削波

时间线
  ↑ ↓	上一处、下一处边界
  1–4	从光标处切换到该路视频，播放中也可以
  i  o	从光标处开始、到光标处结束；可标多个选段
  ,  .	光标在边界上时，边界一起移动
  	播放中移动刚过的边界；无重编码按关键帧
  v	列表：选段、段落
  回车	编辑选段名称、空档画面、视频源
  n	下一空档
  delete	删除列表中当前的选段或切换点

电平、时间线
  ,  .	移动 1 秒，加 shift 为 0.2 秒
  ← →	移动 5 秒，加 shift 为 30 秒；放大后减小
  + -	缩放
  g	跳到指定时间
  home  end	开头、结尾

功能键
  F1	按键
  F2  F3	上一页、下一页
  F4	预览
  F5	对齐
  F6	导出
  F7	试听对齐
`

type model struct {
	width, height int
	theme         *theme
	p             *project.Project
	ready         bool   // 全部文件已定位且测量完，后三页可用
	problem       string // 没有 ready 的原因
	page          int
	places        [4]string     // 用键盘离开每一页时焦点在哪里
	focus         string        // 按键作用在哪里
	clip          *project.Clip // 文件页选中的文件
	track         string        // 电平页选中的音轨
	view          [2]float64    // 时间线和波形显示的范围
	cursor        float64
	showParts     bool                // 选段、段落都有时，列表显示段落
	partHeight    int                 // 列表有几行高
	tuned         *project.Edge       // 见 isTuned
	waveforms     map[string]waveform // 时间线上各机位的声音

	output    string // 用户自己填的导出路径
	probing   bool
	videos    map[string]compress.Video // 各编码上一次的参数
	sounds    map[string]compress.Sound
	container string // 只输出音频前的容器
	estimate  string
	outputs   []string

	files, level, options rows
	tracks                segment
	dialogs               []dialog

	message, tone string
	messages      []string
	history       []string // 每次保存的工程内容，最后一个是现在的
	stepping      string   // 正在、上次用 ←→ 调整的是哪一行；连续调整合成一步撤销
	stepped       string

	job       *job
	spinner   spinner.Model
	bar       progress.Model
	quitting  bool
	reporting bool // 测量完成后显示对齐结果
	landing   int  // 测量完成后自动前往的页，-1 为没有
	player    *player
	live      live
	folder    string // 放预览文件的文件夹
	clean     func()

	cmds []tea.Cmd // 这次 Update 要交给 Bubble Tea 执行的
}

func newModel() *model {
	m := &model{p: project.New(""), track: "mic1", view: [2]float64{0, 1}, landing: -1, focus: "files", width: 80, height: 24,
		videos: map[string]compress.Video{}, sounds: map[string]compress.Sound{}, waveforms: map[string]waveform{}}
	m.options.export = true
	m.files.files = true
	m.showAppearance()
	m.refresh()
	for i, x := range m.files.items { // 先停在最近的工程上
		if strings.HasSuffix(x.id, ".toml") {
			m.files.at = i
			break
		}
	}
	return m
}

// Run 打开界面，直到用户退出；返回导出的文件。
func Run() ([]string, error) {
	m := newModel()
	_, err := tea.NewProgram(m).Run()
	m.close()
	return m.outputs, err
}

// close 收拾后台任务、播放窗口和预览文件。
func (m *model) close() {
	if m.job != nil {
		m.job.cancel()
		<-m.job.done
		if m.job.window != nil {
			m.job.window.Close()
		}
	}
	m.stopPlayer()
	m.closeLive()
	if m.clean != nil {
		m.clean()
	}
}

type encodersReady struct{}

func (m *model) Init() tea.Cmd {
	m.probing = true
	return func() tea.Msg {
		compress.WarmUp()
		return encodersReady{}
	}
}

func (m *model) run(cmd tea.Cmd) { m.cmds = append(m.cmds, cmd) }

func (m *model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	top := len(m.dialogs) - 1
	switch msg := msg.(type) {
	case encodersReady:
		m.probing = false
		if m.page == exportPage {
			m.showExport()
		}
	case tea.WindowSizeMsg:
		m.width, m.height = msg.Width, msg.Height
		m.files.follow, m.level.follow, m.options.follow = true, true, true
		m.forward(msg)
	case tea.KeyPressMsg:
		if k := msg.String(); k == "ctrl+q" || k == "ctrl+c" {
			m.quit()
		} else if top >= 0 {
			m.run(m.dialogs[top].update(m, msg))
		} else {
			m.press(halfWidth(k))
			if r := m.list(); len(m.dialogs) == 0 && r != nil && len(k) == 1 && k >= "0" && k <= "9" {
				if x := r.current(); x != nil && x.typed { // 在数值上按数字：打开输入框，替换原来的内容
					m.enter()
					if n := len(m.dialogs); n > 0 {
						m.run(m.dialogs[n-1].update(m, msg))
					}
				}
			}
		}
	case tea.PasteMsg:
		if top >= 0 {
			m.run(m.dialogs[top].update(m, msg))
		} else if paths := parsePaths(msg.Content); len(paths) > 0 {
			m.addFiles(paths)
		} else if m.page == timePage && len(m.p.Picks) > 0 && strings.TrimSpace(msg.Content) != "" {
			m.namePicks(msg.Content)
		}
	case tea.MouseClickMsg:
		if top >= 0 {
			m.run(m.dialogs[top].update(m, msg))
		} else if msg.Button == tea.MouseLeft {
			m.click(msg.X, msg.Y)
		}
	case tea.MouseWheelMsg:
		if top >= 0 {
			m.run(m.dialogs[top].update(m, msg))
		} else {
			m.wheel(msg)
		}
	case finished:
		m.finish(msg)
	case followed:
		m.follow(msg.window)
	case updated:
		m.live.updating = nil
		if msg.err != nil {
			m.fail(msg.err)
		}
	case spinner.TickMsg:
		if m.job != nil {
			m.advance(msg)
		}
		m.forward(msg)
	case progress.FrameMsg:
		var cmd tea.Cmd
		m.bar, cmd = m.bar.Update(msg)
		m.run(cmd)
	default:
		m.forward(msg)
	}
	cmds := m.cmds
	m.cmds = nil
	return m, tea.Batch(cmds...)
}

func (m *model) forward(msg tea.Msg) {
	for _, d := range slices.Clone(m.dialogs) {
		m.run(d.update(m, msg))
	}
}

// ---- 按键 ----

// halfWidth 把中文标点和大写字母当作同一个键。
func halfWidth(k string) string {
	chars := []rune(k)
	if len(chars) != 1 {
		return k
	}
	if half, ok := map[rune]string{'？': "?", '＋': "+", '＝': "=", '－': "-", '、': "/", '，': ",", '。': ".",
		'《': "<", '》': ">"}[chars[0]]; ok {
		return half
	}
	return strings.ToLower(k)
}

func (m *model) press(k string) {
	switch k {
	case "tab", "f3":
		m.turn(1)
	case "shift+tab", "f2":
		m.turn(-1)
	case "f1", "?":
		m.help()
	case "f4":
		m.watch()
	case "f5":
		m.align()
	case "f6":
		m.export()
	case "f7":
		m.check()
	case "ctrl+z":
		m.undo()
	case "space":
		m.listen()
	case "l":
		m.log()
	case "t":
		at := slices.Index(appearances, settings.Appearance()) + 1
		m.setAppearance(appearances[at%len(appearances)])
	case "a":
		m.auto()
	case "esc":
		if m.job != nil {
			m.job.cancel()
		} else {
			m.home()
		}
	case "up":
		m.move(-1)
	case "down":
		m.move(1)
	case "left":
		m.side(-1)
	case "right":
		m.side(1)
	case "enter":
		m.enter()
	case "delete", "backspace":
		if m.page == filesPage {
			m.removeClip()
		} else if m.page == timePage && m.listed() == "picks" {
			m.deletePick()
		} else if m.page == timePage {
			m.unswitch()
		}
	case "1", "2", "3", "4":
		if m.page == timePage {
			m.switchTo(int(k[0] - '0'))
		}
	case "+", "=":
		m.zoom(0.5)
	case "-":
		m.zoom(2)
	case "n":
		m.next()
	case ",", ".", "<", ">":
		if m.page == levelPage || m.page == timePage {
			m.nudge(map[string]float64{",": -1, ".": 1, "<": -0.2, ">": 0.2}[k])
		}
	case "i", "o":
		if m.page == timePage {
			m.trim(pick(k == "i", project.EdgeIn, project.EdgeOut))
		}
	case "v":
		m.swapList()
	case "g":
		m.jump()
	case "shift+left":
		m.slide(-30)
	case "shift+right":
		m.slide(30)
	case "home", "end":
		if r := m.list(); r != nil {
			r.edge(k == "end")
			m.selected()
		} else {
			m.slide(pick(k == "end", 1e6, -1e6))
		}
	}
}

// chain 是这一页能停留的地方，从上到下。
func (m *model) chain() []string {
	switch m.page {
	case levelPage:
		return []string{"track", "waves", "level"}
	case timePage:
		return []string{"timeline"}
	case exportPage:
		return append([]string{"options", "export"}, pick(m.canReveal(), []string{"reveal"}, nil)...)
	}
	return append([]string{"files"}, pick(m.canAlign(), []string{"align"}, nil)...)
}

func (m *model) canAlign() bool  { return len(m.p.Files()) > 0 && !m.ready }
func (m *model) canReveal() bool { return desktop.CanReveal && len(m.outputs) > 0 }

// list 是按键正在作用的列表；不在列表上时为空。
func (m *model) list() *rows {
	return map[string]*rows{"files": &m.files, "level": &m.level, "options": &m.options}[m.focus]
}

// move 上下移动；列表到头后，移到上面或下面的控件，首尾相接。时间线上是到上一处或下一处边界。
func (m *model) move(step int) {
	if m.focus == "timeline" {
		m.toEdge(step)
		return
	}
	if r := m.list(); r != nil && r.step(step) {
		m.selected()
		return
	}
	chain := m.chain()
	m.focus = chain[(slices.Index(chain, m.focus)+step+len(chain))%len(chain)]
	if r := m.list(); r != nil {
		r.edge(step < 0)
		m.selected()
	}
}

// side 是 ←→：改当前项，移动光标，或在按钮之间移动。
func (m *model) side(step int) {
	switch m.focus {
	case "track":
		if value := m.tracks.step(step); value != "" {
			m.switched(value)
		}
	case "waves", "timeline":
		m.slide(float64(step) * 5)
	case "export", "reveal":
		if m.canReveal() {
			m.focus = pick(m.focus == "export", "reveal", "export")
		}
	case "files", "level", "options":
		if x := m.list().current(); x != nil && x.change != nil {
			m.stepping = m.focus + " " + x.id
			x.change(step)
			m.stepping = ""
		}
	}
}

func (m *model) enter() {
	switch m.focus {
	case "align":
		m.align()
	case "export":
		m.export()
	case "reveal":
		desktop.Reveal(m.outputs[len(m.outputs)-1])
	case "timeline":
		m.editScene()
	case "files", "level", "options":
		if x := m.list().current(); x != nil && x.enter != nil {
			x.enter()
			if n := len(m.dialogs); n > 0 && x.typed {
				m.dialogs[n-1].(*form).fresh = true
			}
		}
	}
}

// selected 在列表里选中的行变了时调用。
func (m *model) selected() {
	m.stepped = ""
	if x := m.files.current(); m.focus == "files" && x != nil {
		m.clip = nil
		for _, c := range m.p.Files() {
			if c.File == x.id {
				m.clip = c
			}
		}
	}
}

// switched 换音轨。
func (m *model) switched(value string) {
	m.stepped = ""
	m.track = value
	m.showLevel()
}

// ---- 换页 ----

// turn 到下一页或上一页，首尾相接；焦点回到上次离开时的地方。
func (m *model) turn(step int) {
	m.message = ""
	if m.page != exportPage {
		m.places[m.page] = m.focus
	}
	m.goTo((m.page + step + len(pages)) % len(pages))
	if place := m.places[m.page]; slices.Contains(m.chain(), place) {
		m.focus = place
	}
}

func (m *model) goTo(page int) {
	m.stepped = ""
	if page != filesPage && !m.ready {
		m.say(pick(m.job != nil, lang.T("正在处理"), pick(len(m.p.Files()) > 0, lang.T("未对齐"), lang.T("未添加素材"))))
		return
	}
	m.page = page
	m.refresh()
	m.home()
	if page == exportPage {
		m.options.edge(false)
	}
}

// home 回到这一页的主要部分。
func (m *model) home() {
	m.focus = []string{pick(m.canAlign() && m.problem == "", "align", "files"), "level", "timeline", "options"}[m.page]
}

// ---- 鼠标 ----

func (m *model) under(x, y int) (id string, dx, dy int) {
	hit := lipgloss.NewCompositor(m.layers()...).Hit(x, y)
	return hit.ID(), x - hit.Bounds().Min.X, y - hit.Bounds().Min.Y
}

func (m *model) click(x, y int) {
	id, dx, dy := m.under(x, y)
	before := m.focus
	if slices.Contains(m.chain(), id) {
		m.focus = id
	}
	switch id {
	case "align", "export", "reveal":
		m.enter()
	case "track":
		if value := m.tracks.under(dx); value != "" {
			m.switched(value)
		}
	case "waves", "timeline":
		margin := pick(id == "waves", waveMargin, lineMargin)
		if dx >= margin {
			m.moveCursor(m.view[0] + (float64(dx-margin)+0.5)*m.cellTime(margin))
		}
	case "parts":
		m.clickPart(dy)
	case "files", "level", "options":
		r := m.list()
		line := dy + r.view.YOffset()
		if line >= len(r.owner) || r.owner[line] < 0 || !r.items[r.owner[line]].usable() {
			return
		}
		if r.owner[line] == r.at && before == id { // 第一下只是选中，再点才编辑
			m.enter()
			return
		}
		r.at, r.follow = r.owner[line], true
		m.selected()
	default:
		if i := slices.Index(pages, id); i >= 0 {
			m.goTo(i)
		}
	}
}

func (m *model) wheel(msg tea.MouseWheelMsg) {
	id, _, _ := m.under(msg.X, msg.Y)
	if r := map[string]*rows{"files": &m.files, "level": &m.level, "options": &m.options}[id]; r != nil {
		if msg.Button == tea.MouseWheelUp {
			r.view.ScrollUp(3)
		} else if msg.Button == tea.MouseWheelDown {
			r.view.ScrollDown(3)
		}
	}
}

// ---- 显示 ----

const margin = 2 // 左右留白

func (m *model) inner() int { return max(20, m.width-2*margin) }

func (m *model) View() tea.View {
	canvas := lipgloss.NewCanvas(m.width, m.height)
	canvas.Compose(lipgloss.NewCompositor(m.layers()...))
	m.theme.finish(canvas, len(m.dialogs) > 0)
	if n := len(m.dialogs); n > 0 {
		box := m.dialogs[n-1].view(m)
		canvas.Compose(lipgloss.NewCompositor(lipgloss.NewLayer(box).
			X(max(0, (m.width-lipgloss.Width(box))/2)).Y(max(0, (m.height-lipgloss.Height(box))/2))))
		m.theme.finish(canvas, false)
	}
	v := tea.NewView(canvas.Render())
	v.AltScreen, v.MouseMode, v.WindowTitle = true, tea.MouseModeCellMotion, "handy_bootleg"
	return v
}

// layers 是页面的各个部分和位置；鼠标点在哪里也由它判断。
func (m *model) layers() (out []*lipgloss.Layer) {
	t, width := m.theme, m.inner()
	add := func(id, text string, x, y int) {
		out = append(out, lipgloss.NewLayer(text).ID(id).X(margin+x).Y(y))
	}
	name := t.paint("bold ink on lavender", " handy_bootleg ")
	add("", name, 0, 1)
	x, rule := lipgloss.Width(name)+1, ""
	for i, p := range pages {
		title := lang.T(p)
		style, w := pick(i != filesPage && !m.ready, "muted", "secondary"), lipgloss.Width(title)+2
		if i == m.page {
			style = "bold lavender"
			rule = t.paint("line", strings.Repeat("─", x)) + t.paint("lavender", strings.Repeat("━", w)) +
				t.paint("line", strings.Repeat("─", max(0, width-x-w)))
		}
		add(p, t.paint(style, " "+title+" "), x, 1)
		x += w
	}
	if m.p.Path != "" {
		where := stem(m.p.Path)
		if m.ready {
			where += " · " + brief(m.p.End(), 0)
		}
		where = ansi.Truncate(where, max(0, width-x-1), "…")
		add("", t.paint("muted", where), width-lipgloss.Width(where), 1)
	}
	add("", rule, 0, 2)

	top, height := 3, max(1, m.height-6) // 页面从哪一行开始，有几行
	buttons := func(y int, note string, names ...string) {
		x := 0
		for i := 0; i < len(names); i += 2 {
			style := pick(m.focus == names[i], t.form.Focused.FocusedButton, t.form.Focused.BlurredButton)
			button := style.Render(names[i+1])
			add(names[i], button, x, y)
			x += lipgloss.Width(button) + 1
		}
		add("", ansi.Truncate(note, max(0, width-x), "…"), x, y)
	}
	switch m.page {
	case filesPage:
		if m.canAlign() {
			height -= 2
			note := t.paint("coral", m.problem)
			if m.problem == "" {
				n := 0
				for _, c := range m.p.Files() {
					n += pick(c.Placed, 0, 1)
				}
				note = t.paint("secondary", lang.F("%d 个文件未对齐", n))
			}
			buttons(top+height+1, note, "align", lang.T("对齐"))
		}
		add("files", m.files.draw(t, m.focus == "files", width, height), 0, top)
	case levelPage:
		rows := min(m.level.height(), max(1, height-7))
		add("track", m.tracks.draw(t, m.focus == "track", width, m.stamp(m.cursor)), 0, top)
		add("waves", m.drawWaves(height-rows-3), 0, top+2)
		add("level", m.level.draw(t, m.focus == "level", width, rows), 0, top+height-rows)
	case timePage:
		lines := m.drawTimeline(height - 1)
		used := lipgloss.Height(lines)
		add("timeline", lines, 0, top)
		add("parts", m.drawParts(width, height-1-used), 0, top+used)
		add("", m.drawEdge(width), 0, top+height-1)
	case exportPage:
		m.options.compact = m.height < 26
		add("options", m.options.draw(t, m.focus == "options", width, height-2), 0, top)
		names := []string{"export", lang.T("导出")}
		if m.canReveal() {
			names = append(names, "reveal", lang.T(desktop.RevealLabel))
		}
		buttons(top+height-1, m.estimate, names...)
	}
	add("", m.status(width), 0, m.height-2)
	add("", m.hints(width, m.available()...), 0, m.height-1)
	return out
}

// status 平时是最近一条消息，处理时是进度条。
func (m *model) status(width int) string {
	if m.job != nil {
		label := m.spinner.View() + " " + m.theme.paint("text", m.job.title()) + "  "
		m.bar.SetWidth(max(10, width-lipgloss.Width(label)))
		return ansi.Truncate(label+m.bar.View(), width, "…")
	}
	if m.message == "" {
		return ""
	}
	glyph, line := glyphs[m.tone], strings.Join(strings.Fields(strings.SplitN(m.message, "\n", 2)[0]), " ")
	if glyph != "" {
		glyph += " "
	}
	return ansi.Truncate(m.theme.paint(m.tone, glyph)+m.theme.paint(pick(m.tone == "mint", "text", m.tone), line), width, "…")
}

// available 是现在能用的几个键。
func (m *model) available() []string {
	more := []string{"?", lang.T("按键")}
	listen := []string{lang.T("空格"), pick(m.page == filesPage || m.page == levelPage, lang.T("试听"), lang.T("预览"))}
	turn := []string{"tab", lang.T("换页")}
	var pairs []string
	r := m.list()
	typed := r != nil && r.current() != nil && r.current().typed
	switch {
	case m.job != nil:
		return append([]string{"esc", lang.T("取消任务")}, more...)
	case m.page == filesPage && len(m.p.Files()) == 0:
		return append([]string{"↑↓", lang.T("选择"), lang.T("回车"), lang.T("打开"), "a", lang.T("添加文件"), "ctrl+q", lang.T("退出")}, more...)
	case m.page == filesPage:
		pairs = []string{"↑↓", lang.T("选择"), lang.T("回车"), pick(m.focus == "align", lang.T("对齐"), lang.T("编辑")), "a", lang.T("添加")}
		if !m.ready {
			return append(pairs, more...)
		}
	case m.page == timePage:
		pairs = []string{"←→", lang.T("移动")}
		if len(m.p.Lanes()) > 1 {
			pairs = []string{"1–4", lang.T("切换")}
		}
		pairs = append(pairs, "↑↓", lang.T("边界"), ",.", lang.T("微调"), "io", pick(len(m.p.Picks) > 0, lang.T("标记"), lang.T("裁切")))
		switch {
		case m.listed() == "picks":
			pairs = append(pairs, lang.T("回车"), lang.T("名称"))
		case m.gap() > 0:
			pairs = append(pairs, lang.T("回车"), lang.T("编辑"))
		default:
			pairs = append(pairs, "+-", lang.T("缩放"))
		}
		return slices.Concat(pairs, []string{lang.T("空格"), lang.T("播放")}, more)
	case m.focus == "waves":
		pairs = []string{"←→", lang.T("移动"), "+-", lang.T("缩放"), "n", lang.T("下一处削波")}
	case m.page == levelPage:
		pairs = []string{"↑↓", lang.T("选择"), "←→", lang.T("调整")}
		if typed {
			pairs = append(pairs, "0–9", lang.T("输入"))
		}
		pairs = append(pairs, "a", lang.T("自动"))
	case m.focus == "export":
		pairs = []string{"↑↓", lang.T("选择"), lang.T("回车"), lang.T("导出")}
	case m.focus == "reveal":
		pairs = []string{"↑↓", lang.T("选择"), lang.T("回车"), lang.T(desktop.RevealLabel)}
	default:
		pairs = []string{"↑↓", lang.T("选择"), "←→", lang.T("更改"), pick(typed, "0–9", lang.T("回车")), pick(typed, lang.T("输入"), lang.T("编辑"))}
	}
	return slices.Concat(pairs, listen, turn, more)
}

func (m *model) write(text, tone string) {
	m.messages = append(m.messages, text)
	m.message, m.tone = text, tone
}

func (m *model) say(text string)  { m.write(text, "secondary") }
func (m *model) done(text string) { m.write(text, "mint") }
func (m *model) fail(err error)   { m.write(err.Error(), "coral") }

func (m *model) busy() bool {
	if m.job != nil {
		m.say(lang.T("正在处理"))
	}
	return m.job != nil
}

// refresh 按工程现在的内容更新各页。
func (m *model) refresh() {
	m.showFiles()
	if m.ready {
		m.showLevel()
		m.showExport()
	}
	if !slices.Contains(m.chain(), m.focus) {
		m.home()
	}
}

func (m *model) showAppearance() {
	name := settings.Appearance()
	if name == "auto" {
		name = pick(desktop.Dark(), "dark", "light")
	}
	m.theme = newTheme(name)
	m.spinner = spinner.New(spinner.WithSpinner(spinner.MiniDot), spinner.WithStyle(m.theme.style("orchid")))
	m.newBar()
}

func (m *model) newBar() {
	m.bar = progress.New(progress.WithColors(m.theme.colors["lavender"], m.theme.colors["orchid"]),
		progress.WithFillCharacters('━', '─'), progress.WithScaled(true))
	m.bar.EmptyColor, m.bar.PercentageStyle = m.theme.colors["line"], m.theme.style("secondary")
}

func (m *model) setAppearance(name string) {
	settings.SetAppearance(name)
	m.showAppearance()
	m.refresh()
	m.say(lang.F("外观 %s", lang.T(lookNames[slices.Index(appearances, name)])))
}

// setLanguage 换界面的语言；已经写出的消息不变。
func (m *model) setLanguage(name string) {
	settings.SetLanguage(name)
	lang.Use(name)
	m.showAppearance() // 样式里也有文字
	m.refresh()
	m.say(lang.F("语言 %s", lang.T(tongues[slices.Index(languages, name)])))
}

func (m *model) quit() {
	if m.job != nil { // 等半成品清理完再退出
		m.quitting = true
		m.job.cancel()
		return
	}
	m.run(tea.Quit)
}

// ---- 光标与缩放 ----

const narrowest = 10.0 // 秒；放大到这么窄为止

func (m *model) cellTime(margin int) float64 {
	return (m.view[1] - m.view[0]) / float64(m.columns(margin))
}

// stamp 是光标处的时间；放大后多显示一位小数。
func (m *model) stamp(time float64) string { return brief(time, pick(m.view[1]-m.view[0] < 100, 1, 0)) }

// scale 在放大到一格不足 5 秒时小于 1，各档按比例缩小：左右键一次正好一格。
func (m *model) scale() float64 {
	return min(1, m.cellTime(pick(m.page == levelPage, waveMargin, lineMargin))/5)
}

func (m *model) slide(seconds float64) {
	if m.focus == "waves" && len(m.p.Tracks()) > 0 || m.focus == "timeline" {
		m.setCursor(m.cursor + seconds*m.scale())
	}
}

// moveCursor 移动光标。时间线上，半格以内有空档、又没有正好落在空档里时，落到那个空档的开头：
// 短空档占不满一格，停在它那一格上也要能选中。
func (m *model) moveCursor(to float64) {
	m.cursor = min(max(0, to), m.p.End())
	if reach := m.cellTime(lineMargin) / 2; m.focus == "timeline" && m.gap() == 0 {
		near := -1.0
		for _, v := range m.visuals() {
			if v.Start < m.cursor+reach && v.End > m.cursor-reach && (near < 0 || abs(v.Start-m.cursor) < abs(near-m.cursor)) {
				near = v.Start
			}
		}
		if near >= 0 {
			m.cursor = near
		}
	}
	m.setCursor(m.cursor)
}

// setCursor 把光标放在 to 处，播放窗口也跳过去。
func (m *model) setCursor(to float64) {
	m.tuned, m.stepped = nil, ""
	m.showCursor(to)
	if m.live.window != nil {
		m.live.window.Seek(max(0, min(m.cursor, m.p.End()-0.1)))
	}
}

// showCursor 移动光标；不在画面里时画面跟着移动。
func (m *model) showCursor(to float64) {
	end := m.p.End()
	m.cursor = min(max(0, to), end)
	if a, width := m.view[0], m.view[1]-m.view[0]; m.cursor < a || m.cursor > m.view[1] {
		a = min(max(0, m.cursor-width/2), end-width)
		m.view = [2]float64{a, a + width}
	}
}

// toEdge 跳到上一处或下一处边界：各段和选段的开头、结尾。
func (m *model) toEdge(step int) {
	edges := slices.DeleteFunc(m.edges(), func(e project.Edge) bool { return (e.Time-m.cursor)*float64(step) <= 0.001 })
	if len(edges) > 0 {
		m.setCursor(slices.MinFunc(edges, func(a, b project.Edge) int { return cmp.Compare(abs(a.Time-m.cursor), abs(b.Time-m.cursor)) }).Time)
	}
}

// jump 填写时间，光标跳过去。
func (m *model) jump() {
	if m.page != levelPage && m.page != timePage {
		return
	}
	m.edit(lang.T("跳到"), lang.T("时间，如 42:10 或 1:02:03.5"), "", func(text string) error {
		to, err := project.ParseTime(strings.ReplaceAll(text, string('：'), ":"))
		if err == nil {
			m.setCursor(to)
		}
		return err
	})
}

func (m *model) zoom(factor float64) {
	if m.page != levelPage && m.page != timePage {
		return
	}
	end, a, width := m.p.End(), m.view[0], m.view[1]-m.view[0]
	now := min(end, max(min(narrowest, end), width*factor))
	a = min(max(0, m.cursor-(m.cursor-a)/width*now), end-now) // 光标在屏幕上的位置不变
	m.view = [2]float64{a, a + now}
}

// next 跳到下一个空档（没有视频时是下一张画面）或下一处削波，到头后从第一个开始。
func (m *model) next() {
	switch m.page {
	case levelPage:
		if !contains(m.p.Tracks(), m.track) {
			return
		}
		s, err := m.p.Summary(background, m.track)
		if err != nil {
			m.fail(err)
			return
		}
		if spots := s.Spots(); len(spots) > 0 {
			to := spots[0]
			for _, t := range spots {
				if t > m.cursor+m.cellTime(waveMargin)/2 {
					to = t
					break
				}
			}
			m.moveCursor(to)
		}
	case timePage:
		gaps := m.visuals()
		if len(gaps) == 0 {
			return
		}
		at := m.gap() % len(gaps)
		if m.gap() == 0 {
			at = max(0, slices.IndexFunc(gaps, func(v project.Visual) bool { return v.Start > m.cursor }))
		}
		m.moveCursor(gaps[at].Start)
	}
}

func abs(x float64) float64 { return max(x, -x) }

const errBusy = lang.Error("正在处理")
