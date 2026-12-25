// Package align 对齐两段声音：互相关算出每个窗口的偏移，再汇总出整体偏移、漂移和可信程度。
//
// 约定：offset 是外部录音的开头在视频时间轴上的位置（秒）。
// 正值 = 录音比视频晚开始，负值 = 录音先开始。
package align

import (
	"context"
	"math"
	"math/cmplx"
	"slices"
	"sync"

	"handy_bootleg/internal/fft"
	"handy_bootleg/internal/lang"
)

const (
	Rate       = 8000 // 分析用采样率，一个采样点 = 0.125 ms
	coarseRate = 4000

	coarseWindows   = 8
	coarseSeconds   = 60.0
	coarseSpacing   = 180.0 // 秒；长视频至少每隔这么久搜索一次，以免漏掉只覆盖一小段的录音
	coarseEnough    = 4     // 这么多窗口认同即可结束粗搜
	coarseTolerance = 1.5   // 秒；长录像的漂移会让各窗口的粗略偏移略有差异

	fineWindows   = 20
	fineSeconds   = 20.0
	fineMargin    = 2.0    // 秒；在粗略偏移前后各搜索这么远
	fineTolerance = 0.003  // 秒；与拟合直线相差在此以内算一致
	maxDrift      = 500e-6 // 超过 500 ppm 不可能是正常的时钟漂移
)

var (
	ErrShort  = lang.Error("视频与录音的重叠部分不足 5 秒，无法自动对齐")
	ErrSilent = lang.Error("找不到匹配的内容，音轨可能是静音")
)

// Point 是一个窗口的结果：视频时间，该处的偏移。
type Point struct{ Time, Offset float64 }

// Alignment 表示 offset(t) = Intercept + Drift * t，t 为视频时间（秒）。
type Alignment struct {
	Intercept, Drift float64
	Start, End       float64 // 视频与录音重叠区间
	Points           []Point // 结果一致的窗口
	Windows          int
	Polarity         int // 1 相同，-1 相反，0 各频段不一致
}

func (a *Alignment) OffsetAt(t float64) float64 { return a.Intercept + a.Drift*t }

// Offset 是不修正漂移时的最佳固定偏移：取重叠区间中点，让首尾误差最小。
func (a *Alignment) Offset() float64 { return a.OffsetAt((a.Start + a.End) / 2) }

func (a *Alignment) Confidence() string {
	switch agreeing, windows := float64(len(a.Points)), float64(a.Windows); {
	case agreeing < max(3, 0.3*windows):
		return "低"
	case agreeing >= 0.6*windows:
		return "高"
	}
	return "中"
}

// Track 是一段待比对的声音；粗搜要用的数据算过一次就留着，与别的声音比对时接着用。
type Track struct {
	ready   chan struct{}
	samples []int16 // Rate 采样率，单声道
	low     func() []int16
	mu      sync.Mutex
	whole   *spectrum // 低采样率的频谱
}

// NewTrack 的声音可以还没解码完：先开始比对，等 Set 给出声音后自动继续。
func NewTrack() *Track {
	t := &Track{ready: make(chan struct{})}
	t.low = sync.OnceValue(func() []int16 { return halve(t.samples) })
	return t
}

// Set 给出解码后的声音，只能调用一次。
func (t *Track) Set(samples []int16) {
	t.samples = samples
	close(t.ready)
}

func (t *Track) spectrum(ctx context.Context) *spectrum {
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.whole != nil {
		return t.whole
	}
	s := newSpectrum(ctx, filtered(t.low(), coarseRate), blockSize)
	if ctx.Err() == nil { // 取消时没有算完，不能留着
		t.whole = s
	}
	return s
}

// Pair 是要比对的两段声音的编号。
type Pair struct{ Video, Audio int }

// All 同时比对多对声音，按 pairs 的顺序给出结果；对不上的为 nil。
func All(ctx context.Context, tracks []*Track, pairs []Pair, progress func(float64)) ([]*Alignment, error) {
	out, done := make([]*Alignment, len(pairs)), make([]float64, len(pairs))
	var mu sync.Mutex
	var group sync.WaitGroup
	for n, pair := range pairs {
		group.Go(func() {
			out[n], _ = Align(ctx, tracks[pair.Video], tracks[pair.Audio], func(fraction float64) {
				mu.Lock()
				defer mu.Unlock()
				done[n] = fraction
				sum := 0.0
				for _, d := range done {
					sum += d
				}
				progress(sum / float64(len(pairs)))
			})
		})
	}
	group.Wait()
	return out, context.Cause(ctx)
}

// Align 比对一对声音。
func Align(ctx context.Context, video, audio *Track, progress func(float64)) (*Alignment, error) {
	for _, t := range []*Track{video, audio} {
		select {
		case <-t.ready:
		case <-ctx.Done():
			return nil, context.Cause(ctx)
		}
	}
	candidates, err := coarse(ctx, video, audio, progress)
	if err != nil {
		return nil, err
	}
	if len(candidates) > 1 {
		// 没有哪个偏移得到多个窗口认同（重叠很短时会这样），逐个快速验证后取最好的
		var best *Alignment
		for _, c := range candidates {
			if a := fine(ctx, video.samples, audio.samples, c, 6, 1, func(float64) {}); a != nil &&
				(best == nil || len(a.Points) > len(best.Points)) {
				best = a
			}
		}
		if best == nil {
			return nil, reason(ctx, ErrShort)
		}
		candidates = []float64{best.Offset()}
	}
	result := fine(ctx, video.samples, audio.samples, candidates[0], fineWindows, 2, progress)
	if result == nil || ctx.Err() != nil {
		return nil, reason(ctx, ErrShort)
	}
	progress(1)
	return result, nil
}

func reason(ctx context.Context, err error) error {
	if cause := context.Cause(ctx); cause != nil {
		return cause
	}
	return err
}

// coarse 从较短的一方取若干窗口，在较长的一方里搜索，返回候选偏移。
//
// 有多个窗口认同的偏移就只返回它；否则返回每个窗口各自的结果。
func coarse(ctx context.Context, video, audio *Track, progress func(float64)) ([]float64, error) {
	// 反过来找的话，很短的录音可能正好落在两个窗口之间
	short, long, swap := video, audio, false
	if len(audio.low()) < len(video.low()) {
		short, long, swap = audio, video, true
	}
	samples := short.low()
	duration := float64(len(samples)) / coarseRate
	length := min(coarseSeconds, duration)
	if length == 0 {
		return nil, ErrSilent
	}
	most := max(1, int(math.Ceil(2*duration/length))-1)
	count := min(most, max(coarseWindows, int(duration/coarseSpacing)))
	starts := linspace(0, duration-length, count)
	// 跳着搜索，使前几个窗口就分布在全程；足够多的窗口认同后提前结束
	var order []int
	for k := range 4 {
		for i := k; i < count; i += 4 {
			order = append(order, i)
		}
	}
	ref := long.spectrum(ctx)

	var offsets []float64
	for done, i := range order {
		progress(float64(done) / float64(count) / 2)
		window := slice(samples, starts[i], starts[i]+length, coarseRate)
		if silent(window) {
			continue
		}
		at, ok := ref.find(ctx, filtered(window, coarseRate))
		if ctx.Err() != nil {
			return nil, context.Cause(ctx)
		}
		if !ok {
			continue
		}
		offset := starts[i] - float64(at)/coarseRate
		if swap {
			offset = -offset
		}
		offsets = append(offsets, offset)
		if group := near(offsets, offset); len(group) >= coarseEnough {
			return []float64{median(group)}, nil
		}
	}
	if len(offsets) == 0 {
		return nil, ErrSilent
	}
	var best []float64
	for _, offset := range offsets {
		if group := near(offsets, offset); len(group) > len(best) {
			best = group
		}
	}
	if len(best) > 1 {
		return []float64{median(best)}, nil
	}
	return offsets, nil
}

func near(offsets []float64, center float64) (out []float64) {
	for _, o := range offsets {
		if math.Abs(o-center) <= coarseTolerance {
			out = append(out, o)
		}
	}
	return out
}

func silent(x []int16) bool {
	return !slices.ContainsFunc(x, func(v int16) bool { return v != 0 })
}

// fine 在粗略偏移附近逐窗口精确比对；重叠太短时返回 nil。
func fine(ctx context.Context, video, audio []int16, coarse float64, windows, passes int,
	progress func(float64)) *Alignment {
	start := max(0, coarse)
	end := min(float64(len(video))/Rate, coarse+float64(len(audio))/Rate)
	length := min(fineSeconds, (end-start)/5)
	if length < 1 {
		return nil
	}
	count := min(windows, int((end-start)/length))
	times := linspace(start, end-length, count)

	// 漂移会在窗口内部抹平相关峰，所以第二遍先按估出的漂移校正录音，再比对一次
	var intercept, drift float64
	var points []Point
	for turn := range passes {
		found := make([]*Point, count)
		parallel(ctx, count, func(i int) {
			t := times[i]
			refStart := max(0, t-coarse-fineMargin)
			ref := slice(audio, refStart, t-coarse+length+fineMargin, Rate)
			if drift != 0 {
				ref = stretch(ref, 1-drift)
			}
			window := slice(video, t, t+length, Rate)
			if silent(ref) || silent(window) {
				return
			}
			if at, ok := findShort(filtered(ref, Rate), filtered(window, Rate)); ok {
				middle := refStart + (float64(at)/Rate+length/2)*(1-drift)
				found[i] = &Point{t + length/2, t + length/2 - middle}
			}
		})
		if ctx.Err() != nil {
			return nil
		}
		points = points[:0]
		for _, p := range found {
			if p != nil {
				points = append(points, *p)
			}
		}
		progress(0.5 + float64(turn+1)/4)
		intercept, drift, points = fitLine(points)
	}
	return &Alignment{intercept, drift, start, end, points, count, polarity(video, audio, points, length)}
}

// stretch 按线性插值，每隔 step 个采样取一个。
func stretch(x []int16, step float64) []int16 {
	out := make([]int16, int(float64(len(x))/step))
	for i := range out {
		at := float64(i) * step
		k := int(at)
		if k >= len(x)-1 {
			out[i] = x[len(x)-1]
			continue
		}
		a, b := float64(x[k]), float64(x[k+1])
		out[i] = int16(a + (b-a)*(at-float64(k)))
	}
	return out
}

// polarity 逐频段比较相位。只有各频段都相反才是极性相反；声场和麦克风的差异常会只让部分频段相反。
func polarity(video, audio []int16, points []Point, length float64) int {
	const size = 4096
	bands := [][2]float64{{40, 80}, {80, 150}, {150, 600}, {600, 1200}, {1200, 3000}}
	transform := fft.New(size)
	a, b := make([]float64, size), make([]float64, size)
	fa, fb := make([]complex128, size/2+1), make([]complex128, size/2+1)
	var cross [size/2 + 1]complex128
	var powerA, powerB [size/2 + 1]float64
	for _, p := range points {
		begin := p.Time - length/2
		x := slice(video, begin, begin+length, Rate)
		first := max(0, int(math.RoundToEven((begin-p.Offset)*Rate)))
		y := audio[min(first, len(audio)):min(first+len(x), len(audio))]
		// 两边按整数采样截取，剩下的零头在频域里补偿
		rest := float64(first)/Rate + p.Offset - math.RoundToEven(begin*Rate)/Rate
		for i := 0; i+size <= min(len(x), len(y)); i += size {
			for k := range size {
				hann := 0.5 - 0.5*math.Cos(2*math.Pi*float64(k)/(size-1))
				a[k], b[k] = float64(x[i+k])*hann, float64(y[i+k])*hann
			}
			transform.Forward(fa, a)
			transform.Forward(fb, b)
			for k := range cross {
				ramp := cmplx.Rect(1, -2*math.Pi*float64(k)*Rate/size*rest)
				cross[k] += fb[k] * ramp * cmplx.Conj(fa[k])
				powerA[k] += real(fa[k] * cmplx.Conj(fa[k]))
				powerB[k] += real(fb[k] * cmplx.Conj(fb[k]))
			}
		}
	}
	sign := 0
	for _, band := range bands {
		var same, pa, pb float64
		for k := range cross {
			if f := float64(k) * Rate / size; f >= band[0] && f < band[1] {
				same += real(cross[k])
				pa += powerA[k]
				pb += powerB[k]
			}
		}
		scale := math.Sqrt(pa * pb)
		if scale == 0 || math.Abs(same/scale) <= 0.1 { // 太弱说明这个频段两边不相关，不参与判断
			continue
		}
		here := 1
		if same < 0 {
			here = -1
		}
		if sign != 0 && sign != here {
			return 0
		}
		sign = here
	}
	if sign == 0 {
		return 1
	}
	return sign
}

func slice(samples []int16, start, end float64, rate int) []int16 {
	at := func(t float64) int {
		return min(len(samples), max(0, int(math.RoundToEven(t*float64(rate)))))
	}
	return samples[at(start):max(at(start), at(end))]
}

// fitLine 找出最多窗口认同的直线，再只用这些窗口做最小二乘拟合。返回截距、斜率和这些窗口。
func fitLine(points []Point) (intercept, slope float64, agreeing []Point) {
	if len(points) < 2 {
		if len(points) == 1 {
			intercept = points[0].Offset
		}
		return intercept, 0, points
	}
	var best []Point
	for i, p := range points {
		for _, q := range points[i+1:] {
			slope := (q.Offset - p.Offset) / (q.Time - p.Time)
			if math.Abs(slope) > maxDrift {
				continue
			}
			var agree []Point
			for _, r := range points {
				if math.Abs(p.Offset+slope*(r.Time-p.Time)-r.Offset) <= fineTolerance {
					agree = append(agree, r)
				}
			}
			if len(agree) > len(best) {
				best = agree
			}
		}
	}
	if len(best) < 2 {
		offsets := make([]float64, len(points))
		for i, p := range points {
			offsets[i] = p.Offset
		}
		return median(offsets), 0, points[:1]
	}
	var t, y, tt, ty float64
	for _, p := range best {
		t += p.Time / float64(len(best))
		y += p.Offset / float64(len(best))
	}
	for _, p := range best {
		tt += (p.Time - t) * (p.Time - t)
		ty += (p.Time - t) * (p.Offset - y)
	}
	return y - ty/tt*t, ty / tt, best
}

func linspace(start, end float64, count int) []float64 {
	out := make([]float64, count)
	for i := range out {
		out[i] = start
		if count > 1 {
			out[i] = start + (end-start)*float64(i)/float64(count-1)
		}
	}
	return out
}

func median(values []float64) float64 {
	v := slices.Sorted(slices.Values(values))
	return (v[(len(v)-1)/2] + v[len(v)/2]) / 2
}
