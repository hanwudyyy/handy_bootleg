package render

import (
	"context"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/footage"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
)

// checkFrames 按显示时间逐帧对照原片。切换处和结尾可能少带或多带几帧 B 帧。
func checkFrames(t *testing.T, path string, start, end float64, scenes []project.Scene, sources map[string][]string) {
	t.Helper()
	raw := tool(t, "ffmpeg", "-i", path, "-map", "0:V:0", "-fps_mode", "passthrough", "-f", "framemd5", "-")
	last, zero, inside := -1, -1, start
	for line := range strings.Lines(string(raw)) {
		if line[0] == '#' {
			continue
		}
		var pts int
		fields := strings.Split(line, ",")
		fmt.Sscan(fields[2], &pts)
		hash := strings.TrimSpace(fields[5])
		if zero < 0 {
			zero = pts
		}
		at := start + float64(pts-zero)/25
		i := slices.IndexFunc(scenes, func(s project.Scene) bool { return at < s.End-0.01 })
		if i < 0 || pts <= last || pts-last > 4 || pts-last > 1 && at < end && at-scenes[i].Start > 0.01 {
			t.Fatalf("%s 在 %.3f 秒画面不连续，%d → %d", path, at, last, pts)
		}
		c := scenes[i].Clip
		frame := int(math.Round((at - c.Position) * 25))
		if sources[c.File][frame] != hash {
			t.Fatalf("%s 在 %.3f 秒与 %s 第 %d 帧不同", path, at, c.Name(), frame)
		}
		if at < end {
			inside = at
		}
		last = pts
	}
	if end-inside > 0.165 {
		t.Errorf("%s 末帧时间不对：%d", path, last)
	}
}

func TestPicksVideo(t *testing.T) {
	for name, codec := range map[string][]string{"h264": footage.H264, "hevc": footage.H265} {
		t.Run(name, func(t *testing.T) {
			ctx := t.Context()
			a, b, cam, mic := footage.Show(t, codec)
			d := t.TempDir()
			p, err := project.Create(ctx, filepath.Join(d, "p.toml"), project.Sources{
				Videos: [project.Lanes][]string{{a, b}, {cam}}, Mics: [project.Lanes][]string{{mic}}}, false, project.Report{})
			if err != nil {
				t.Fatal(err)
			}
			if _, err := p.Switch(ctx, 16, 2); err != nil {
				t.Fatal(err)
			}
			p.MarkIn(ctx, 12)
			p.MarkOut(32.35)
			p.MarkIn(ctx, 40)
			p.MarkOut(48)
			o, _ := OptionsOf(p)
			out := filepath.Join(d, "o.mkv")
			files := p.PickFiles(out)
			var want Size
			for _, f := range files {
				part := o
				part.Start, part.End = f.Start, f.End
				s, err := Sizes(ctx, p, f.Path, part)
				if err != nil {
					t.Fatal(err)
				}
				want.Film += s.Film
				want.Lossless += s.Lossless
				want.Temporary = max(want.Temporary, s.Temporary)
			}
			if got, err := PicksSizes(ctx, p, out, o); err != nil || got != want {
				t.Fatalf("大小 %v，应为 %v：%v", got, want, err)
			}
			r := Request{Output: out, Options: o, Log: silent, Run: run}
			for _, dry := range []bool{true, false} {
				r.DryRun = dry
				folder, err := ExportPicks(ctx, p, r)
				if err != nil || folder != filepath.Join(d, "o") || exists(folder) == dry {
					t.Fatalf("导出 %s：%v", folder, err)
				}
			}
			scenes, _ := p.Scenes(ctx)
			sources := map[string][]string{a: frames(t, a), b: frames(t, b), cam: frames(t, cam)}
			for _, f := range files {
				checkFrames(t, f.Path, f.Start, f.End, scenes, sources)
			}
			p.Export.Merge = true
			checkFrames(t, export(t, p, "all.mkv"), 12, 48, scenes, sources)
		})
	}
}

func TestPicksCut(t *testing.T) {
	d := t.TempDir()
	a := footage.Video(t, filepath.Join(d, "A.mp4"), 0, 20, footage.H264)
	p, err := project.Create(t.Context(), filepath.Join(d, "one.toml"), project.Sources{Auto: []string{a}}, false, project.Report{})
	if err != nil {
		t.Fatal(err)
	}
	p.Picks = []project.Pick{{Start: 2, End: 6}, {Start: 12, End: 18}}
	o, _ := OptionsOf(p)
	var logs []string
	r := Request{Options: o, Output: p.DefaultOutput(), Log: func(s string) { logs = append(logs, s) }, Run: run}
	if _, err := ExportPicks(t.Context(), p, r); err != nil {
		t.Fatal(err)
	}
	if strings.Count(strings.Join(logs, "\n"), "起点") != 2 {
		t.Error(logs)
	}
	source := frames(t, a)
	for _, f := range p.PickFiles(r.Output) {
		if frames(t, f.Path)[0] != source[int(f.Start*25)] {
			t.Error(f.Path)
		}
	}
}

func songs(t *testing.T) (*project.Project, Request) {
	t.Helper()
	d := t.TempDir()
	mic := footage.WAV(t, filepath.Join(d, "mic.wav"), footage.Sound(0, 20), 0.7)
	p, err := project.Create(t.Context(), filepath.Join(d, "p.toml"), project.Sources{Auto: []string{mic}}, false, project.Report{})
	if err != nil {
		t.Fatal(err)
	}
	p.Export.Format = "wav"
	p.Picks = []project.Pick{{Start: 6, End: 8.5, Name: "a/b:c"}, {Start: 12, End: 16}}
	o, err := OptionsOf(p)
	if err != nil {
		t.Fatal(err)
	}
	return p, Request{Options: o, Output: p.DefaultOutput(), Log: silent, Run: run}
}

func TestPicksAudio(t *testing.T) {
	p, r := songs(t)
	ctx := t.Context()
	rows, err := PicksSummary(ctx, p, r.Output, r.Options)
	if err != nil || !slices.Equal(rows, []Row{{"01 a-b-c.wav", "0:06.000 → 0:08.500  (0:02.500)"}, {"02.wav", "0:12.000 → 0:16.000  (0:04.000)"}}) {
		t.Fatal(rows, err)
	}
	var logs, steps []string
	r.Log = func(s string) { logs = append(logs, s) }
	r.Run = media.Execute(func(_ float64, step string) { steps = append(steps, step) })
	if _, err := ExportPicks(ctx, p, r); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(slices.Compact(steps), []string{"1/2 合成", "2/2 合成"}) {
		t.Error(steps)
	}
	for i, f := range p.PickFiles(r.Output) {
		if !slices.Contains(logs, fmt.Sprintf("选段 %02d/02 %s", i+1, rows[i].Name)) {
			t.Error(logs)
		}
		if m, err := media.Probe(ctx, f.Path); err != nil || math.Abs(m.Duration-(f.End-f.Start)) > 0.001 {
			t.Error(f.Path, m, err)
		}
	}
}

func TestPicksPreflight(t *testing.T) {
	p, r := songs(t)
	ctx := t.Context()
	bad := r
	bad.Audio, bad.Mix, bad.Force = project.Mix, []project.Gain{{Track: "mic1"}}, true
	if _, err := PicksSummary(ctx, p, r.Output, bad.Options); err == nil || !strings.Contains(err.Error(), "混音") {
		t.Fatal(err)
	}
	if _, err := ExportPicks(ctx, p, bad); err == nil || !strings.Contains(err.Error(), "混音") {
		t.Fatal(err)
	}
	size, err := PicksSizes(ctx, p, r.Output, r.Options)
	if err != nil {
		t.Fatal(err)
	}
	files := p.PickFiles(r.Output)
	folder := filepath.Dir(files[0].Path)
	defer func() { freeSpace = FreeSpace }()
	freeSpace = func(path string) (float64, bool) {
		if path != folder {
			t.Error(path)
		}
		return size.Film + size.Temporary - 1, true
	}
	if _, err := ExportPicks(ctx, p, r); err == nil || !strings.Contains(err.Error(), "空间不够") || exists(folder) {
		t.Fatal(err)
	}
	if err := os.Mkdir(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(files[1].Path, []byte("old"), 0o644); err != nil {
		t.Fatal(err)
	}
	if short, err := PicksShortage(ctx, p, r.Output, r.Options); err != nil || short != "" {
		t.Fatal(short, err)
	}
	if _, err := ExportPicks(ctx, p, r); err == nil || !strings.Contains(err.Error(), "已存在") {
		t.Fatal(err)
	}
	if data, _ := os.ReadFile(files[1].Path); exists(files[0].Path) || string(data) != "old" {
		t.Error("不应写入任何文件")
	}
}

func TestPicksCancel(t *testing.T) {
	p, r := songs(t)
	files := p.PickFiles(r.Output)
	for i := range files {
		ctx, cancel := context.WithCancel(t.Context())
		r.Run = media.Execute(func(_ float64, step string) {
			if strings.HasPrefix(step, fmt.Sprintf("%d/", i+1)) {
				cancel()
			}
		})
		_, err := ExportPicks(ctx, p, r)
		cancel()
		if !errors.Is(err, context.Canceled) || exists(filepath.Dir(files[0].Path)) != (i == 1) ||
			exists(files[0].Path) != (i == 1) || exists(files[1].Path) {
			t.Errorf("取消第 %d 段：%v", i+1, err)
		}
	}
}
