package tui

import (
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
)

// stage 对齐两台相机的素材，停在时间线页：A 0～20，P 12～56，B 30～50，C 50～60。
func stage(t *testing.T, width, height int) (*user, string) {
	d, u := files(t), sit(t, width, height)
	u.align(d, "P.mp4", "A.mp4", "B.mp4", "C.mp4", "2.wav")
	u.goTo(timePage)
	return u, d
}

func (u *user) listing() []string { return strings.Split(ansi.Strip(u.drawParts(u.inner(), 20)), "\n") }
func (u *user) line() string      { return strings.TrimRight(ansi.Strip(u.drawEdge(u.inner())), " ") }

func (u *user) at(want float64, what string) {
	u.Helper()
	u.check(abs(u.cursor-want) < 0.01, "%s：光标在 %.3f，应在 %.3f", what, u.cursor, want)
}

// starts 是各段的开头。
func (u *user) starts() (out []float64) {
	for _, x := range u.model.parts() {
		out = append(out, x.Start)
	}
	return out
}

func TestTrimmingAndNudging(t *testing.T) {
	u, _ := stage(t, 110, 32)
	u.press("home")
	u.check(u.line() == "0:00.000  开头", "底部是 %q", u.line())
	u.press("down")
	at := u.starts()[1]
	u.at(at, "第二段")
	u.check(strings.HasPrefix(u.listing()[1], "> 2") && strings.Contains(u.line(), "自动切换  视频 "), "底部是 %q", u.line())
	from := len(u.history)
	for _, k := range []string{",", "."} { // 自动换过来的，总有一边能移动，每次至少一个关键帧
		u.press(k)
	}
	u.check(len(u.p.Cuts) > 0 && u.cursor == u.starts()[1] && strings.Contains(u.line(), "切换点"), "没有移动：%q", u.line())
	u.check(len(u.history) <= from+1, "连续按应当合成一步")

	u.setCursor(5.7)
	u.press("i")
	start, _ := u.p.Range()
	u.at(6, "开头")
	u.check(start == 6 && strings.Contains(u.last(), "偏移 +0.30 秒") && u.line() == "0:06.000  开头  裁切 0:06.000", "%q %q", u.last(), u.line())
	u.press(".")
	u.at(8, "下一个关键帧")
	u.setCursor(50)
	u.press("o", ",", ",")
	_, end := u.p.Range()
	u.check(abs(end-(50-2*max(0.2, u.scale()))) < 0.002 && u.cursor == end && strings.Contains(u.line(), "结尾  裁切"), "结尾 %v %q", end, u.line())
	u.setCursor(3) // 裁掉的部分
	u.press("o")
	u.check(strings.Contains(u.last(), "开始须早于结束"), "%s", u.last())
	u.neat()
	u.goTo(exportPage)
	u.check(u.find("range").value == "0:08–"+brief(end, 0), "范围是 %s", u.find("range").value)
	u.goTo(timePage)
	u.press("home", "i", "end", "o")
	u.check(u.p.Export.Start+u.p.Export.End == "", "没有恢复全长")
}

func TestCursorSteps(t *testing.T) {
	u, _ := stage(t, 80, 24)
	wide := float64(u.columns(lineMargin))
	u.view = [2]float64{0, 10 * wide} // 一格 10 秒
	u.setCursor(15)
	text := u.p.Text()
	for _, x := range []struct {
		keys string
		want float64
	}{{".", 16}, {"》", 16.2}, {"< ，", 15}, {"right", 20}, {"shift+right", 50}, {"shift+left", 20}, {"left", 15}, {">", 15.2}} {
		u.press(strings.Fields(x.keys)...)
		u.at(x.want, x.keys)
	}
	u.check(u.p.Text() == text && strings.HasPrefix(u.line(), "0:15.200  视频 "), "不在边界上，只移动光标：%q", u.line())
	u.view = [2]float64{10, 10 + wide} // 一格 1 秒
	for _, x := range []struct {
		key  string
		step float64
	}{{"right", 1}, {"shift+left", -6}, {".", 0.2}, {">", 0.04}} {
		before := u.cursor
		u.press(x.key)
		u.check(abs(u.cursor-before-x.step) < 0.001, "%s 移动了 %v", x.key, u.cursor-before)
	}
	u.goTo(levelPage)
	u.view = [2]float64{0, 1000}
	at := u.starts()[1]
	u.setCursor(at)
	u.press(".") // 电平页没有边界
	u.at(at+1, "电平页")
	u.check(u.starts()[1] == at, "电平页移动了边界")
}

func TestSeveralSelections(t *testing.T) {
	u, _ := stage(t, 110, 32)
	u.press("end", "V")
	u.check(u.listed() == "parts" && !u.both(), "没有选段，V 不起作用")
	for _, x := range [][2]float64{{4, 15}, {23, 34}, {40, 55}} {
		u.setCursor(x[0])
		u.press("i")
		u.setCursor(x[1])
		u.press("o")
	}
	u.check(len(u.p.Picks) == 3 && u.listed() == "picks", "选段 %v", u.p.Picks)
	near := slices.Clone(u.p.Picks)
	rows := u.listing()
	u.check(strings.Contains(rows[0], "选段   段落") && strings.HasPrefix(rows[3], "> 03  未命名") && strings.Contains(u.line(), "选段 03 结尾"), "%q %q", rows, u.line())
	named := func(want ...string) {
		t.Helper()
		var got []string
		for _, k := range u.p.Picks {
			got = append(got, k.Name)
		}
		u.check(slices.Equal(got, want), "名称是 %q", got)
	}
	u.setCursor(28)
	u.press("enter")
	u.write("song")
	named("", "song", "")
	u.sees("02 song")
	u.send(tea.PasteMsg{Content: "1. First\n02、第二首\nThird\n多的一行"})
	named("First", "第二首", "Third")
	u.check(strings.Contains(u.last(), "多出 1 行"), "%s", u.last())
	u.send(tea.PasteMsg{Content: "Only this"})
	named("First", "Only this", "Third")
	u.press("enter")
	u.write("")
	named("First", "", "Third")
	u.neat()

	u.setCursor(near[1].End)
	u.press(",")
	u.check(u.p.Picks[1].End == u.cursor && abs(u.cursor-near[1].End+max(0.2, u.scale())) < 0.002, "结尾在 %v", u.p.Picks[1].End)
	u.setCursor(28)
	u.press("v")
	u.check(u.listed() == "parts" && strings.Contains(strings.Join(u.listing(), ""), "视频 2"), "没有换成段落")
	u.neat()
	cuts := len(u.p.Cuts)
	u.press("v", "delete")
	named("First", "Third")
	u.check(len(u.p.Cuts) == cuts, "删掉了切换点")
	u.setCursor(50)
	u.press("delete")
	start, end := u.p.Range()
	u.check(len(u.p.Picks) == 0 && start == near[0].Start && end == near[0].End, "没有变回裁切：%v %v", start, end)
	u.press("ctrl+z")
	u.wait()
	named("First", "Third")
}

func TestOneVideoHasNoList(t *testing.T) {
	d, u := files(t), sit(t, 110, 32)
	u.align(d, "A.mp4", "2.wav")
	u.goTo(timePage)
	rows, _ := u.plan(u.height - 7)
	u.check(u.listed() == "" && rows > 5 && u.line() == "0:00.000  开头", "%d 行，%q", rows, u.line())
	for _, x := range [][2]float64{{2, 6}, {10, 16}} {
		u.setCursor(x[0])
		u.press("i")
		u.setCursor(x[1])
		u.press("o")
	}
	u.check(u.listed() == "picks" && !u.both() && len(u.listing()) == 2, "%q", u.listing())
}

func TestExportingSelections(t *testing.T) {
	u, d := stage(t, 110, 32)
	u.p.Picks = []project.Pick{{Start: 4, End: 8, Name: "One"}, {Start: 32, End: 38}}
	u.goTo(exportPage)
	u.check(u.find("merge").value == "逐段" && u.find("merge").note == "2 个文件 · 共 0:10" && u.find("range") == nil, "%+v", u.find("merge"))
	u.check(strings.HasSuffix(u.find("output").value, "_synced"+string(filepath.Separator)), "%s", u.find("output").value)
	folder := filepath.Join(d, "Live 2.5")
	u.typeIn("output", folder)
	u.check(u.target() == folder+".mov" && strings.HasSuffix(u.find("output").value, "Live 2.5"+string(filepath.Separator)), "%s", u.target())
	u.press("f6")
	u.wait()
	entries, _ := os.ReadDir(folder)
	u.check(fmt.Sprint(entries) == "[- 01 One.mov - 02.mov]" && slices.Equal(u.outputs, []string{folder}), "%v %v %s", entries, u.outputs, u.last())
	m, err := media.Probe(t.Context(), filepath.Join(folder, "01 One.mov"))
	u.check(err == nil && abs(m.Duration-4) < 0.1, "时长 %v", err)
	u.press("f6")
	u.sees("2 个文件已存在")
	u.press("esc")
	u.change("merge", "合并范围")
	u.check(u.p.Export.Merge && u.find("merge").note == "0:04–0:38" && strings.HasSuffix(u.find("output").value, "Live 2.5.mov"), "%+v", u.find("merge"))
}

func TestPartsCanBeClicked(t *testing.T) {
	u, _ := stage(t, 80, 24)
	top := 3 + lipgloss.Height(u.drawTimeline(u.height-7))
	u.send(tea.MouseClickMsg{X: 10, Y: top + 2, Button: tea.MouseLeft})
	u.check(u.partAt() == 2 && u.cursor == u.starts()[2] && u.focus == "timeline", "点到了 %d，光标 %v", u.partAt(), u.cursor)
}
