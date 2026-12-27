package tui

import (
	"os"
	"path/filepath"
	"slices"
	"strings"

	"charm.land/bubbles/v2/filepicker"
	"charm.land/bubbles/v2/key"
	"charm.land/bubbles/v2/viewport"
	tea "charm.land/bubbletea/v2"
	"charm.land/huh/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/findings"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/settings"
)

// dialog 是盖在页面上的对话框。
type dialog interface {
	update(m *model, msg tea.Msg) tea.Cmd
	view(m *model) string
}

func (m *model) push(d dialog) { m.dialogs = append(m.dialogs, d) }

func (m *model) remove(d dialog) {
	m.dialogs = slices.DeleteFunc(m.dialogs, func(x dialog) bool { return x == d })
}

// room 是对话框里能用的宽度和高度。
func (m *model) room(width int) (int, int) {
	return min(width, m.width-8), max(3, m.height*85/100-4)
}

func (m *model) frame(content string, width int) string {
	return lipgloss.NewStyle().Border(lipgloss.RoundedBorder()).BorderForeground(m.theme.colors["line"]).
		Padding(1, 2).Width(width + 6).Render(content)
}

// hints 是一行按键说明，键和作用交替给出。
func (m *model) hints(width int, pairs ...string) string {
	var bindings []key.Binding
	for i := 0; i < len(pairs); i += 2 {
		bindings = append(bindings, key.NewBinding(key.WithKeys(pairs[i]), key.WithHelp(pairs[i], pairs[i+1])))
	}
	return m.theme.help(width).ShortHelpView(bindings)
}

// ---- 表单：确认、选择、填写 ----

type form struct {
	*huh.Form
	done    func()
	applied *bool // 填写的内容已经生效
	fresh   bool  // 还没有按过键：原来的数值是选中的，键入就替换
	hints   []string
	width   int
}

func (m *model) ask(width int, field huh.Field, done func(), hints ...string) *form {
	keys := huh.NewDefaultKeyMap()
	keys.Select.Filter.SetEnabled(false)
	keys.MultiSelect.Filter.SetEnabled(false)
	for _, next := range []*key.Binding{&keys.Input.Next, &keys.Select.Next, &keys.MultiSelect.Next, &keys.Confirm.Next} {
		next.SetKeys("enter") // tab 只移动，不确定
	}
	keys.Confirm.Toggle.SetKeys("left", "right", "tab")
	inner, _ := m.room(width)
	f := &form{done: done, applied: new(bool), hints: append(hints, "esc", lang.T("取消")), width: inner}
	f.Form = huh.NewForm(huh.NewGroup(field)).WithKeyMap(keys).WithShowHelp(false).WithWidth(inner).
		WithTheme(huh.ThemeFunc(func(bool) *huh.Styles {
			if !f.fresh {
				return m.theme.form
			}
			styles := *m.theme.form
			styles.Focused.TextInput.Text = m.theme.style("text on sel")
			return &styles
		}))
	m.push(f)
	m.run(f.Init())
	m.run(f.update(m, tea.WindowSizeMsg{Width: m.width})) // 折行以后才知道有多高
	return f
}

func (f *form) update(m *model, msg tea.Msg) tea.Cmd {
	if k, ok := msg.(tea.KeyPressMsg); ok && (k.String() == "esc" || k.String() == "ctrl+z") {
		m.remove(f)
		return nil
	}
	if size, ok := msg.(tea.WindowSizeMsg); ok {
		_, size.Height = m.room(0)
		msg = size
	}
	paste, pasted := msg.(tea.PasteMsg)
	fresh := f.fresh
	if pasted && fresh {
		f.fresh = false
		f.clear()
	}
	if pasted && (!fresh || filepath.Separator == '\\') { // 拖入的文件或文件夹替换原来的路径
		if path := expand(strings.Join(splitShell(paste.Content), " ")); path != "" {
			if _, err := os.Stat(path); err == nil {
				f.clear()
				msg = tea.PasteMsg{Content: path}
			}
		}
	}
	if k, ok := msg.(tea.KeyPressMsg); ok && f.fresh {
		if k.String() == "tab" || k.String() == "shift+tab" {
			return nil
		}
		f.fresh = false
		if k.Text != "" || k.String() == "backspace" {
			f.clear()
		}
	}
	next, cmd := f.Form.Update(msg)
	f.Form = next.(*huh.Form)
	if *f.applied { // 生效时可能打开了别的对话框，表单自己余下的消息不能发给它们
		m.remove(f)
		return nil
	}
	if f.State == huh.StateCompleted {
		m.remove(f)
		f.done()
	}
	return cmd
}

// clear 清空输入框。
func (f *form) clear() {
	f.Form.Update(tea.KeyPressMsg{Code: 'e', Mod: tea.ModCtrl})
	f.Form.Update(tea.KeyPressMsg{Code: 'u', Mod: tea.ModCtrl})
}

func (f *form) view(m *model) string {
	return m.frame(f.View()+"\n\n"+m.hints(f.width, f.hints...), f.width)
}

func (m *model) confirm(title, detail, yes string, then func()) {
	sure := false
	m.ask(64, huh.NewConfirm().Title(title).Description(detail).Affirmative(yes).Negative(lang.T("取消")).Value(&sure).
		WithButtonAlignment(lipgloss.Left), func() {
		if sure {
			then()
		}
	}, "←→", lang.T("选择"), lang.T("回车"), lang.T("确定"))
}

// option 是菜单里的一项。
type option struct {
	name, note string
	run        func()
}

func (m *model) choose(title, help string, options []option, now int) {
	width := 0
	for _, o := range options {
		width = max(width, ansi.StringWidth(o.name))
	}
	var items []huh.Option[int]
	for i, o := range options {
		items = append(items, huh.NewOption(strings.TrimRight(fit(o.name, width+3)+o.note, " "), i))
	}
	m.ask(44, huh.NewSelect[int]().Title(title).Description(help).Options(items...).Value(&now), func() { options[now].run() },
		"↑↓", lang.T("选择"), lang.T("回车"), lang.T("确定"))
}

func (m *model) chooseSeveral(title string, values, names, chosen []string, apply func([]string)) {
	var items []huh.Option[string]
	for i, v := range values {
		items = append(items, huh.NewOption(names[i], v))
	}
	m.ask(44, huh.NewMultiSelect[string]().Title(title).Options(items...).Value(&chosen), func() {
		apply(slices.DeleteFunc(slices.Clone(values), func(v string) bool { return !slices.Contains(chosen, v) }))
	}, lang.T("空格"), lang.T("勾选"), lang.T("回车"), lang.T("确定"))
}

// edit 填写一项；内容无效时留在输入框里，下面写明原因。
func (m *model) edit(title, help, text string, apply func(string) error) {
	value, applied := text, new(bool)
	input := huh.NewInput().Title(title).Description(help).Value(&value).Validate(func(now string) error {
		if now = strings.TrimSpace(now); !*applied && now != text {
			if err := apply(now); err != nil {
				return err
			}
		}
		*applied = true
		return nil
	})
	m.ask(64, input, nil, lang.T("回车"), lang.T("确定")).applied = applied
}

// askPlace 问新工程放在哪里并记住，再做 then。
func (m *model) askPlace(footage string, then func()) {
	suggested := settings.Suggested(footage)
	if folder := settings.Folder(); folder != nil && *folder != "" {
		suggested = *folder
	}
	use := func(folder string) {
		settings.SetFolder(&folder)
		then()
	}
	m.choose(lang.T("工程目录"), lang.T("工程和导出文件的默认位置，素材文件夹只读取、不写入。"), []option{
		{short(expand(suggested)), "", func() { use(absolute(suggested)) }},
		{lang.T("素材所在目录"), "", func() { use("") }},
		{lang.T("其他目录…"), "", func() {
			m.edit(lang.T("工程目录"), "", suggested, func(text string) error {
				if text == "" {
					return media.Errorf("路径为空")
				}
				use(absolute(text))
				return nil
			})
		}},
	}, 0)
}

func absolute(path string) string {
	path, _ = filepath.Abs(expand(path))
	return path
}

// ---- 可以滚动的文字：按键、日志、对齐结果 ----

type page struct {
	title string
	body  viewport.Model
	width int
	tall  bool
	close []string
}

func (m *model) read(title string, lines []string, width int, tall, end bool, close ...string) {
	inner, _ := m.room(width)
	p := &page{title: title, body: viewport.New(), width: inner, tall: tall, close: append(close, "esc")}
	p.body.SetContent(ansi.Wrap(strings.Join(lines, "\n"), inner-2, ""))
	p.size(m)
	if end {
		p.body.GotoBottom()
	}
	m.push(p)
}

func (p *page) size(m *model) {
	_, height := m.room(0)
	p.body.SetWidth(p.width)
	p.body.SetHeight(max(1, height-4))
	if !p.tall {
		p.body.SetHeight(min(p.body.Height(), p.body.TotalLineCount()))
	}
}

func (p *page) update(m *model, msg tea.Msg) (cmd tea.Cmd) {
	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		p.size(m)
	case tea.MouseClickMsg:
		m.remove(p)
	case tea.KeyPressMsg:
		if slices.Contains(p.close, halfWidth(msg.String())) {
			m.remove(p)
			return nil
		}
	}
	p.body, cmd = p.body.Update(msg)
	return cmd
}

func (p *page) view(m *model) string {
	hints := []string{"esc", lang.T("关闭")}
	if p.tall {
		hints = append([]string{"↑↓", lang.T("滚动")}, hints...)
	} else {
		hints = []string{lang.T("回车"), lang.T("关闭")}
	}
	return m.frame(m.theme.paint("bold lavender", p.title)+"\n\n"+scrolled(m.theme, &p.body)+"\n\n"+m.hints(p.width, hints...), p.width)
}

func (m *model) help() {
	var lines []string
	for line := range strings.Lines(lang.T(keys)) {
		line = strings.TrimSuffix(line, "\n")
		name, about, found := strings.Cut(strings.TrimLeft(line, " "), "\t")
		switch {
		case !strings.HasPrefix(line, " "):
			lines = append(lines, m.theme.paint("bold lavender", line))
		case found:
			lines = append(lines, "  "+m.theme.paint("text", fit(name, 18))+m.theme.paint("secondary", about))
		}
	}
	m.read(lang.T("按键"), lines, 64, true, false, "?", "l")
}

func (m *model) log() {
	lines := m.messages
	if len(lines) == 0 {
		lines = []string{lang.T("无记录")}
	}
	m.read(lang.T("日志"), lines, 64, true, true, "?", "l")
}

// report 是对齐结果，只在对齐之后显示一次。
func (m *model) report() {
	if !m.reporting {
		return
	}
	m.reporting = false
	rows, err := findings.Report(background, m.p)
	if err != nil {
		m.fail(err)
		return
	}
	var lines []string
	for _, r := range rows {
		tone := map[string]string{"ok": "mint", "note": "glacier", "warn": "amber", "bad": "coral"}[r.Tone]
		lines = append(lines, m.theme.paint(tone, glyphs[tone]+" ")+m.theme.paint("secondary", fit(digits.ReplaceAllString(r.Name, " $1"), 12))+
			m.theme.paint(pick(r.Tone == "warn" || r.Tone == "bad", tone, "text"), r.Text))
	}
	m.read(lang.T("对齐结果"), lines, 64, false, false, "enter", "space")
}

// ---- 选择文件 ----

type picker struct {
	filepicker.Model
	title  string
	many   bool
	drives []string
	drive  int
	marked []string // 勾选的文件，按勾选的先后
	done   func([]string)
	width  int
}

func (m *model) browse(title string, types []string, many bool, done func([]string)) {
	f := filepicker.New()
	for _, t := range types {
		f.AllowedTypes = append(f.AllowedTypes, t, strings.ToUpper(t))
	}
	f.CurrentDirectory, _ = os.Getwd()
	if m.clip != nil {
		f.CurrentDirectory = filepath.Dir(absolute(m.clip.File))
	}
	f.ShowPermissions, f.AutoHeight, f.Styles = false, false, m.theme.files()
	bind := func(keys ...string) key.Binding { return key.NewBinding(key.WithKeys(keys...)) }
	f.KeyMap = filepicker.KeyMap{GoToTop: bind("home"), GoToLast: bind("end"), Down: bind("down"), Up: bind("up"),
		PageUp: bind("pgup"), PageDown: bind("pgdown"), Back: bind("backspace", "left"), Open: bind("right", "enter"), Select: bind("enter")}
	d := &picker{Model: f, title: title, many: many, done: done}
	d.size(m)
	m.push(d)
	m.run(d.Init())
}

func (d *picker) size(m *model) {
	width, height := m.room(64)
	d.width = width
	d.SetHeight(max(3, height-6))
}

func (d *picker) update(m *model, msg tea.Msg) (cmd tea.Cmd) {
	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		d.size(m)
		return nil
	case tea.PasteMsg:
		if paths := parsePaths(msg.Content); len(paths) > 0 {
			m.remove(d)
			d.done(paths)
		}
		return nil
	case tea.KeyPressMsg:
		k := halfWidth(msg.String())
		if len(d.drives) > 0 && k != "esc" && k != "/" {
			switch k {
			case "up":
				d.drive = max(0, d.drive-1)
			case "down":
				d.drive = min(len(d.drives)-1, d.drive+1)
			case "home":
				d.drive = 0
			case "end":
				d.drive = len(d.drives) - 1
			case "enter", "right":
				d.openDir(m, d.drives[d.drive])
			}
			return nil
		}
		switch k {
		case "backspace", "left":
			if filepath.Dir(d.CurrentDirectory) == d.CurrentDirectory {
				if drives := driveRoots(); len(drives) > 0 {
					d.drives, d.drive = drives, max(0, slices.Index(drives, d.CurrentDirectory))
					return nil
				}
			}
		case "esc":
			m.remove(d)
			return nil
		case "/":
			d.typePath(m)
			return nil
		case "space":
			if path := d.HighlightedPath(); d.many && path != "" {
				if info, err := os.Stat(path); err == nil && !info.IsDir() && d.allowed(path) {
					if i := slices.Index(d.marked, path); i >= 0 {
						d.marked = slices.Delete(d.marked, i, i+1)
					} else {
						d.marked = append(d.marked, path)
					}
					msg = tea.KeyPressMsg{Code: tea.KeyDown}
				}
			}
			d.Model, cmd = d.Model.Update(msg)
			return cmd
		}
	}
	d.Model, cmd = d.Model.Update(msg)
	if ok, path := d.DidSelectFile(msg); ok {
		m.remove(d)
		d.done(pick(len(d.marked) > 0, d.marked, []string{path}))
	}
	return cmd
}

func (d *picker) allowed(path string) bool {
	return slices.ContainsFunc(d.AllowedTypes, func(t string) bool { return strings.HasSuffix(path, t) })
}

// typePath 输入路径：文件直接添加，文件夹则打开。
func (d *picker) typePath(m *model) {
	m.edit(lang.T("路径"), "", "", func(text string) error {
		if paths := parsePaths(text); len(paths) > 0 {
			m.remove(d)
			d.done(paths)
			return nil
		}
		path := absolute(text)
		if info, err := os.Stat(path); err != nil || !info.IsDir() {
			return media.Errorf("路径不存在：%s", text)
		}
		d.openDir(m, path)
		return nil
	})
}

func (d *picker) openDir(m *model, path string) {
	fresh := filepicker.New()
	fresh.CurrentDirectory, fresh.AllowedTypes, fresh.KeyMap, fresh.Styles = path, d.AllowedTypes, d.KeyMap, d.Styles
	fresh.ShowPermissions, fresh.AutoHeight = false, false
	d.Model, d.drives = fresh, nil
	d.size(m)
	m.run(d.Init())
}

func (d *picker) view(m *model) string {
	t := m.theme
	var names []string
	for _, path := range d.marked {
		names = append(names, "✓ "+filepath.Base(path))
	}
	list := strings.Split(strings.TrimSuffix(d.Model.View(), "\n"), "\n")
	dir := short(d.CurrentDirectory)
	if len(d.drives) > 0 {
		dir = ""
		first := max(0, d.drive-d.Height()+1)
		list = slices.Clone(d.drives[first:min(len(d.drives), first+d.Height())])
		list[d.drive-first] = t.paint("mint", "> "+d.drives[d.drive])
	}
	for i := range list {
		list[i] = ansi.Truncate(list[i], d.width, "…")
	}
	hints := []string{lang.T("回车"), pick(d.many, lang.T("添加"), lang.T("选择")), lang.T("退格"), lang.T("上级"), "/", lang.T("路径"), "esc", lang.T("取消")}
	if d.many {
		hints = append([]string{lang.T("空格"), lang.T("勾选")}, hints...)
	}
	return m.frame(strings.Join([]string{
		t.paint("bold lavender", d.title) + "  " + t.paint("muted", tail(dir, d.width-2-ansi.StringWidth(d.title))),
		t.paint("mint", ansi.Truncate(strings.Join(names, "  "), d.width, "…")),
		lipgloss.NewStyle().Height(d.Height()).Render(strings.Join(list, "\n")), "", m.hints(d.width, hints...)}, "\n"), d.width)
}
