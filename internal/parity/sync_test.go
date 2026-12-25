package parity

import (
	"context"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

type synced struct {
	Video, Audio string
	Options      struct {
		Output       string
		Offset       *float64 `json:"offset_ms"`
		Start, End   *float64
		KeepOriginal bool `json:"keep_original"`
		FixDrift     bool `json:"fix_drift"`
		Force        bool
	}
	Log   []string
	Error string
}

func TestSync(t *testing.T) {
	for name, c := range cases[synced](t, "sync") {
		t.Run(name, func(t *testing.T) {
			o := c.Options
			var log []string
			r := render.Request{Output: o.Output, Force: o.Force, DryRun: true, Log: func(line string) { log = append(log, clean(line)) }}
			if r.End = math.Inf(1); o.End != nil {
				r.End = *o.End
			}
			if o.Start != nil {
				r.Start = *o.Start
			}
			err := render.Sync(context.Background(), render.SyncRequest{Video: c.Video, Audio: c.Audio, Offset: o.Offset,
				KeepOriginal: o.KeepOriginal, FixDrift: o.FixDrift}, r)
			c.Log = slices.DeleteFunc(c.Log, func(line string) bool { return strings.HasPrefix(line, "测量") })
			if len(c.Log) > 1 && strings.HasPrefix(c.Log[1], "置信度  低") { // 两个文件不重叠，算出的偏移没有意义
				c.Error, err, c.Log, log = c.Error[:min(20, len(c.Error))], media.Errorf("%s", text(err)[:min(20, len(text(err)))]), c.Log[:2], log[:2]
			}
			same(t, c.Error, text(err), 0.0002)
			same(t, strings.Join(c.Log, "\n"), strings.Join(log, "\n"), 0.0002)
		})
	}
}

type listened struct {
	Project, Text string
	Kind          string
	A             any    // 试听：音轨；预览：起点
	B             string // 试听：只听的文件；预览：音轨
	Log, Commands []string
	Player        []string
	Error         string
}

var listenFolder = regexp.MustCompile(`/[^ \x1f]*/(listen[^/]*|\d+)/`)

func TestListen(t *testing.T) {
	file := os.Getenv("FFLOG")
	if file == "" {
		t.Skip("没有设置 FFLOG")
	}
	ctx := context.Background()
	for name, c := range cases[listened](t, "listen") {
		t.Run(name, func(t *testing.T) {
			p, err := project.Load(ctx, c.Project)
			if err == nil {
				err = p.Check()
			}
			if err == nil {
				err = p.MeasureAll(ctx, project.Report{})
			}
			if err != nil {
				t.Fatal(err)
			}
			var log, player []string
			keep := func(line string) { log = append(log, line) }
			folder := t.TempDir()
			os.WriteFile(file, nil, 0o644)
			if c.Kind == "check" {
				track, _ := c.A.(string)
				var only *project.Clip
				if c.B != "" {
					if only, err = p.Find(c.B); err != nil {
						t.Fatal(err)
					}
				}
				player, err = render.Check(ctx, p, folder, track, only, keep)
			} else {
				player, err = render.Preview(ctx, p, folder, c.A.(float64), 8, render.Request{Options: render.Options{Audio: c.B},
					Log: keep, Run: media.Execute(func(float64, string) {})})
			}
			exact(t, "错误", c.Error, text(err))
			exact(t, "消息", strings.Join(c.Log, "\n"), strings.Join(log, "\n"))
			raw, _ := os.ReadFile(file)
			tidy := func(lines []string) string {
				lines = slices.DeleteFunc(lines, func(l string) bool { return strings.HasSuffix(l, "-encoders") || strings.HasSuffix(l, "framecrc\x1f-") })
				return listenFolder.ReplaceAllString(changing.ReplaceAllString(strings.Join(lines, "\n"), ""), "")
			}
			exact(t, "命令", tidy(c.Commands), tidy(strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")))
			if len(player) > 0 && len(c.Player) > 0 {
				player[len(player)-1] = filepath.Base(player[len(player)-1])
				c.Player[len(c.Player)-1] = filepath.Base(c.Player[len(c.Player)-1])
			}
			exact(t, "播放", strings.Join(c.Player, "\n"), strings.Join(player, "\n"))
		})
	}
}
