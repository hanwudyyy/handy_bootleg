package project

import (
	"cmp"
	"context"
	"math"
	"path/filepath"
	"slices"

	"handy_bootleg/internal/media"
)

// Scene 是成片里连续的一段画面：第 Video 路的 Clip，占时间线 [Start, End)。
type Scene struct {
	Start, End float64
	Video      int
	Clip       *Clip
}

// Whole 表示整个文件都用上，没有从中间切开。
func (s Scene) Whole() bool { return s.Start == s.Clip.Position && s.End == s.Clip.End() }

// CutAt 是 time 处生效的切换点的序号；没有则为 -1，用视频1。
func (p *Project) CutAt(time float64) int {
	best := -1
	for i, c := range p.Cuts {
		if c.Start <= time+1e-6 && (best < 0 || c.Start > p.Cuts[best].Start) {
			best = i
		}
	}
	return best
}

// Scenes 是成片的画面，按时间排列。
//
// 每一刻用切换点指定的那一路；它没有画面时，按 1 到 4 的顺序用有画面的。
// 从文件中间接入时只能从关键帧开始，前一段就用到那个关键帧为止。
func (p *Project) Scenes(ctx context.Context) ([]Scene, error) {
	lanes := p.Lanes()
	var out []Scene
	if len(lanes) < 2 {
		for _, lane := range lanes {
			for _, c := range lane.Clips {
				out = append(out, Scene{c.Position, c.End(), lane.Number, c})
			}
		}
		return out, nil
	}
	until := map[*Clip]float64{} // 每个文件可以用到什么时候；同一路里很短的间隙停在上一帧，不切走
	var times []float64
	for _, lane := range lanes {
		for i, c := range lane.Clips {
			until[c] = c.End()
			if i+1 < len(lane.Clips) && lane.Clips[i+1].Position-c.End() < Gap {
				until[c] = lane.Clips[i+1].Position
			}
			times = append(times, c.Position, until[c])
		}
	}
	for _, c := range p.Cuts {
		times = append(times, c.Start)
	}
	slices.Sort(times)
	times = slices.Compact(times)

	var wanted []Scene
	for i, b := range times[1:] {
		a, first := times[i], 1
		if cut := p.CutAt(a); cut >= 0 {
			first = p.Cuts[cut].Video
		}
		order := slices.Clone(lanes)
		slices.SortStableFunc(order, func(x, y Lane) int {
			switch first {
			case x.Number:
				return -1
			case y.Number:
				return 1
			}
			return x.Number - y.Number
		})
		for _, lane := range order {
			k := slices.IndexFunc(lane.Clips, func(c *Clip) bool { return c.Position <= a && a < until[c] })
			if k < 0 {
				continue
			}
			if n := len(wanted) - 1; n >= 0 && wanted[n].Clip == lane.Clips[k] && wanted[n].End == a {
				wanted[n].End = b
			} else {
				wanted = append(wanted, Scene{a, b, lane.Number, lane.Clips[k]})
			}
			break
		}
	}

	standard := p.Reference().Look()
	for _, scene := range wanted {
		var last *Scene
		if n := len(out) - 1; n >= 0 && out[n].End >= scene.Start-1e-6 {
			last = &out[n]
		}
		if last != nil && last.Clip == scene.Clip { // 中间那段太短，没能切走
			last.End = scene.End
			continue
		}
		if scene.Start > scene.Clip.Position && scene.Clip.Look() == standard {
			// 前一段最多能往后延长到 spare，往前不能退过它的开头
			spare, floor := scene.Start, scene.Start-0.001
			if last != nil {
				spare, floor = until[last.Clip], max(last.Start, scene.Start-early)
			}
			before, after, err := scene.Clip.aroundKeyframes(ctx, scene.Start)
			if err != nil {
				return nil, err
			}
			choices := slices.DeleteFunc([]float64{before, after}, func(t float64) bool {
				return !(floor < t && t < scene.End)
			})
			if len(choices) == 0 {
				if last != nil {
					last.End = min(spare, scene.End)
				}
				continue
			}
			if within := slices.DeleteFunc(slices.Clone(choices), func(t float64) bool { return t > spare+1e-6 }); len(within) > 0 {
				choices = within
			}
			near := choices[0]
			for _, t := range choices[1:] {
				if math.Abs(t-scene.Start) < math.Abs(near-scene.Start) {
					near = t
				}
			}
			if math.Abs(near-scene.Clip.Position) < 0.001 {
				near = scene.Clip.Position
			}
			scene.Start = near
			if last != nil {
				last.End = min(spare, scene.Start)
			}
		}
		out = append(out, scene)
	}
	for i := range out { // 很短的间隙不算在画面里
		out[i].End = min(out[i].End, out[i].Clip.End())
	}
	return out, nil
}

// Switch 从 time 起改用第 video 路视频，返回实际的切换时间（挪到了关键帧上）。
func (p *Project) Switch(ctx context.Context, time float64, video int) (float64, error) {
	for _, c := range p.Cuts { // 显示只到毫秒
		if math.Abs(c.Start-time) <= 0.001 {
			time = c.Start
			break
		}
	}
	if !slices.ContainsFunc(p.Videos[video-1], func(c *Clip) bool { return c.Position <= time && time < c.End() }) {
		return 0, media.Errorf("视频%d 在这里没有画面", video)
	}
	before, err := p.Scenes(ctx)
	if err != nil {
		return 0, err
	}
	if slices.ContainsFunc(before, func(s Scene) bool { return s.Video == video && s.Start <= time && time < s.End }) {
		return 0, media.Errorf("这里用的已经是视频%d", video)
	}
	old := p.Cuts
	p.Cuts = append(slices.DeleteFunc(slices.Clone(old), func(c Cut) bool { return c.Start == time }), Cut{time, video})
	after, err := p.Scenes(ctx)
	if err != nil {
		p.Cuts = old
		return 0, err
	}
	k := slices.IndexFunc(after, func(s Scene) bool { return s.Video == video && s.End > time })
	// 与切换点前面的画面连成了一段：不需要接入，从 time 起就是它
	joined := k >= 0 && slices.ContainsFunc(before, func(s Scene) bool { return s.Clip == after[k].Clip && s.Start == after[k].Start })
	if k < 0 || slices.Equal(after, before) || joined && after[k].Start > time {
		p.Cuts = old
		return 0, media.Errorf("视频%d 在这附近没有可以接入的关键帧", video)
	}
	if !joined {
		time = after[k].Start
	}
	p.Cuts[len(p.Cuts)-1].Start = time
	p.tidyCuts()
	return time, nil
}

// Unswitch 取消 time 处生效的切换点，前一段延续下来。
func (p *Project) Unswitch(time float64) {
	if i := p.CutAt(time); i >= 0 {
		p.Cuts = slices.Delete(slices.Clone(p.Cuts), i, i+1)
		p.tidyCuts()
	}
}

// tidyCuts 按时间排好；与前一个切换点相同的已经多余。
func (p *Project) tidyCuts() {
	cuts := slices.Clone(p.Cuts)
	slices.SortStableFunc(cuts, func(a, b Cut) int { return cmp.Compare(a.Start, b.Start) })
	p.Cuts = nil
	before := 1
	for _, c := range cuts {
		if c.Video != before {
			p.Cuts = append(p.Cuts, c)
		}
		before = c.Video
	}
}

// Span 是时间线上的一段。
type Span struct{ Start, End float64 }

// GapList 是画面空档。没有视频时不算空档。
func (p *Project) GapList(ctx context.Context) (gaps []Span, err error) {
	scenes, err := p.Scenes(ctx)
	for i := range max(0, len(scenes)-1) {
		if a, b := scenes[i].End, scenes[i+1].Start; b-a >= Gap {
			gaps = append(gaps, Span{a, b})
		}
	}
	return gaps, err
}

// imagePath 把工程里写的图片变成路径；黑场为空。
func (p *Project) imagePath(value string) string {
	if value == Black {
		return ""
	}
	return join(p.Folder(), value)
}

// GapPicture 是第 number 个空档（从 1 开始）的图片路径；黑场为空。
func (p *Project) GapPicture(number int) string {
	if value, ok := p.Gaps[number]; ok {
		return p.imagePath(value)
	}
	return p.imagePath(p.Gap)
}

// Visual 是可以换图片的一段；Picture 为空表示黑场。
type Visual struct {
	Start, End float64
	Picture    string
}

// Visuals 是可以换图片的部分：有视频时是各个空档，没有时是全部画面。
func (p *Project) Visuals(ctx context.Context) (out []Visual, err error) {
	if p.HasVideo() {
		gaps, err := p.GapList(ctx)
		for i, g := range gaps {
			out = append(out, Visual{g.Start, g.End, p.GapPicture(i + 1)})
		}
		return out, err
	}
	p.sortPictures()
	end := p.End()
	for i, x := range p.Pictures {
		if x.Start >= end {
			continue
		}
		until := end
		if i+1 < len(p.Pictures) {
			until = min(end, p.Pictures[i+1].Start)
		}
		out = append(out, Visual{x.Start, until, p.imagePath(x.Image)})
	}
	return out, nil
}

func (p *Project) sortPictures() {
	slices.SortStableFunc(p.Pictures, func(a, b Picture) int { return cmp.Compare(a.Start, b.Start) })
	p.Pictures[0].Start = 0
}

// SetGap 让第 number 个空档显示 image（空为黑场）；number 为 0 就是全部空档。
func (p *Project) SetGap(ctx context.Context, image string, number int) error {
	value, err := p.image(image)
	if err != nil {
		return err
	}
	if number == 0 {
		p.Gap, p.Gaps = value, map[int]string{}
		return nil
	}
	gaps, err := p.GapList(ctx)
	if err != nil {
		return err
	}
	if number < 1 || number > len(gaps) {
		return media.Errorf("没有第 %d 个空档（共 %d 个）", number, len(gaps))
	}
	p.Gaps[number] = value
	return nil
}

// ChangePicture 在没有视频时，从 at 秒起换成 image（空为黑场）；同一时间原有的画面被替换。
func (p *Project) ChangePicture(at float64, image string) error {
	if end := p.End(); at >= end {
		return media.Errorf("超出总长 %.3f 秒", end)
	}
	value, err := p.image(image)
	if err != nil {
		return err
	}
	p.Pictures = append(slices.DeleteFunc(slices.Clone(p.Pictures), func(x Picture) bool {
		return math.Abs(x.Start-at) < 0.05
	}), Picture{at, value})
	p.sortPictures()
	return nil
}

func (p *Project) image(path string) (string, error) {
	switch {
	case path == "":
		return Black, nil
	case !isFile(path):
		return "", media.Errorf("找不到图片：%s", path)
	case !IsImage(path):
		return "", media.Errorf("不是图片：%s", filepath.Base(path))
	}
	return p.relative(path), nil
}
