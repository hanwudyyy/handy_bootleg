package parity

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

// edited 是一串编辑操作，和 Python 版每一步之后的状态。
type edited struct {
	Project string
	Steps   []struct {
		Op     []any
		Result string
		State  map[string]any
	}
}

func TestEdit(t *testing.T) {
	files, _ := filepath.Glob(filepath.Join(os.Getenv("BOOTLEG_PARITY"), "ops-*.json"))
	if os.Getenv("BOOTLEG_PARITY") == "" || len(files) == 0 {
		t.Skip("没有用例")
	}
	for _, file := range files {
		for name, c := range cases[edited](t, strings.TrimSuffix(filepath.Base(file), ".json")) {
			t.Run(name, func(t *testing.T) {
				t.Parallel()
				ctx := context.Background()
				p, err := project.Load(ctx, c.Project)
				if err != nil {
					t.Fatal(err)
				}
				loaded := p.Text()
				p.Check()
				for i, step := range c.Steps {
					var result string
					if step.Op[0] == "reload" {
						p, err = project.Parse(ctx, c.Project, loaded, p.Files())
						if err == nil {
							p, err = project.Load(ctx, c.Project)
						}
					} else {
						result, err = edit(ctx, p, step.Op)
					}
					if err != nil {
						result = "错误：" + err.Error()
					}
					step.Result = cached.ReplaceAllString(step.Result, "")
					if raw, _ := json.Marshal(step.Op); !alike(step.Result, result) {
						t.Fatalf("第 %d 步 %s\n  Python %s\n  Go     %s", i+1, raw, step.Result, result)
					}
					want, _ := json.MarshalIndent(step.State, "", " ")
					got, _ := json.MarshalIndent(state(ctx, p), "", " ")
					if a, b := strings.ReplaceAll(string(want), `\n`, "\n"), strings.ReplaceAll(string(got), `\n`, "\n"); !alike(a, b) {
						t.Logf("第 %d 步 %v", i+1, step.Op)
						same(t, a, b, 0.0002)
						t.FailNow()
					}
				}
			})
		}
	}
}

// cached 是沿用上次结果的提示，取决于有没有缓存，不比较。
var cached = regexp.MustCompile(`(?m)^比对 .*\n?`)

// alike 与 same 的标准相同，只是不报告。
func alike(want, got string) bool {
	return want == got || differences(want, got, 0.0002) == nil
}

func edit(ctx context.Context, p *project.Project, op []any) (string, error) {
	word := func(i int) string { return op[i].(string) }
	num := func(i int) float64 { return op[i].(float64) }
	switch word(0) {
	case "adjust":
		var a project.Adjustment
		for key, value := range op[2].(map[string]any) {
			v, _ := value.(float64)
			switch {
			case key == "gain" && value == "auto":
				a.AutoGain = true
			case key == "gain":
				a.Gain = &v
			case key == "left":
				a.Left = &v
			case key == "right":
				a.Right = &v
			case value == "auto":
				a.AutoBalance = true
			default:
				a.NoBalance = true
			}
		}
		return "", p.Adjust(ctx, word(1), a)
	case "place", "move", "remove":
		c, err := p.Find(word(1))
		if err != nil {
			return "", err
		}
		switch word(0) {
		case "place":
			c.Place(num(2))
		case "move":
			p.Move(c, int(num(2)))
		default:
			p.Remove(c)
		}
		return "", nil
	case "gap":
		return "", p.SetGap(ctx, word(1), int(num(2)))
	case "picture":
		return "", p.ChangePicture(num(1), word(2))
	case "switch":
		at, err := p.Switch(ctx, num(1), int(num(2)))
		return fmt.Sprintf("%.5f", at), err
	case "in":
		at, err := p.MarkIn(ctx, num(1))
		return fmt.Sprintf("%.5f", at), err
	case "out":
		at, err := p.MarkOut(num(1))
		return fmt.Sprintf("%.5f", at), err
	case "unmark":
		if len(p.Picks) > 0 {
			p.Unmark(int(num(1)))
		}
		return "", nil
	case "edge":
		at, err := p.MoveEdge(ctx, project.Edge{Kind: slices.Index(edgeKinds, word(1)), Index: int(num(2))}, num(3))
		return fmt.Sprintf("%.5f", at), err
	case "encode":
		if p.Export.Video != nil {
			p.Export.Video = nil
		} else {
			video := compress.DefaultVideo()
			video.Codec, video.Software = "h264", true
			p.Export.Video = &video
		}
		return "", nil
	case "unswitch":
		p.Unswitch(num(1))
		return "", nil
	}
	var log []string
	err := p.Realign(ctx, project.Report{Log: func(text string) {
		if !strings.HasPrefix(text, "分析") && !strings.HasPrefix(text, "比对") {
			log = append(log, text)
		}
	}})
	return strings.Join(log, "\n"), err
}

// edgeKinds 是 Python 版的写法。
var edgeKinds = []string{project.EdgeIn: "in", project.EdgeOut: "out", project.EdgePart: "part"}

func state(ctx context.Context, p *project.Project) map[string]any {
	out := map[string]any{"text": p.Text()}
	put := func(name string, value any, err error) {
		if out[name] = value; err != nil {
			out[name] = "错误：" + err.Error()
		}
	}
	round := func(x float64) float64 { return number.Round(x, 5) }
	err := p.Check()
	put("check", "", err)
	if err != nil {
		return out
	}
	out["text"] = p.Text()
	scenes, err := p.Scenes(ctx)
	list := []any{}
	for _, s := range scenes {
		list = append(list, []any{round(s.Start), round(s.End), s.Video, s.Clip.Name()})
	}
	put("scenes", list, err)
	visuals, err := p.Visuals(ctx)
	list = []any{}
	for _, v := range visuals {
		list = append(list, []any{round(v.Start), round(v.End), v.Picture})
	}
	put("visuals", list, err)
	parts, err := p.Parts(ctx)
	list = []any{}
	for _, x := range parts {
		video := 0
		if x.Scene != nil {
			video = x.Scene.Video
		}
		list = append(list, []any{round(x.Start), round(x.End), video, x.Picture})
	}
	put("parts", list, err)
	edges, err := p.Edges(ctx)
	list = []any{}
	for _, e := range edges {
		list = append(list, []any{round(e.Time), edgeKinds[e.Kind], e.Index})
	}
	put("edges", list, err)
	list = []any{}
	for _, f := range p.PickFiles(p.DefaultOutput()) {
		list = append(list, f.Path)
	}
	out["files"] = list
	list = []any{}
	for _, track := range p.Tracks() {
		loud, err := p.Loudness(ctx, track, p.End()*0.1037, p.End()*0.7519, 53)
		if err != nil {
			put("loud", nil, err)
			return out
		}
		sum := 0.0
		for _, x := range loud {
			sum += x
		}
		list = append(list, number.Round(sum, 4))
	}
	out["loud"] = list
	out["sizes"] = append([]string{p.ChosenSize()}, p.Sizes()...)
	yes := map[bool]string{true: "True", false: "False"} // Python 的写法
	out["sound"] = []string{p.Sound(), p.Format(), p.Extension(), yes[p.SoundOnly()], yes[p.CutOnly()], p.DefaultOutput()}
	list = []any{}
	if p.HasVideo() {
		for _, c := range p.Converted() {
			list = append(list, c.Name()+" "+render.Difference(c, p.Reference()))
		}
	}
	out["converted"] = list
	list = []any{}
	for _, track := range p.Tracks() {
		s, err := p.Summary(ctx, track)
		if err != nil {
			put("levels", nil, err)
			return out
		}
		peak, _ := p.PeakAfter(ctx, track)
		peaks, clipped, err := p.Envelope(ctx, track, p.End()*0.1037, p.End()*0.3519, 37)
		sum, count := 0.0, 0
		for i, x := range peaks {
			sum += x[0] + x[1]
			if clipped[i] {
				count++
			}
		}
		if err != nil || math.IsNaN(sum) {
			put("levels", nil, err)
			return out
		}
		list = append(list, []any{track, number.Round(peak, 4), number.Round(s.Difference, 4), len(s.Clipped),
			len(s.Spots()), number.Round(sum, 4), count})
	}
	out["levels"] = list
	return out
}
