package project

import (
	"cmp"
	"context"
	"fmt"
	"math"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/number"
)

// Shortest 是成片、选段、一张画面最短的秒数。
const Shortest = 0.1

const (
	errOrder = lang.Error("开始须早于结束")
	errStuck = lang.Error("已到边界，不能继续移动")
)

// ceil 进位到毫秒，免得比关键帧早一点点而退到前一个。
func ceil(seconds float64) float64 { return math.Ceil(seconds*1000-0.0005) / 1000 }

// Stamp 是写进导出范围的时间，如 1:02:03.500。
func Stamp(seconds float64) string {
	ms := number.Int(number.Round(seconds, 3) * 1000)
	hours, minutes, rest := ms/3600000, ms/60000%60, float64(ms%60000)/1000
	if hours > 0 {
		return fmt.Sprintf("%d:%02d:%06.3f", hours, minutes, rest)
	}
	return fmt.Sprintf("%d:%06.3f", minutes, rest)
}

// encoded 表示导出时要重新编码，画面可以从任意位置开始。
func (p *Project) encoded(c *Clip) bool {
	return p.Export.Video != nil || c.Look() != p.Reference().Look()
}

// ---- 裁切开头结尾 ----

// Range 是成片在时间线上的开始和结束；素材变了、保存的范围不再成立时为全长。有选段时从第一段开头到最后一段结尾。
func (p *Project) Range() (start, end float64) {
	if n := len(p.Picks); n > 0 {
		return p.Picks[0].Start, p.Picks[n-1].End
	}
	end = p.End()
	if p.Export.Start != "" {
		start, _ = ParseTime(p.Export.Start)
	}
	if p.Export.End != "" {
		if t, err := ParseTime(p.Export.End); err == nil {
			end = min(t, end)
		}
	}
	if start < end {
		return start, end
	}
	return 0, p.End()
}

// Part 是成片的一段：视频源的画面，或者 Scene 为空时的图片，Picture 为空是黑场。
type Part struct {
	Start, End float64
	Scene      *Scene
	Picture    string
}

// Parts 是成片依次的每一段，已按导出范围裁好。
func (p *Project) Parts(ctx context.Context) ([]Part, error) {
	scenes, err := p.Scenes(ctx)
	if err != nil {
		return nil, err
	}
	visuals, err := p.Visuals(ctx)
	if err != nil {
		return nil, err
	}
	var parts []Part
	for i, s := range scenes {
		parts = append(parts, Part{s.Start, s.End, &scenes[i], ""})
	}
	for _, v := range visuals {
		parts = append(parts, Part{v.Start, v.End, nil, v.Picture})
	}
	start, end := p.Range()
	parts = slices.DeleteFunc(parts, func(x Part) bool { return !(x.Start < end-0.001 && x.End > start+0.001) })
	for i := range parts {
		parts[i].Start, parts[i].End = max(parts[i].Start, start), min(parts[i].End, end)
	}
	slices.SortStableFunc(parts, func(a, b Part) int { return cmp.Compare(a.Start, b.Start) })
	return parts, nil
}

// TrimStart 让成片从 time 开始；原样复制时挪到最近的关键帧。返回实际的开始时间。
func (p *Project) TrimStart(ctx context.Context, time float64) (float64, error) {
	_, end := p.Range()
	start, err := p.entry(ctx, time, 0, end)
	if err == nil {
		err = p.setRange(start, end)
	}
	start, _ = p.Range()
	return start, err
}

// TrimEnd 让成片到 time 为止，不必在关键帧上。
func (p *Project) TrimEnd(time float64) (float64, error) {
	start, _ := p.Range()
	err := p.setRange(start, time)
	_, end := p.Range()
	return end, err
}

// entry 是 [low, high) 里离 time 最近的、成片可以开始的时间；原样复制的画面要在关键帧上。
func (p *Project) entry(ctx context.Context, time, low, high float64) (float64, error) {
	scenes, err := p.Scenes(ctx)
	if err != nil {
		return 0, err
	}
	choices := []float64{time}
	if i := sceneAt(scenes, time); i >= 0 && !p.encoded(scenes[i].Clip) {
		s := scenes[i]
		before, after, err := s.Clip.aroundKeyframes(ctx, time, false)
		if err != nil {
			return 0, err
		}
		choices = []float64{s.Start}
		for _, t := range []float64{before, after} {
			if s.Start < t && t < s.End {
				choices = append(choices, t)
			}
		}
	}
	best := math.NaN()
	for _, t := range choices {
		if t = ceil(t); low <= t && t <= high-Shortest+1e-6 && time < high && !(math.Abs(t-time) >= math.Abs(best-time)) {
			best = t
		}
	}
	if math.IsNaN(best) {
		return 0, errOrder
	}
	return best, nil
}

func sceneAt(scenes []Scene, time float64) int {
	return slices.IndexFunc(scenes, func(s Scene) bool { return s.Start <= time && time < s.End })
}

// setRange 保存裁切范围。
func (p *Project) setRange(start, end float64) error {
	total := p.End()
	start, end = max(0, ceil(start)), min(end, total)
	if start > end-Shortest+1e-6 {
		return errOrder
	}
	p.Export.Start, p.Export.End = "", ""
	if start > 0 {
		p.Export.Start = Stamp(start)
	}
	if end < total-0.001 {
		p.Export.End = Stamp(end)
	}
	return nil
}

// ---- 选段：只标过一处时就是导出范围，标到第二处才成为选段 ----

// MarkIn 从 time 开始一段：在某一段里面时改它的开头，在外面时新开一段，到下一段或结尾为止。返回实际的时间。
func (p *Project) MarkIn(ctx context.Context, time float64) (float64, error) {
	picks := slices.Clone(p.Picks)
	if len(picks) == 0 {
		start, end := p.Range()
		if time < end || end >= p.End() {
			return p.TrimStart(ctx, time)
		}
		picks = []Pick{{Start: start, End: end}}
	}
	inside := slices.IndexFunc(picks, func(k Pick) bool { return k.Start <= time && time < k.End })
	low, high := 0.0, p.End()
	for i, k := range picks {
		if i != inside && k.End <= time {
			low = max(low, k.End)
		}
		if k.Start > time {
			high = min(high, k.Start)
		}
	}
	if inside >= 0 {
		high = picks[inside].End
	}
	start, err := p.entry(ctx, time, low, high)
	if err != nil {
		return 0, err
	}
	if inside >= 0 {
		picks[inside].Start = start
	} else {
		p.Export.Start, p.Export.End = "", ""
		picks = append(picks, Pick{Start: start, End: high})
		sortPicks(picks)
	}
	p.Picks = picks
	return start, nil
}

// MarkOut 到 time 为止：改它所在的一段的结尾；在两段之间时改前一段的。
func (p *Project) MarkOut(time float64) (float64, error) {
	if len(p.Picks) == 0 {
		return p.TrimEnd(time)
	}
	at := -1
	for i, k := range p.Picks {
		if k.Start <= time {
			at = i
		}
	}
	if at < 0 || time < p.Picks[at].Start+Shortest-1e-6 {
		return 0, errOrder
	}
	p.Picks[at].End = min(time, p.End())
	return p.Picks[at].End, nil
}

// Unmark 去掉第 index 个选段；只剩一段时变回导出范围。
func (p *Project) Unmark(index int) {
	p.Picks = slices.Delete(slices.Clone(p.Picks), index, index+1)
	p.tidyPicks()
}

// tidyPicks 在素材变了以后，截短或去掉超出总长的选段。
func (p *Project) tidyPicks() {
	end := p.End()
	var picks []Pick
	for _, k := range p.Picks {
		if k.Start, k.End = max(0, k.Start), min(k.End, end); k.End-k.Start > Shortest-1e-6 {
			picks = append(picks, k)
		}
	}
	p.Picks = picks
	if len(picks) == 1 {
		p.Picks = nil
		p.setRange(picks[0].Start, picks[0].End)
	}
}

func sortPicks(picks []Pick) {
	slices.SortStableFunc(picks, func(a, b Pick) int { return cmp.Compare(a.Start, b.Start) })
}

// Split 表示导出时每个选段一个文件。
func (p *Project) Split() bool { return len(p.Picks) > 0 && !p.Export.Merge }

// PickFile 是一个选段和它的输出文件。
type PickFile struct {
	Pick
	Path string
}

var slashes = regexp.MustCompile(`[/:]+`)
var forbidden = regexp.MustCompile(`[<>:"/\\|?*\x00-\x1f]+`)

func pickName(number, name string, windows bool) string {
	bad := slashes
	if windows {
		bad = forbidden
	}
	runes := []rune(bad.ReplaceAllString(name, "-"))
	// 编号也让 CON、NUL 等设备名不会单独成为文件名。
	result := strings.TrimSpace(number + " " + string(runes[:min(len(runes), 80)]))
	if windows {
		result = strings.TrimRight(result, " .")
	}
	return result
}

// PickFiles 是每个选段一个文件时各自的路径：放在与 output 同名的文件夹里，编号加名称。
func (p *Project) PickFiles(output string) (files []PickFile) {
	ext := filepath.Ext(output)
	folder := strings.TrimSuffix(output, ext)
	for i, k := range p.Picks {
		name := pickName(p.PickNumber(i), k.Name, filepath.Separator == '\\')
		files = append(files, PickFile{k, filepath.Join(folder, name+ext)})
	}
	return files
}

// PickNumber 是第 i 个选段的编号，至少两位。
func (p *Project) PickNumber(i int) string {
	return fmt.Sprintf("%0*d", max(2, len(strconv.Itoa(len(p.Picks)))), i+1)
}

// ---- 微调边界 ----

// 边界的种类：开头和结尾属于选段，没有选段时属于成片；换画面是 Parts 里除第一段以外各段的开头。
const (
	EdgeIn = iota
	EdgeOut
	EdgePart
)

// Edge 是可以停留和微调的边界；Index 是第几个选段，或 Parts 里的第几段。
type Edge struct {
	Time        float64
	Kind, Index int
}

// Edges 是全部边界，按时间排列。
func (p *Project) Edges(ctx context.Context) (edges []Edge, err error) {
	parts, err := p.Parts(ctx)
	if err != nil {
		return nil, err
	}
	picks := p.Picks
	if len(picks) == 0 {
		start, end := p.Range()
		picks = []Pick{{Start: start, End: end}}
	}
	for i, k := range picks {
		edges = append(edges, Edge{k.Start, EdgeIn, i}, Edge{k.End, EdgeOut, i})
	}
	for i, x := range parts {
		if i > 0 {
			edges = append(edges, Edge{x.Start, EdgePart, i})
		}
	}
	order := [...]int{EdgeIn: 1, EdgeOut: 0, EdgePart: 2}
	slices.SortStableFunc(edges, func(a, b Edge) int {
		return cmp.Or(cmp.Compare(a.Time, b.Time), order[a.Kind]-order[b.Kind])
	})
	return edges, nil
}

// MoveEdge 把边界移动 step 秒，返回新的时间。原样复制的画面移到那附近的关键帧，至少移动一个。
func (p *Project) MoveEdge(ctx context.Context, e Edge, step float64) (float64, error) {
	start, end := p.Range()
	switch {
	case e.Kind == EdgePart:
		return p.nudge(ctx, e.Index, step)
	case len(p.Picks) == 0 && e.Kind == EdgeIn:
		if step < 0 && start == 0 {
			return 0, errStuck
		}
		time, err := p.shift(ctx, start, step)
		if err == nil {
			err = p.setRange(time, end)
		}
		start, _ = p.Range()
		return start, err
	case len(p.Picks) == 0:
		if step > 0 && end >= p.End() {
			return 0, errStuck
		}
		return p.TrimEnd(end + step)
	}
	k := &p.Picks[e.Index]
	target, low, high, time := &k.Start, 0.0, k.End-Shortest, 0.0
	if e.Kind == EdgeIn {
		if e.Index > 0 {
			low = p.Picks[e.Index-1].End
		}
		moved, err := p.shift(ctx, k.Start, step)
		if err != nil {
			return 0, err
		}
		time = ceil(moved)
	} else {
		target, low, high, time = &k.End, k.Start+Shortest, p.End(), k.End+step
		if e.Index+1 < len(p.Picks) {
			high = p.Picks[e.Index+1].Start
		}
		if step > 0 && k.End < high {
			time = min(time, high)
		}
	}
	if !(low-1e-6 <= time && time <= high+1e-6) || time == *target {
		return 0, errStuck
	}
	*target = time
	return time, nil
}

// nudge 把 Parts 里第 n 段（不是第一段）的开头移动 step 秒：移动的是切换点；一路素材本来的起止不能移动。
func (p *Project) nudge(ctx context.Context, n int, step float64) (float64, error) {
	parts, err := p.Parts(ctx)
	if err != nil {
		return 0, err
	}
	at := parts[n]
	if !p.HasVideo() {
		time := at.Start + step
		if parts[n-1].Start+Shortest-1e-6 < time && time < at.End-Shortest+1e-6 {
			if i := slices.IndexFunc(p.Pictures, func(x Picture) bool { return x.Start == at.Start }); i >= 0 {
				p.Pictures[i].Start = time
				return time, nil
			}
		}
	} else if at.Scene != nil {
		time, err := p.step(ctx, at.Scene.Clip, at.Scene.Start, step, true)
		if err != nil {
			return 0, err
		}
		if !math.IsNaN(time) {
			if ok, err := p.moveCut(ctx, at.Scene.Start, time); ok || err != nil {
				return time, err
			}
		}
	}
	return 0, errStuck
}

// step 是从 time 移动 step 秒以后的位置；原样复制的画面取那附近的关键帧，至少移动一个。没有更多关键帧时为 NaN。
func (p *Project) step(ctx context.Context, c *Clip, time, step float64, joined bool) (float64, error) {
	if p.encoded(c) {
		return time + step, nil
	}
	aim, from := min(max(time+step, c.Position), c.End()), time
	if step < 0 {
		from -= 0.002
	}
	best := math.NaN()
	for _, x := range []float64{aim, from} {
		before, after, err := c.aroundKeyframes(ctx, x, joined)
		if err != nil {
			return 0, err
		}
		for _, t := range []float64{before, after} {
			if (t-time)*step > 0 && math.Abs(t-time) > 0.002 && !(math.Abs(t-aim) >= math.Abs(best-aim)) {
				best = t
			}
		}
	}
	return best, nil
}

// shift 是成片的开头从 start 移动 step 秒以后的位置；一次最多移到所在画面的头尾。
func (p *Project) shift(ctx context.Context, start, step float64) (float64, error) {
	scenes, err := p.Scenes(ctx)
	if err != nil {
		return 0, err
	}
	i := slices.IndexFunc(scenes, func(s Scene) bool {
		if step > 0 {
			return s.Start <= start && start < s.End
		}
		return s.Start < start-0.001 && start-0.001 <= s.End
	})
	if i < 0 {
		return start + step, nil
	}
	s := scenes[i]
	time, err := p.step(ctx, s.Clip, start, step, false)
	if step > 0 {
		if math.IsNaN(time) {
			time = s.End
		}
		return min(time, s.End), err
	}
	if math.IsNaN(time) {
		time = 0
	}
	return max(time, s.Start), err
}

// moveCut 把 start 处的换画面挪到 time，其他段落都不变；做不到则什么也不改，返回 false。
func (p *Project) moveCut(ctx context.Context, start, time float64) (bool, error) {
	before, err := p.Scenes(ctx)
	if err != nil {
		return false, err
	}
	n := slices.IndexFunc(before, func(s Scene) bool { return s.Start == start })
	if n < 1 {
		return false, nil
	}
	scene, last := before[n], before[n-1]
	if start-last.End >= Gap || !(last.Start+0.001 < time && time < scene.End-0.001) {
		return false, nil
	}
	old := p.Cuts
	var near []int
	for i, c := range old {
		if c.Video == scene.Video && last.Start < c.Start && c.Start < scene.End {
			near = append(near, i)
		}
	}
	slices.SortStableFunc(near, func(a, b int) int {
		return cmp.Compare(math.Abs(old[a].Start-start), math.Abs(old[b].Start-start))
	})
	var tries [][]Cut
	for _, i := range near {
		tries = append(tries, slices.Delete(slices.Clone(old), i, i+1))
	}
	// 没有切换点、自动换过来的：补上切换点，这一段之后仍按原来的选择
	wanted, extra := 1, slices.Clone(old)
	if i := p.CutAt(start); i >= 0 {
		wanted = old[i].Video
	}
	if time > start {
		extra = append(extra, Cut{start, last.Video})
	}
	if scene.Video != wanted && n+1 < len(before) &&
		!slices.ContainsFunc(old, func(c Cut) bool { return start < c.Start && c.Start <= scene.End }) {
		extra = append(extra, Cut{scene.End, wanted})
	}
	for _, cuts := range append(tries, extra) {
		p.Cuts = append(cuts, Cut{time, scene.Video})
		p.tidyCuts()
		after, err := p.Scenes(ctx)
		if err != nil {
			p.Cuts = old
			return false, err
		}
		same := len(after) == len(before) && time-after[n-1].End < 0.05
		for i := 0; same && i < len(after); i++ {
			at := before[i].Start
			if i == n {
				at = time
			}
			same = after[i].Clip == before[i].Clip && math.Abs(after[i].Start-at) < 0.002
		}
		if same {
			return true, nil
		}
	}
	p.Cuts = old
	return false, nil
}

func checkPicks(picks []Pick) error {
	for i, k := range picks {
		if k.End <= k.Start || i+1 < len(picks) && picks[i+1].Start < k.End-1e-6 {
			return lang.Error("[[pick]] 的 end 须晚于 start，各段不能重叠")
		}
	}
	return nil
}
