// Package parity 逐项核对 Go 版与 Python 版写出的工程和 ffmpeg 命令。
//
// 用例由 Python 版导出，不在仓库里；BOOTLEG_PARITY 指向它的文件夹，没有就跳过。
package parity

import (
	"context"
	"crypto/md5"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

// created 是新建工程的用例：Sources 给出文件，Text 是 Python 版写的工程，Log 是它的消息。
type created struct {
	Sources project.Sources
	Text    string
	Log     []string
}

func cases[T any](t *testing.T, kind string) map[string]T {
	folder := os.Getenv("BOOTLEG_PARITY")
	if folder == "" {
		t.Skip("没有设置 BOOTLEG_PARITY")
	}
	raw, err := os.ReadFile(filepath.Join(folder, kind+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var out map[string]T
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	return out
}

func TestCreate(t *testing.T) {
	for name, c := range cases[created](t, "create") {
		t.Run(name, func(t *testing.T) {
			var log []string
			begin := time.Now()
			p, err := project.Create(context.Background(), filepath.Join(t.TempDir(), "p.toml"), c.Sources, true,
				project.Report{Log: func(text string) { log = append(log, text) }})
			if err != nil {
				t.Fatal(err)
			}
			t.Logf("用时 %.2f 秒", time.Since(begin).Seconds())
			same(t, c.Text, p.Text(), 0.0002)
			keep := func(lines []string) string {
				var out []string
				for _, l := range lines {
					if !strings.HasPrefix(l, "分析") && !strings.HasPrefix(l, "测量") {
						out = append(out, l)
					}
				}
				return strings.Join(out, "\n")
			}
			same(t, keep(c.Log), keep(log), 0.0002)
		})
	}
}

var decimals = regexp.MustCompile(`-?\d+(\.\d+)?`)

// same 比对两段文字，小数可以相差 tolerance；漂移的单位是百万分之一，放宽到 0.05。
func same(t *testing.T, want, got string, tolerance float64) {
	t.Helper()
	for _, d := range differences(want, got, tolerance) {
		t.Error(d)
	}
}

func differences(want, got string, tolerance float64) (out []string) {
	a, b := strings.Split(want, "\n"), strings.Split(got, "\n")
	for i := range max(len(a), len(b)) {
		x, y := "（没有这一行）", "（没有这一行）"
		if i < len(a) {
			x = a[i]
		}
		if i < len(b) {
			y = b[i]
		}
		if x == y {
			continue
		}
		allowed := tolerance
		if strings.HasPrefix(x, "drift_ppm") {
			allowed = 0.05
		}
		m, n := decimals.FindAllString(x, -1), decimals.FindAllString(y, -1)
		close := decimals.ReplaceAllString(x, "0") == decimals.ReplaceAllString(y, "0")
		for k := range min(len(m), len(n)) {
			u, _ := strconv.ParseFloat(m[k], 64)
			v, _ := strconv.ParseFloat(n[k], 64)
			close = close && u-v <= allowed && v-u <= allowed
		}
		if !close {
			out = append(out, fmt.Sprintf("第 %d 行\n  Python %s\n  Go     %s", i+1, x, y))
		}
	}
	return out
}

// exported 是导出的用例：Text 是 Python 版的工程，其余是它给出的摘要、消息（含命令和拼接列表）或错误。
type exported struct {
	Project, Ext string
	Text         string
	Summary      [][2]string
	SummaryError string `json:"summary_error"`
	Log          []string
	Error        string
}

var (
	folderName = regexp.MustCompile(`/[^ \n']*/bootleg-\d+-[^/]*/`)
	diskSpace  = regexp.MustCompile(`，磁盘剩余 [\d.]+ [GM]B(（空间不够）)?`)
)

func clean(text string) string {
	return diskSpace.ReplaceAllString(folderName.ReplaceAllString(text, "TMP/"), "")
}

func TestExport(t *testing.T) {
	folder := os.Getenv("BOOTLEG_PARITY")
	files, _ := filepath.Glob(filepath.Join(folder, "export-*.json"))
	if folder == "" || len(files) == 0 {
		t.Skip("没有用例")
	}
	known := sync.Map{} // 工程路径 → 已经探测过的文件
	for _, file := range files {
		kind := strings.TrimSuffix(filepath.Base(file), ".json")
		for name, c := range cases[exported](t, kind) {
			t.Run(name, func(t *testing.T) {
				if !strings.Contains(name, "/picks") { // 逐段导出试运行时也会占用同一个文件夹
					t.Parallel()
				}
				once, _ := known.LoadOrStore(c.Project, sync.OnceValue(func() []*project.Clip {
					p, err := project.Load(context.Background(), c.Project)
					if err != nil {
						t.Error(err)
						return nil
					}
					if err := p.MeasureAll(context.Background(), project.Report{}); err != nil {
						t.Error(err)
					}
					return p.Files()
				}))
				compareExport(t, c, once.(func() []*project.Clip)())
			})
		}
	}
}

func compareExport(t *testing.T, c exported, known []*project.Clip) {
	ctx := context.Background()
	p, err := project.Parse(ctx, c.Project, c.Text, known)
	if err != nil {
		if err.Error() != c.Error && !strings.Contains(err.Error(), c.Error) {
			t.Fatal(err)
		}
		return
	}
	exact(t, "工程", c.Text, p.Text())
	output := filepath.Join(filepath.Dir(c.Project), "film."+c.Ext)
	options, err := render.OptionsOf(p)
	var log []string
	if err == nil {
		if c.Ext == "wav" || c.Ext == "flac" || c.Ext == "m4a" {
			options.Attach, options.Video = nil, nil
		}
		summary, export := render.Summary, render.Export
		if p.Split() {
			summary = render.PicksSummary
			export = func(ctx context.Context, p *project.Project, r render.Request) error {
				_, err := render.ExportPicks(ctx, p, r)
				return err
			}
		}
		rows, problem := summary(ctx, p, output, options)
		if text(problem) != c.SummaryError {
			t.Errorf("摘要的错误\n  Python %s\n  Go     %s", c.SummaryError, text(problem))
		}
		var want, got []string
		for _, r := range c.Summary {
			want = append(want, r[0]+"："+r[1])
		}
		for _, r := range rows {
			got = append(got, r.Name+"："+clean(r.Text))
		}
		exact(t, "摘要", strings.Join(want, "\n"), strings.Join(got, "\n"))
		err = export(ctx, p, render.Request{Options: options, Output: output, DryRun: true,
			Log: func(line string) { log = append(log, clean(line)) }})
	}
	if text(err) != c.Error {
		t.Errorf("错误\n  Python %s\n  Go     %s", c.Error, text(err))
	}
	exact(t, "导出", strings.Join(c.Log, "\n"), strings.Join(log, "\n"))
}

func text(err error) string {
	if err == nil {
		return ""
	}
	return err.Error()
}

func exact(t *testing.T, what, want, got string) {
	t.Helper()
	a, b := strings.Split(want, "\n"), strings.Split(got, "\n")
	for i := range max(len(a), len(b)) {
		if i >= len(a) || i >= len(b) || a[i] != b[i] {
			t.Errorf("%s第 %d 行起不同\n  Python %s\n  Go     %s", what, i+1, strings.Join(a[min(i, len(a)):], "\n"), strings.Join(b[min(i, len(b)):], "\n"))
			return
		}
	}
}

// rendered 是真正导出的用例：Commands 是 Python 版执行的每条 ffmpeg 命令，参数以 \x1f 分隔；
// Film 是成片各轨的哈希、全部包的时间和大小的哈希，以及解封装时的报错。
type rendered struct {
	exported
	Commands []string
	Film     []string
}

var changing = regexp.MustCompile("(?m)^-stats\x1f|-nostats\x1f-progress\x1f[^\x1f]*\x1f|still-[^.]*|/[^ \n'\x1f]*/\\.bootleg-tmp/[^/]*/")

// TestRender 需要 PATH 里的 ffmpeg 会把参数记到 FFLOG；BOOTLEG_REAL 是用例文件的名字。
func TestRender(t *testing.T) {
	kind, log := os.Getenv("BOOTLEG_REAL"), os.Getenv("FFLOG")
	if kind == "" || log == "" {
		t.Skip("没有设置 BOOTLEG_REAL 和 FFLOG")
	}
	ctx := context.Background()
	tidy := func(text string) string { return changing.ReplaceAllString(text, "") }
	for name, c := range cases[rendered](t, kind) {
		t.Run(name, func(t *testing.T) {
			p, err := project.Load(ctx, c.Project)
			if err == nil {
				p, err = project.Parse(ctx, c.Project, c.Text, p.Files())
			}
			if err == nil {
				err = p.MeasureAll(ctx, project.Report{})
			}
			if err != nil {
				t.Fatal(err)
			}
			output := filepath.Join(filepath.Dir(c.Project), "go-"+filepath.Base(name)+"."+c.Ext)
			defer os.Remove(output)
			options, err := render.OptionsOf(p)
			if err != nil {
				t.Fatal(err)
			}
			if c.Ext == "wav" || c.Ext == "flac" || c.Ext == "m4a" {
				options.Attach, options.Video = nil, nil
			}
			os.WriteFile(log, nil, 0o644)
			err = render.Export(ctx, p, render.Request{Options: options, Output: output, Overwrite: true,
				Log: func(string) {}, Run: media.Execute(func(float64, string) {})})
			raw, _ := os.ReadFile(log)
			if text(err) != c.Error {
				t.Fatalf("错误\n  Python %s\n  Go     %s", c.Error, text(err))
			}
			// 查编码器、关键帧、照片尺寸的结果会记住，两版查的时机不同，不算在内
			export := func(lines []string) string {
				return tidy(strings.Join(slices.DeleteFunc(lines, func(line string) bool {
					return strings.HasSuffix(line, "-encoders") || strings.HasSuffix(line, "framecrc\x1f-") || strings.HasSuffix(line, "/still.png")
				}), "\n"))
			}
			exact(t, "命令", strings.ReplaceAll(export(c.Commands), "/py-", "/go-"),
				export(strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")))
			hardware := strings.Contains(string(raw), "videotoolbox")
			got := film(t, output)
			t.Logf("成片相同 %t，硬件编码 %t", slices.Equal(got, c.Film), hardware)
			if !hardware { // 硬件编码器每次的结果可能不同
				exact(t, "成片", strings.Join(c.Film, "\n"), strings.Join(got, "\n"))
			}
		})
	}
}

func film(t *testing.T, path string) []string {
	ctx := context.Background()
	hashes, err := media.Output(ctx, "", "ffmpeg", "-v", "error", "-i", path, "-map", "0", "-c", "copy",
		"-f", "streamhash", "-hash", "md5", "-")
	if err != nil {
		t.Fatal(err)
	}
	packets, err := media.Output(ctx, "", "ffprobe", "-v", "error", "-show_entries",
		"packet=stream_index,pts_time,dts_time,size,flags", "-of", "csv=p=0", path)
	if err != nil {
		t.Fatal(err)
	}
	return append(strings.Fields(string(hashes)), fmt.Sprintf("%x", md5.Sum(packets)), "")
}
