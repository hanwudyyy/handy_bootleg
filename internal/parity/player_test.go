package parity

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"testing"

	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

type watched struct {
	Project, Text string
	Wants         []struct {
		Audio string
		Mix   [][2]any
		Fill  bool
		Lower float64
		Sound [][2]string
		List  string
	}
}

var stillName = regexp.MustCompile(`<still-\d+\.mp4>`)

// TestPlayer 核对常驻播放器的播放列表和滤镜；BOOTLEG_PLAYER 是用例文件的名字。
func TestPlayer(t *testing.T) {
	kind := os.Getenv("BOOTLEG_PLAYER")
	if kind == "" {
		t.Skip("没有设置 BOOTLEG_PLAYER")
	}
	ctx := context.Background()
	for name, c := range cases[watched](t, kind) {
		t.Run(name, func(t *testing.T) {
			p, err := project.Load(ctx, c.Project)
			if err == nil {
				p, err = project.Parse(ctx, c.Project, c.Text, p.Files())
			}
			if err == nil {
				err = p.Check()
			}
			if err == nil {
				err = p.MeasureAll(ctx, project.Report{})
			}
			if err != nil {
				t.Fatal(err)
			}
			folder, _ := filepath.EvalSymlinks(t.TempDir())
			ours := regexp.MustCompile(`%\d+%` + regexp.QuoteMeta(folder) + `/([^,]+)`)
			for _, w := range c.Wants {
				o := render.Options{Audio: w.Audio, Fill: w.Fill}
				for _, g := range w.Mix {
					o.Mix = append(o.Mix, project.Gain{Track: g[0].(string), DB: g[1].(float64)})
				}
				label := fmt.Sprintf("%s 补原声 %t", w.Audio, w.Fill)
				list, err := render.Playlist(ctx, p, folder, w.Fill, o.Mix)
				if err != nil {
					t.Fatal(err)
				}
				names := map[string]string{}
				list = stillName.ReplaceAllStringFunc(ours.ReplaceAllString(list, "<$1>"), func(s string) string {
					if names[s] == "" {
						names[s] = fmt.Sprintf("<still %d>", len(names))
					}
					return names[s]
				})
				exact(t, label+"的播放列表", w.List, list)
				sound, lower, err := render.Listening(ctx, p, o)
				if err != nil {
					t.Fatal(err)
				}
				want, got := "", ""
				for _, x := range w.Sound {
					want += x[0] + " " + x[1] + "\n"
				}
				for _, x := range sound {
					got += x.Name + " " + x.Filter + "\n"
				}
				same(t, want, got, 2e-7) // 用例里的增益没有取整，工程文件里的取整过
				same(t, fmt.Sprintf("%.5f", w.Lower), fmt.Sprintf("%.5f", lower), 2e-5)
			}
		})
	}
}
