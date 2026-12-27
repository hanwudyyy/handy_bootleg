package project

import (
	"context"
	"fmt"
	"math"
	"slices"
	"strings"
	"sync"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/levels"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
)

// TargetPeak 是自动增益的目标，dBFS。
const TargetPeak = -1.0

// measures 记住读过的测量结果，键是缓存文件的路径；调电平、画波形时反复用到。
var measures sync.Map

func levelDetail(declip bool) string { return fmt.Sprintf("levels1 %t", declip) }

func (p *Project) cachedMeasure(c *Clip, declip bool) (*levels.Measure, string, error) {
	path, err := p.cachePath(levelDetail(declip), c)
	if err != nil {
		return nil, "", media.Errorf("文件不存在：%s", c.File)
	}
	if m, ok := measures.Load(path); ok {
		return m.(*levels.Measure), path, nil
	}
	m := &levels.Measure{}
	if !loadCache(path, m) {
		return nil, path, nil
	}
	measures.Store(path, m)
	return m, path, nil
}

func (p *Project) measured(c *Clip, declip bool) bool {
	m, _, err := p.cachedMeasure(c, declip)
	return m != nil && err == nil
}

func (p *Project) keepMeasure(c *Clip, declip bool, m *levels.Measure) error {
	path, err := p.cachePath(levelDetail(declip), c)
	if err != nil {
		return err
	}
	measures.Store(path, m)
	return saveCache(path, m)
}

// Measure 测量一个文件的电平；测过的直接用。
func (p *Project) Measure(ctx context.Context, c *Clip, declip bool, r Report) (*levels.Measure, error) {
	if m, _, err := p.cachedMeasure(c, declip); m != nil || err != nil {
		return m, err
	}
	note := ""
	if declip {
		note = lang.T("（含爆音修复，较慢）")
	}
	r.log(lang.T("测量    ") + c.Name() + note)
	m, err := levels.Scan(ctx, c.Media, declip, r.progress)
	if err != nil {
		return nil, err
	}
	return m, p.keepMeasure(c, declip, m)
}

// MeasureAll 把工程需要的测量一次做完，之后调整电平、画波形都直接用缓存。
func (p *Project) MeasureAll(ctx context.Context, r Report) error {
	type job struct {
		clip   *Clip
		declip bool
	}
	var jobs []job
	for _, t := range p.Tracks() {
		for _, c := range p.Clips(t) {
			jobs = append(jobs, job{c, false})
			if p.Levels[t].Declip {
				jobs = append(jobs, job{c, true})
			}
		}
	}
	jobs = slices.DeleteFunc(jobs, func(j job) bool { return p.measured(j.clip, j.declip) })
	ctx, stop := context.WithCancelCause(ctx)
	defer stop(nil)
	slots, done := make(chan struct{}, readers), make([]float64, len(jobs))
	var mu sync.Mutex
	var group sync.WaitGroup
	for n, j := range jobs {
		group.Go(func() {
			slots <- struct{}{}
			defer func() { <-slots }()
			if ctx.Err() != nil {
				return
			}
			_, err := p.Measure(ctx, j.clip, j.declip, Report{r.Log, func(fraction float64) {
				mu.Lock()
				defer mu.Unlock()
				done[n] = fraction
				r.progress(sum(done) / float64(len(jobs)))
			}})
			if err != nil {
				stop(err)
			}
		})
	}
	group.Wait()
	return context.Cause(ctx)
}

func sum(values []float64) (total float64) {
	for _, v := range values {
		total += v
	}
	return total
}

// DB 把线性幅度换成 dB。
func DB(value float64) float64 {
	if value <= 0 {
		return math.Inf(-1)
	}
	return 20 * math.Log10(value)
}

// Signed 是带正负号的 dB 文字，避免出现 -0.0。
func Signed(value float64) string {
	return strings.ToLower(fmt.Sprintf("%+.1f", number.Round(value, 1)+0)) // 静音是 -inf
}

// Gains 是左右声道的线性增益。
func (l *Level) Gains() [2]float64 {
	return [2]float64{math.Pow(10, (l.Gain+l.Left)/20), math.Pow(10, (l.Gain+l.Right)/20)}
}

func (l *Level) isAuto(item string) bool { return slices.Contains(l.Auto, item) }

func (l *Level) manual(item string) {
	l.Auto = slices.DeleteFunc(slices.Clone(l.Auto), func(a string) bool { return a == item })
}

// Summary 是整条音轨（全部文件合并）处理前的统计。
type Summary struct {
	Peaks      [2]float64 // 线性
	Difference float64    // 左减右，dB
	Clipped    []float64  // 削顶的时刻，时间线秒
}

func (p *Project) Summary(ctx context.Context, track string) (*Summary, error) {
	out, power := &Summary{}, [2]float64{}
	for _, c := range p.Clips(track) {
		m, err := p.Measure(ctx, c, p.Levels[track].Declip, Report{})
		if err != nil {
			return nil, err
		}
		raw, err := p.Measure(ctx, c, false, Report{})
		if err != nil {
			return nil, err
		}
		for ch := range 2 {
			power[ch] += m.Power[ch]
			for _, bin := range m.Peaks {
				out.Peaks[ch] = max(out.Peaks[ch], float64(bin[ch]))
			}
		}
		for i, clipped := range raw.Clipped {
			if clipped {
				out.Clipped = append(out.Clipped, c.ToTimeline(raw.Start+float64(i)/raw.Rate))
			}
		}
	}
	if power[0] != 0 && power[1] != 0 {
		out.Difference = DB(math.Sqrt(power[0])) - DB(math.Sqrt(power[1]))
	}
	return out, nil
}

// Spots 把相距 1 秒以内的爆音合并成一处，返回每处的开始时间。
func (s *Summary) Spots() (spots []float64) {
	for i, t := range s.Clipped {
		if i == 0 || t-s.Clipped[i-1] > 1 {
			spots = append(spots, t)
		}
	}
	return spots
}

// after 是调整后的峰值（线性）。
func (s *Summary) after(l *Level) float64 {
	gains := l.Gains()
	return max(s.Peaks[0]*gains[0], s.Peaks[1]*gains[1])
}

// PeakAfter 是调整后的峰值（dB）。
func (p *Project) PeakAfter(ctx context.Context, track string) (float64, error) {
	s, err := p.Summary(ctx, track)
	if err != nil {
		return 0, err
	}
	return DB(s.after(p.Levels[track])), nil
}

// Adjustment 是对电平设置的修改；没有写的项为 nil 或 false。
type Adjustment struct {
	Gain, Left, Right      *float64
	AutoGain               bool
	AutoBalance, NoBalance bool
	Declip                 *bool
}

// Adjust 修改一条音轨的电平设置。所有文件共用同一组数值，接缝处不会忽大忽小。
func (p *Project) Adjust(ctx context.Context, track string, a Adjustment) error {
	if len(p.Clips(track)) == 0 {
		return media.Errorf("工程里没有音轨 %s", track)
	}
	manual := a.Left != nil || a.Right != nil
	if manual && (a.AutoBalance || a.NoBalance) {
		return media.Errorf("--balance 不能与 --left / --right 同时使用")
	}
	l := p.Levels[track]
	if a.Declip != nil {
		l.Declip = *a.Declip
	}
	if manual || a.NoBalance {
		l.manual("balance")
		if a.NoBalance {
			l.Left, l.Right = 0, 0
		}
		l.Left, l.Right = or(a.Left, l.Left), or(a.Right, l.Right)
	}
	if a.AutoBalance && !l.isAuto("balance") {
		l.Auto = append(l.Auto, "balance")
	}
	if a.Gain != nil || a.AutoGain {
		l.manual("gain")
		if a.AutoGain {
			l.Auto = append(l.Auto, "gain")
		} else {
			l.Gain = *a.Gain
		}
	}
	if len(l.Auto) == 0 {
		return nil
	}
	// 修复会抬高峰值，平衡会改变声道峰值，所以自动项每次都按 修复 → 平衡 → 增益 重算
	s, err := p.Summary(ctx, track)
	if err != nil {
		return err
	}
	if l.isAuto("balance") {
		l.Left, l.Right = min(0, -s.Difference), min(0, s.Difference)
	}
	if l.isAuto("gain") {
		l.Gain = 0
		if top := s.after(l); top > 0 {
			l.Gain = TargetPeak - DB(top)
		}
	}
	return nil
}

// Loudness 把时间线 [start, end) 分成 count 格，返回每格声音的大小，1 为这条音轨里响的段落；用来看出哪里是歌、哪里是间隙。
func (p *Project) Loudness(ctx context.Context, track string, start, end float64, count int) ([]float64, error) {
	out, top := make([]float64, count), 0.0
	for _, c := range p.Clips(track) {
		m, err := p.Measure(ctx, c, p.Levels[track].Declip, Report{})
		if err != nil {
			return nil, err
		}
		total := make([]float64, len(m.Peaks)+1) // 前几格峰值的和
		for i, x := range m.Peaks {
			total[i+1] = total[i] + float64(max(x[0], x[1]))
		}
		second := max(1, int(math.RoundToEven(m.Rate)))
		var seconds []float64
		for i := second; i < len(total); i += second {
			seconds = append(seconds, (total[i]-total[i-second])/float64(second))
		}
		if len(seconds) > 0 {
			slices.Sort(seconds)
			at := 0.95 * float64(len(seconds)-1)
			low := int(at)
			top = max(top, seconds[low]+(at-float64(low))*(seconds[min(low+1, len(seconds)-1)]-seconds[low]))
		} else {
			top = max(top, total[len(total)-1]/float64(len(total)))
		}
		at := func(i int) int {
			return int((c.ToFile(start+float64(i)*((end-start)/float64(count))) - m.Start) * m.Rate)
		}
		for i := range count {
			low, high := min(max(0, at(i)), len(m.Peaks)), min(max(0, at(i+1)+1), len(m.Peaks))
			if high > low {
				out[i] = max(out[i], (total[high]-total[low])/float64(high-low))
			}
		}
	}
	if top > 0 {
		for i := range out {
			out[i] /= top
		}
	}
	return out, nil
}

// Envelope 把时间线 [start, end) 分成 count 格，返回每格处理后的峰值和有没有削顶。
func (p *Project) Envelope(ctx context.Context, track string, start, end float64, count int) ([][2]float64, []bool, error) {
	l := p.Levels[track]
	gains := l.Gains()
	peaks, clipped := make([][2]float64, count), make([]bool, count)
	for _, c := range p.Clips(track) {
		m, err := p.Measure(ctx, c, l.Declip, Report{})
		if err != nil {
			return nil, nil, err
		}
		raw, err := p.Measure(ctx, c, false, Report{})
		if err != nil {
			return nil, nil, err
		}
		at := func(i int) int { // 第 i 格的开头在测量结果里是第几格
			return int((c.ToFile(start+float64(i)*((end-start)/float64(count))) - m.Start) * m.Rate)
		}
		for i := range count {
			for k := max(0, at(i)); k < min(len(m.Peaks), at(i+1)+1); k++ {
				for ch := range 2 {
					peaks[i][ch] = max(peaks[i][ch], float64(m.Peaks[k][ch])*gains[ch])
				}
				clipped[i] = clipped[i] || k < len(raw.Clipped) && raw.Clipped[k]
			}
		}
	}
	return peaks, clipped, nil
}
