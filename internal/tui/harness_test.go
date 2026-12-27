package tui

import (
	"fmt"
	"image/color"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/desktop"
	"handy_bootleg/internal/footage"
	"handy_bootleg/internal/settings"
)

// 素材：三段视频 A 0～20、B 30～50、C 50～60 秒，机位 1 是 1a 和削波的 1b，机位 2 是整场的 2。
var (
	videos = []string{"A.mp4", "B.mp4", "C.mp4"}
	mics   = []string{"1a.wav", "1b.wav", "2.wav"}
	studio string
)

func TestMain(m *testing.M) {
	desktop.Open = func(string, ...string) {}
	play = func(command []string) *player { panic("没有换掉播放窗口") }
	studio, _ = os.MkdirTemp("", "studio-*")
	code := m.Run()
	os.RemoveAll(studio)
	os.Exit(code)
}

// files 是一个带空格的文件夹，里面有全部素材；顺便覆盖终端拖入时的转义。
func files(t *testing.T) string {
	t.Helper()
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())
	settings.SetFolder(new(""))
	settings.SetAppearance("dark")
	if _, err := os.Stat(filepath.Join(studio, "poster.png")); err != nil {
		at := func(name string) string { return filepath.Join(studio, name) }
		footage.Video(t, at("A.mp4"), 0, 20, footage.H264)
		footage.Video(t, at("B.mp4"), 30, 20, footage.H264)
		footage.Video(t, at("C.mp4"), 50, 10, footage.H264)
		footage.Video(t, at("P.mp4"), 12, 44, footage.H264)
		footage.WAV(t, at("1a.wav"), footage.Sound(-8, 33), 0.6, "-af", "pan=stereo|c0=c0|c1=0.5*c1")
		footage.WAV(t, at("1b.wav"), footage.Sound(28, 34), 1.5)
		footage.WAV(t, at("2.wav"), footage.Sound(-4, 65), 0.3)
		if out, err := exec.Command("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64", "-frames:v", "1", at("poster.png")).CombinedOutput(); err != nil {
			t.Fatalf("%v %s", err, out)
		}
	}
	d := filepath.Join(t.TempDir(), "my show")
	if err := os.CopyFS(d, os.DirFS(studio)); err != nil {
		t.Fatal(err)
	}
	return d
}

// user 是坐在键盘前的人。
type user struct {
	*testing.T
	*model
	msgs chan tea.Msg
	quit bool
}

func sit(t *testing.T, width, height int) *user {
	t.Helper()
	u := &user{T: t, model: newModel(), msgs: make(chan tea.Msg, 1000)}
	t.Cleanup(u.model.close)
	u.send(tea.WindowSizeMsg{Width: width, Height: height})
	return u
}

func (u *user) send(msg tea.Msg) {
	_, cmd := u.Update(msg)
	u.exec(cmd)
	u.View()
}

// exec 执行命令：马上有结果的当场处理，定时的等它到了再说。
func (u *user) exec(cmd tea.Cmd) {
	if cmd == nil {
		return
	}
	out := make(chan tea.Msg, 1)
	go func() { out <- cmd() }()
	select {
	case msg := <-out:
		u.receive(msg)
	case <-time.After(5 * time.Millisecond):
		go func() { u.msgs <- <-out }()
	}
}

func (u *user) receive(msg tea.Msg) {
	if _, ok := msg.(tea.QuitMsg); ok {
		u.quit = true
		return
	}
	if v := reflect.ValueOf(msg); v.Kind() == reflect.Slice { // tea.Batch 和 tea.Sequence
		for i := range v.Len() {
			if cmd, ok := v.Index(i).Interface().(tea.Cmd); ok {
				u.exec(cmd)
			}
		}
		return
	}
	if msg != nil {
		u.send(msg)
	}
}

// wait 等后台任务做完。
func (u *user) wait() {
	u.Helper()
	u.send(nil) // 测试直接调用的函数也可能留下命令
	for late := time.After(60 * time.Second); u.job != nil; {
		select {
		case msg := <-u.msgs:
			u.receive(msg)
		case <-late:
			u.Fatal("任务没有结束")
		}
	}
}

var special = map[string]rune{"tab": tea.KeyTab, "enter": tea.KeyEnter, "esc": tea.KeyEscape, "up": tea.KeyUp, "down": tea.KeyDown,
	"left": tea.KeyLeft, "right": tea.KeyRight, "home": tea.KeyHome, "end": tea.KeyEnd, "delete": tea.KeyDelete, "backspace": tea.KeyBackspace,
	"f1": tea.KeyF1, "f2": tea.KeyF2, "f3": tea.KeyF3, "f4": tea.KeyF4, "f5": tea.KeyF5, "f6": tea.KeyF6, "f7": tea.KeyF7}

func (u *user) press(keys ...string) {
	u.Helper()
	for _, k := range keys {
		var msg tea.KeyPressMsg
		name := k
		for prefix, mod := range map[string]tea.KeyMod{"shift+": tea.ModShift, "ctrl+": tea.ModCtrl} {
			if rest, ok := strings.CutPrefix(name, prefix); ok {
				name, msg.Mod = rest, mod
			}
		}
		if code, ok := special[name]; ok {
			msg.Code = code
		} else if name == "space" {
			msg.Code, msg.Text = ' ', " "
		} else {
			msg.Code = []rune(name)[0]
			if msg.Mod == 0 {
				msg.Text = name
			}
		}
		if msg.String() != k {
			u.Fatalf("按键 %s 成了 %s", k, msg)
		}
		u.send(msg)
	}
}

func (u *user) drop(folder string, names ...string) {
	var paths []string
	for _, name := range names {
		path := filepath.Join(folder, name)
		if filepath.Separator == '\\' {
			paths = append(paths, `"`+path+`"`)
		} else {
			paths = append(paths, strings.ReplaceAll(path, " ", `\ `))
		}
	}
	u.send(tea.PasteMsg{Content: strings.Join(paths, " ")})
}

// align 添加文件，对齐，关掉对齐结果。
func (u *user) align(folder string, names ...string) {
	u.Helper()
	u.drop(folder, names...)
	u.press("f5")
	u.wait()
	if len(u.dialogs) > 0 {
		u.press("enter")
	}
}

func (u *user) find(id string) *row {
	for _, r := range []*rows{&u.files, &u.level, &u.options} {
		if u.focus == "" || r == u.now() {
			for i := range r.items {
				if r.items[i].id == id {
					return &r.items[i]
				}
			}
		}
	}
	return nil
}

func (u *user) now() *rows { return []*rows{&u.files, &u.level, nil, &u.options}[u.page] }

// reach 用 ↑↓ 走到某一行。
func (u *user) reach(id string) *row {
	u.Helper()
	for range 10 {
		u.press("up")
	}
	u.press("home")
	for range 60 {
		if u.list() == u.now() && u.now().current().id == id {
			return u.now().current()
		}
		u.press("down")
	}
	u.Fatalf("走不到 %s", id)
	return nil
}

// change 用 ←→ 把一行改成要的值。
func (u *user) change(id, value string) {
	u.Helper()
	u.reach(id)
	for _, k := range []string{"left", "right"} {
		for range 12 {
			if u.find(id).value == value {
				return
			}
			if r := u.find(id); k == "left" && r.first || k == "right" && r.last {
				break
			}
			u.press(k)
		}
	}
	u.Fatalf("%s 没有 %s，现在是 %s", id, value, u.find(id).value)
}

// write 在输入框里改成 text，按回车。
func (u *user) write(text string) {
	u.Helper()
	if len(u.dialogs) == 0 {
		u.Fatal("没有输入框")
	}
	u.press("ctrl+e", "ctrl+u")
	for _, r := range text {
		u.press(strings.Replace(string(r), " ", "space", 1))
	}
	u.press("enter")
}

func (u *user) typeIn(id, text string) {
	u.Helper()
	u.reach(id)
	u.press("enter")
	u.write(text)
}

// pick 在弹出的菜单里选一项。
func (u *user) pick(name string) {
	u.Helper()
	u.press("up", "up", "up", "up", "up", "up", "up", "up")
	for range 10 {
		for line := range strings.Lines(u.text()) {
			for _, rest := range strings.Split(line, "│")[1:] { // 时间线上的光标也是竖线
				if strings.HasPrefix(strings.TrimLeft(rest, " ┃"), "> "+name) {
					u.press("enter")
					return
				}
			}
		}
		u.press("down")
	}
	u.Fatalf("菜单里没有 %s：\n%s", name, u.text())
}

func (u *user) fileMenu(name, item string) {
	u.Helper()
	u.goTo(filesPage)
	for _, c := range u.p.Files() {
		if c.Name() == name {
			u.reach(c.File)
		}
	}
	u.press("enter")
	u.pick(item)
}

func (u *user) text() string { return ansi.Strip(u.View().Content) }

func (u *user) canvas() *lipgloss.Canvas {
	c := lipgloss.NewCanvas(u.width, u.height)
	c.Compose(lipgloss.NewLayer(u.View().Content))
	return c
}

// sees 检查屏幕上有这些文字。
func (u *user) sees(texts ...string) {
	u.Helper()
	now := u.text()
	for _, text := range texts {
		if !strings.Contains(now, text) {
			u.Errorf("屏幕上没有 %q：\n%s", text, now)
		}
	}
}

func (u *user) check(ok bool, format string, args ...any) {
	u.Helper()
	if !ok {
		u.Fatalf("%s\n%s", fmt.Sprintf(format, args...), u.text())
	}
}

func (u *user) last() string { return u.messages[len(u.messages)-1] }

func hex(c color.Color) string {
	if c == nil {
		return ""
	}
	r, g, b, _ := c.RGBA()
	return fmt.Sprintf("#%02X%02X%02X", r>>8, g>>8, b>>8)
}

// neat 检查画面正好铺满窗口，只用配色表里的颜色（进度条是渐变的，除外）。
func (u *user) neat() {
	u.Helper()
	lines := strings.Split(u.View().Content, "\n")
	if len(lines) != u.height {
		u.Errorf("画面有 %d 行，窗口是 %d 行", len(lines), u.height)
	}
	allowed := map[string]bool{}
	for _, c := range palettes[u.theme.name] {
		allowed[c] = true
	}
	c := u.canvas()
	for y := range c.Height() {
		for x := range c.Width() {
			if cell := c.CellAt(x, y); cell != nil && cell.Width > 0 && cell.Content != "━" && (!allowed[hex(cell.Style.Bg)] || cell.Content != " " && !allowed[hex(cell.Style.Fg)]) {
				u.Errorf("(%d,%d) %q 的颜色是 %s %s\n%s", x, y, cell.Content, hex(cell.Style.Fg), hex(cell.Style.Bg), u.text())
				return
			}
		}
	}
}

// colors 是屏幕上第一处 text 的文字颜色和底色，用配色表里的名字。
func (u *user) colors(text string) (string, string) {
	c := u.canvas()
	name := func(c color.Color) string {
		for _, name := range []string{"canvas", "text", "secondary", "muted", "line", "sel", "lavender", "iris", "orchid", "mint", "amber", "coral", "glacier"} {
			if palettes[u.theme.name][name] == hex(c) {
				return name
			}
		}
		return ""
	}
	for y := range c.Height() {
		line, at := "", []int{}
		for x := range c.Width() {
			if cell := c.CellAt(x, y); cell != nil && cell.Width > 0 {
				for range len(cell.Content) {
					at = append(at, x)
				}
				line += cell.Content
			}
		}
		if i := strings.Index(line, text); i >= 0 {
			cell := c.CellAt(at[i], y)
			return name(cell.Style.Fg), name(cell.Style.Bg)
		}
	}
	return "", ""
}
