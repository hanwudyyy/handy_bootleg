package tui

import (
	"path/filepath"
	"slices"
	"testing"
)

func TestTabGoesRoundToFirstExportParameter(t *testing.T) {
	d, u := files(t), sit(t, 100, 32)
	u.press("shift+tab", "tab")
	u.check(u.page == filesPage && u.focus == "files", "空工程换了页或丢了焦点")
	u.align(d, "A.mp4", "B.mp4", "2.wav")
	u.press("shift+tab")
	u.check(u.page == exportPage, "没有到最后一页：%d", u.page)
	u.reach("range")
	u.press("tab")
	u.check(u.page == filesPage, "没有回到第一页：%d", u.page)
	u.press("shift+tab")
	u.check(u.focus == "options" && u.options.current().id == "vcodec", "焦点没有回到编码：%s", u.focus)

	u.press("up") // 最上面再往上是最下面的按钮
	u.check(u.focus == "export", "没有绕到按钮：%s", u.focus)
	u.press("down")
	u.check(u.focus == "options" && u.options.current().id == "vcodec", "没有绕回来：%s", u.focus)
}

func TestTypingNumbers(t *testing.T) {
	d, u := files(t), sit(t, 100, 32)
	u.align(d, "A.mp4", "B.mp4", "2.wav")
	u.goTo(exportPage)
	u.change("vcodec", "H.264")
	u.reach("vrate")
	u.sees("0–9 输入")
	is := func(want string) {
		t.Helper()
		u.check(len(u.dialogs) == 0 && u.find("vrate").value == want, "码率是 %s，应为 %s", u.find("vrate").value, want)
	}
	u.press("1", "2", ".", "5", "enter") // 不用先按回车，也不用删掉原来的
	is("12.5 Mbps")
	u.press("enter", "tab", "8", "enter") // 按回车打开时原来的内容是选中的，键入就替换
	is("8 Mbps")
	u.press("enter", "right", "5", "enter") // 先移动光标就是接着改
	is("85 Mbps")
	u.press("3", "tab")
	u.check(len(u.dialogs) == 1 && u.page == exportPage, "输入时 tab 提交了数值或换了页")
	u.press("esc")
	is("85 Mbps")
	u.reach("vcodec")
	u.press("5") // 不是数值的行不受影响
	u.check(len(u.dialogs) == 0, "不该打开输入框")
}

func TestMovingAlongTheTimeline(t *testing.T) {
	d, u := files(t), sit(t, 100, 32)
	u.align(d, "A.mp4", "C.mp4", "2.wav")
	u.goTo(timePage)
	edges := []float64{0, u.p.End()}
	for _, s := range u.scenes() {
		edges = append(edges, s.Start)
	}
	for _, v := range u.visuals() {
		edges = append(edges, v.Start)
	}
	slices.Sort(edges)
	edges = slices.Compact(edges)
	u.check(len(edges) > 3, "边界太少：%v", edges)
	u.press("home")
	for _, want := range edges[1:] {
		u.press("down")
		u.check(abs(u.cursor-want) < 0.002, "光标在 %v，应在 %v", u.cursor, want)
	}
	for _, want := range slices.Backward(edges[:len(edges)-1]) {
		u.press("up")
		u.check(abs(u.cursor-want) < 0.002, "光标在 %v，应在 %v", u.cursor, want)
	}
	u.press(".", ".", "，") // 中文逗号也算
	u.check(u.cursor == 1, "光标在 %v", u.cursor)
	u.press("g", "0", ":", "x", "enter")
	u.sees("无效时间")
	u.press("backspace", "backspace", "backspace", "0", "：", "0", "7", ".", "5", "enter")
	u.check(len(u.dialogs) == 0 && u.cursor == 7.5, "光标在 %v", u.cursor)
	u.press("G", "esc")
	u.check(len(u.dialogs) == 0 && u.focus == "timeline", "没有关掉")
	wide := u.view
	u.press("＋")
	u.check(u.view != wide, "没有放大")
	u.press("－")
	u.check(u.view == wide, "没有缩小")
}

func TestTabDoesNotConfirm(t *testing.T) {
	d, u := files(t), sit(t, 100, 32)
	u.align(d, "A.mp4", "B.mp4", "2.wav")
	u.goTo(filesPage)
	u.reach(filepath.Join(d, "A.mp4"))
	before := u.p.Text()
	u.press("enter", "tab", "tab")
	u.check(len(u.dialogs) == 1 && u.p.Text() == before, "tab 执行了菜单里的一项")
	u.press("esc")
	for _, k := range []string{"？", "L"} {
		u.press(k)
		u.check(len(u.dialogs) == 1, "%s 没有反应", k)
		u.press(k)
		u.check(len(u.dialogs) == 0, "%s 没有关掉", k)
	}
}
