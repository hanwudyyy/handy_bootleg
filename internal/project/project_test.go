package project

import (
	"context"
	"errors"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/footage"
)

func near(t *testing.T, what string, got, want, tolerance float64) {
	t.Helper()
	if math.Abs(got-want) > tolerance {
		t.Errorf("%s应为 %v，得到 %v", what, want, got)
	}
}

func TestBackslashPaths(t *testing.T) {
	p := New("p.toml")
	for _, path := range []string{`D:\new folder\track.wav`, `clips\test 1.mp4`, `\\server\share\raw.mp4`} {
		p.Videos[0] = []*Clip{{File: path}}
		q, err := parse(p.Path, p.Text())
		if err != nil {
			t.Fatal(err)
		}
		if got := q.Videos[0][0].File; got != path {
			t.Errorf("%q 读成 %q", path, got)
		}
	}
}

func TestCreateAndReload(t *testing.T) {
	ctx := t.Context()
	a, b, cam, mic := footage.Show(t, footage.H264)
	path := filepath.Join(t.TempDir(), "p.toml")
	p, err := Create(ctx, path, Sources{Auto: []string{mic, cam, b, a}}, false, Report{})
	if err != nil {
		t.Fatal(err)
	}
	at := map[string]float64{"A.mp4": 0, "B.mp4": 30, "P.mp4": 12, "mic.wav": -8}
	for _, c := range p.Files() {
		if at := at[c.Name()] - at[p.Lanes()[0].Clips[0].Name()] + p.Lanes()[0].Clips[0].Position; c.Name() != "" {
			near(t, c.Name()+" 的位置", c.Position, at, 0.001)
		}
		if c.Inverted || c.Drift != 0 {
			t.Errorf("%s 不应反相或漂移：%+v", c.Name(), c)
		}
	}
	if len(p.Videos[0]) != 1 || len(p.Videos[1]) != 2 { // P 最长，是视频1；A、B 同一台相机
		t.Errorf("视频归属不对：%d、%d", len(p.Videos[0]), len(p.Videos[1]))
	}
	loaded, err := Load(ctx, path)
	if err != nil {
		t.Fatal(err)
	}
	if loaded.Text() != p.Text() {
		t.Errorf("读回来的工程不同：\n%s\n%s", p.Text(), loaded.Text())
	}
	if _, err := Create(ctx, path, Sources{Auto: []string{a}}, false, Report{}); err == nil || !strings.Contains(err.Error(), "已存在") {
		t.Errorf("不应覆盖已有的工程：%v", err)
	}
}

func TestShortOverlapAndInversion(t *testing.T) {
	d := t.TempDir()
	a := footage.Video(t, filepath.Join(d, "A.mp4"), 0, 20, footage.H264)
	b := footage.Video(t, filepath.Join(d, "B.mp4"), 12, 40, footage.H264)          // 只在末尾重叠 8 秒
	mic := footage.WAV(t, filepath.Join(d, "mic.wav"), footage.Sound(-4, 50), -0.9) // 接反了线
	p, err := Create(t.Context(), filepath.Join(d, "p.toml"), Sources{Auto: []string{a, b}}, false, Report{})
	if err != nil {
		t.Fatal(err)
	}
	x, _ := p.Find("A")
	y, _ := p.Find("B.mp4")
	near(t, "两台相机相差", y.Position-x.Position, 12, 0.001)
	p, err = Create(t.Context(), filepath.Join(d, "q.toml"), Sources{Auto: []string{a, mic}}, false, Report{})
	if err != nil {
		t.Fatal(err)
	}
	if c := p.MicClips()[0]; !c.Inverted {
		t.Error("应发现录音反相")
	}
}

// 录音机把一场演出分成两个文件，彼此声音不重叠，只能按时间戳接起来。
func TestRecorderClock(t *testing.T) {
	d := t.TempDir()
	stamp := func(name string, samples string, start, seconds float64) string {
		return footage.WAV(t, filepath.Join(d, name), footage.Sound(start, seconds), 0.9, "-write_bext", "1",
			"-metadata", "time_reference="+samples, "-metadata", "encoded_by=REC", "-metadata", "origination_date=2026-12-24")
	}
	second := stamp("a.wav", "173760000", 20, 20) // 3620 秒
	first := stamp("b.wav", "172800000", 0, 20)   // 3600 秒
	p, err := Create(t.Context(), filepath.Join(d, "p.toml"), Sources{Auto: []string{second, first}}, false, Report{})
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range p.MicClips() {
		near(t, c.Name(), c.Position, map[string]float64{"b.wav": 0, "a.wav": 20}[c.Name()], 1e-6)
		if c.Match != Stamped {
			t.Errorf("%s 应按时间戳定位，得到 %q", c.Name(), c.Match)
		}
	}
}

func TestSwitchLandsOnKeyframes(t *testing.T) {
	ctx := t.Context()
	a, b, cam, mic := footage.Show(t, footage.H264)
	p, err := Create(ctx, filepath.Join(t.TempDir(), "p.toml"),
		Sources{Videos: [Lanes][]string{{a, b}, {cam}}, Mics: [Lanes][]string{{mic}}}, false, Report{})
	if err != nil {
		t.Fatal(err)
	}
	at, err := p.Switch(ctx, 15.3, 2) // P 的关键帧在时间线 12、14、16……
	if err != nil {
		t.Fatal(err)
	}
	near(t, "切换点", at, 16, 0.001)
	if _, err := p.Switch(ctx, 17, 2); err == nil {
		t.Error("已经是视频2，应当拒绝")
	}
	if gaps, err := p.GapList(ctx); err != nil || len(gaps) != 0 {
		t.Errorf("P 一直拍着，不应有空档：%v %v", gaps, err)
	}
	p.Unswitch(17)
	if len(p.Cuts) != 0 {
		t.Errorf("切换点应已取消：%v", p.Cuts)
	}
}

func TestCancelledCreateLeavesNothing(t *testing.T) {
	a, b, _, mic := footage.Show(t, footage.H264)
	path := filepath.Join(t.TempDir(), "p.toml")
	ctx, stop := context.WithCancel(t.Context())
	_, err := Create(ctx, path, Sources{Auto: []string{a, b, mic}}, false, Report{Progress: func(float64) { stop() }})
	if !errors.Is(err, context.Canceled) {
		t.Errorf("应返回已取消，得到 %v", err)
	}
	if _, err := os.Stat(path); err == nil {
		t.Error("取消后不应留下工程文件")
	}
}

func TestBadProjectFiles(t *testing.T) {
	const good = "[[video]]\nfile = \"a.mp4\"\nposition = 0\n"
	if _, err := parse("p.toml", good+"[export]\nmix = { mic2 = -3, mic1 = 0 }\n"); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []string{"[export]\naudio = \"mic9\"", "[export]\nformat = \"avi\"", "[export]\nattach = [\"x\"]",
		"[export]\nstart = 5", "[export]\nmix = 3", "[export]\ntypo = 1", "[export]\nvideo = { rate = 900 }",
		"[export]\nsound = { codec = \"mp3\" }", "[[cut]]\nstart = 3\nvideo = 7", "[levels.mic9]\ngain = 1",
		"[levels.mic1]\ngian = 1", "[gaps]\nx = \"black\"", "[[mic1]]\nposition = 3", "size =",
		"[export]\nvideo = 3", "[levels]\nmic1 = 3"} {
		if _, err := parse("p.toml", good+bad+"\n"); err == nil {
			t.Errorf("应当报错：%s", bad)
		}
	}
	for _, bad := range []string{"levels = 3", "gaps = 3", "export = 3", "picture = 3", "cut = 3"} {
		if _, err := parse("p.toml", bad+"\n"+good); err == nil {
			t.Errorf("应当报错：%s", bad)
		}
	}
}

func TestNames(t *testing.T) { // 期望值来自 Python 的 difflib
	for pair, want := range map[[2]string]float64{{"0m_0", "0m_0b"}: 8.0 / 9, {"dji_0_0_d", "p0"}: 2.0 / 11,
		{"0陳嫺靜 live", "live 陳嫺靜0"}: 4.0 / 9, {"", ""}: 1} {
		near(t, pair[0]+" 与 "+pair[1]+" 的相似程度", similarity([]rune(pair[0]), []rune(pair[1])), want, 1e-9)
	}
	names := []string{"b2x", "B10", "a", "2.wav", "10.wav", "02.wav", "b2"}
	slices.SortStableFunc(names, natural)
	if got := strings.Join(names, " "); got != "2.wav 02.wav 10.wav a b2 b2x B10" {
		t.Errorf("顺序不对：%s", got)
	}
}
