package project

import (
	"fmt"
	"math"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/footage"
)

func TestWindowsPickName(t *testing.T) {
	for name, want := range map[string]string{"CON": "01 CON", "nul.txt": "01 nul.txt", "LPT1. ": "01 LPT1", `a\b/c:*?"<>|d`: "01 a-b-c-d", "a\nb": "01 a-b"} {
		if got := pickName("01", name, true); got != want {
			t.Errorf("%q 变成了 %q", name, got)
		}
	}
}

// show 是 A 0～20 秒、B 30～50 秒和同时在拍的 P 12～56 秒，每 2 秒一个关键帧。
func show(t *testing.T) *Project {
	t.Helper()
	a, b, cam, mic := footage.Show(t, footage.H264)
	p, err := Create(t.Context(), filepath.Join(t.TempDir(), "p.toml"),
		Sources{Videos: [Lanes][]string{{a, b}, {cam}}, Mics: [Lanes][]string{{mic}}}, false, Report{})
	if err != nil {
		t.Fatal(err)
	}
	return p
}

func plan(t *testing.T, p *Project) string {
	t.Helper()
	scenes, err := p.Scenes(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	var out []string
	for _, s := range scenes {
		out = append(out, fmt.Sprintf("%s %.4g-%.4g", strings.TrimSuffix(s.Clip.Name(), ".mp4"), s.Start, s.End))
	}
	return strings.Join(out, " ")
}

func same(t *testing.T, what string, got, want any) {
	t.Helper()
	if fmt.Sprint(got) != fmt.Sprint(want) {
		t.Errorf("%s：得到 %v，应为 %v", what, got, want)
	}
}

// moves 移动边界，返回新的时间；不能移动时为 -1。
func moves(t *testing.T, p *Project, kind, index int, step float64) float64 {
	t.Helper()
	time, err := p.MoveEdge(t.Context(), Edge{Kind: kind, Index: index}, step)
	if err != nil {
		if err != error(errStuck) && err != error(errOrder) {
			t.Fatal(err)
		}
		return -1
	}
	return math.Round(time*1000) / 1000
}

func TestMoveSwitches(t *testing.T) {
	p := show(t)
	const automatic = "A 0-20 P 20-30 B 30-50 P 50-56"
	same(t, "自动", plan(t, p), automatic)
	for _, x := range []struct {
		part       int
		step, want float64
		plan       string
	}{{1, 1, -1, automatic}, {1, -1, 18, "A 0-18 P 18-30 B 30-50 P 50-56"}, {1, 0.2, 20, automatic}, {2, -1, -1, automatic},
		{2, 1, 32, "A 0-20 P 20-32 B 32-50 P 50-56"}, {2, 5.4, 38, "A 0-20 P 20-38 B 38-50 P 50-56"}} {
		same(t, "移动", moves(t, p, EdgePart, x.part, x.step), x.want)
		same(t, "画面", plan(t, p), x.plan)
	}
	p.Cuts, p.Export.Video = nil, &compress.Video{Codec: "h264", Software: true}
	at, err := p.Switch(t.Context(), 40.3, 2)
	if err != nil {
		t.Fatal(err)
	}
	near(t, "重编码不挪", at, 40.3, 1e-6)
	same(t, "移动 0.1 秒", moves(t, p, EdgePart, 3, 0.1), 40.4)
	p.Export.Video = nil
	same(t, "改回原样复制", plan(t, p), "A 0-20 P 20-30 B 30-40 P 40-56")
}

func TestTrim(t *testing.T) {
	p := show(t)
	want := func(start, end float64) {
		t.Helper()
		a, b := p.Range()
		same(t, "范围", fmt.Sprintf("%.3f %.3f", a, b), fmt.Sprintf("%.3f %.3f", start, end))
	}
	p.TrimStart(t.Context(), 5.8)
	p.TrimEnd(37.35)
	want(6, 37.35)
	parts, _ := p.Parts(t.Context())
	same(t, "段数", len(parts), 3)
	if err := p.Save(); err != nil {
		t.Fatal(err)
	}
	if q, err := Load(t.Context(), p.Path); err != nil || q.Text() != p.Text() {
		t.Error("重新打开后不同", err)
	}
	if _, err := p.TrimEnd(6); err == nil {
		t.Error("结束不能早于开始")
	}
	if _, err := p.TrimStart(t.Context(), 40); err == nil {
		t.Error("开始不能晚于结束")
	}
	want(6, 37.35)
	for _, x := range [][2]float64{{0.5, 8}, {5.4, 14}, {-0.5, 12}, {-60, 0}, {-1, -1}} {
		same(t, "开头", moves(t, p, EdgeIn, 0, x[0]), x[1])
	}
	same(t, "结尾", moves(t, p, EdgeOut, 0, -0.1), 37.25)
	same(t, "结尾", moves(t, p, EdgeOut, 0, 30), 56)
	same(t, "结尾", moves(t, p, EdgeOut, 0, 1), -1)
	if p.Export.Start+p.Export.End != "" {
		t.Error("全长时不保存范围")
	}
}

func TestMarks(t *testing.T) {
	p := show(t)
	in := func(time float64) {
		t.Helper()
		if _, err := p.MarkIn(t.Context(), time); err != nil {
			t.Error(err)
		}
	}
	out := func(time float64) {
		t.Helper()
		if _, err := p.MarkOut(time); err != nil {
			t.Error(err)
		}
	}
	in(1.8)
	out(6)
	same(t, "只有一段", len(p.Picks), 0)
	in(14)
	same(t, "两段", p.Picks, []Pick{{2, 6, ""}, {14, p.End(), ""}})
	if !p.Split() || p.Export.Start != "" {
		t.Error("应当逐段导出")
	}
	in(4)
	out(18)
	out(7)
	same(t, "改开头结尾", p.Picks, []Pick{{4, 7, ""}, {14, 18, ""}})
	in(9.8)
	same(t, "插入一段", p.Picks, []Pick{{4, 7, ""}, {10, 14, ""}, {14, 18, ""}})
	edges, err := p.Edges(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	same(t, "边界", edges, []Edge{{4, EdgeIn, 0}, {7, EdgeOut, 0}, {10, EdgeIn, 1}, {14, EdgeOut, 1}, {14, EdgeIn, 2}, {18, EdgeOut, 2}})
	same(t, "碰到下一段", moves(t, p, EdgeOut, 1, 1), -1)
	same(t, "碰到上一段", moves(t, p, EdgeIn, 2, -1), -1)
	same(t, "停在下一段开头", moves(t, p, EdgeOut, 0, 5), 10)
	p.Picks[0].Name = "a/b:c"
	var names []string
	for _, f := range p.PickFiles("/x/o.mkv") {
		names = append(names, filepath.ToSlash(f.Path))
	}
	same(t, "文件名", names, []string{"/x/o/01 a-b-c.mkv", "/x/o/02.mkv", "/x/o/03.mkv"})
	p.Export.Merge = true
	if err := p.Save(); err != nil {
		t.Fatal(err)
	}
	if q, err := Load(t.Context(), p.Path); err != nil || !slices.Equal(q.Picks, p.Picks) || q.Split() {
		t.Error("重新打开后不同", err)
	}
	p.Unmark(1)
	p.Unmark(0)
	a, b := p.Range()
	same(t, "变回范围", []any{len(p.Picks), a, b}, []any{0, 14.0, 18.0})
	for _, bad := range []string{"start = 8\nend = 8", "start = 1\nend = 3\n[[pick]]\nstart = 2\nend = 4", "start = 1"} {
		if _, err := parse("p.toml", "[[pick]]\n"+bad); err == nil || !strings.Contains(err.Error(), "pick") {
			t.Error("应当拒绝", bad, err)
		}
	}
}

func TestMovePictures(t *testing.T) {
	d := t.TempDir()
	p, err := Create(t.Context(), filepath.Join(d, "p.toml"),
		Sources{Auto: []string{footage.WAV(t, filepath.Join(d, "a.wav"), footage.Sound(0, 10), 0.9)}}, false, Report{})
	if err != nil {
		t.Fatal(err)
	}
	p.Pictures = append(p.Pictures, Picture{0.2, "x.png"})
	same(t, "提前", moves(t, p, EdgePart, 1, -0.1), 0.1)
	same(t, "不能挤掉第一张", moves(t, p, EdgePart, 1, -0.1), -1)
}

func TestStamp(t *testing.T) {
	for want, seconds := range map[string]float64{"0:06.000": 6, "1:02:03.500": 3723.5, "2:00.000": 119.9999} {
		same(t, "写法", Stamp(seconds), want)
	}
}
