package align

import (
	"context"
	"math"
	"math/bits"
	"math/cmplx"
	"runtime"
	"sync"

	"handy_bootleg/internal/fft"
)

// 做法与 audalign 的互相关识别相同：两边都先过 200 Hz 高通，再做互相关，取最高的峰。
// 这里另外省去了临时文件和重复计算：较长一方的频谱按块算好，各个窗口共用。

// highpass 是 10 阶 200 Hz 巴特沃斯高通，按二阶节分解；每节的分子都是 1, -2, 1。
var highpass = map[int]struct {
	gain float64
	a    [5][2]float64
}{
	4000: {0.36437355034760766, [5][2]float64{
		{-1.4573205958829578, 0.5323175551753317}, {-1.4914601303738728, 0.5682139860456084},
		{-1.5610180758007182, 0.6413515380575631}, {-1.6680947232455663, 0.7539385879438999},
		{-1.814403137096015, 0.9077763581958656}}},
	8000: {0.6048710938791491, [5][2]float64{
		{-1.7110109505495532, 0.7323389172728039}, {-1.7337231851697743, 0.7553342627544927},
		{-1.7786317778245846, 0.8008026466657073}, {-1.8443886408029226, 0.8673791772124948},
		{-1.9281905010073297, 0.9522256381456184}}},
}

func filtered(samples []int16, rate int) []float64 {
	f := highpass[rate]
	out := make([]float64, len(samples))
	var s [5][2]float64
	for i, v := range samples {
		x := float64(v) * f.gain
		for k := range s {
			y := x + s[k][0]
			s[k][0] = -2*x - f.a[k][0]*y + s[k][1]
			s[k][1] = x - f.a[k][1]*y
			x = y
		}
		out[i] = x
	}
	return out
}

// blockSize 是粗搜每次 FFT 的点数；再大就放不进处理器缓存，反而更慢。
const blockSize = 1 << 17

// spectrum 是一段声音的频谱：每隔 block/2 个采样取一块，每块 block 个。
//
// 窗口也切成 block/2 长的小段；各小段与对应的块相乘后先累加、再做一次逆变换，
// 结果与整段直接做互相关完全相同。
type spectrum struct {
	length, block int
	parts         [][]complex128 // 第一块从 -block/2 开始：窗口可能先开始，只有后半与这段声音重叠
}

// slots 限制同时计算的块数；每块要用几十 MB 内存。parallel 不能嵌套。
var slots = make(chan struct{}, runtime.NumCPU())

var plans sync.Map // 块长 → *sync.Pool，每个 FFT 只能给一个 goroutine 用

type plan struct {
	fft  *fft.FFT
	real []float64
	freq []complex128
}

func borrow(size int) (*plan, func()) {
	pool, _ := plans.LoadOrStore(size, &sync.Pool{New: func() any {
		return &plan{fft.New(size), make([]float64, size), make([]complex128, size/2+1)}
	}})
	p := pool.(*sync.Pool).Get().(*plan)
	return p, func() { pool.(*sync.Pool).Put(p) }
}

// parallel 同时执行 count 项，全部做完才返回。
func parallel(ctx context.Context, count int, work func(i int)) {
	var group sync.WaitGroup
	for i := range count {
		slots <- struct{}{}
		if ctx.Err() != nil {
			<-slots
			break
		}
		group.Go(func() {
			defer func() { <-slots }()
			work(i)
		})
	}
	group.Wait()
}

func newSpectrum(ctx context.Context, x []float64, block int) *spectrum {
	return &spectrum{len(x), block, transform(ctx, x, -block/2, block, block)}
}

// transform 从 start 起每隔 block/2 个采样取 size 个，补零到 block 个后做 FFT；start 可以为负。
func transform(ctx context.Context, x []float64, start, size, block int) [][]complex128 {
	hop := block / 2
	out := make([][]complex128, (len(x)-start+hop-1)/hop)
	parallel(ctx, len(out), func(i int) {
		p, done := borrow(block)
		defer done()
		from := start + i*hop
		clear(p.real)
		copy(p.real[max(0, -from):], x[max(0, from):min(len(x), from+size)])
		out[i] = make([]complex128, block/2+1)
		p.fft.Forward(out[i], p.real)
	})
	return out
}

type peak struct {
	value float64
	at    int
}

// find 返回窗口的开头在这段声音里的位置（采样数）；没有明确的峰时 ok 为 false。
func (s *spectrum) find(ctx context.Context, window []float64) (at int, ok bool) {
	hop := s.block / 2
	keys := transform(ctx, window, 0, hop, s.block)
	first, last := 1-len(window), s.length-1
	// 第 i 份结果是从 (i-len(keys))*hop 开始的 hop 个偏移
	found := make([]extremes, len(keys)+len(s.parts)-1)
	parallel(ctx, len(found), func(i int) {
		p, done := borrow(s.block)
		defer done()
		clear(p.freq)
		for k, key := range keys {
			if j := i - len(keys) + k + 1; j >= 0 && j < len(s.parts) {
				accumulate(p.freq, s.parts[j], key)
			}
		}
		p.fft.Inverse(p.real, p.freq)
		start := (i - len(keys)) * hop
		from, to := max(0, first-start), min(hop, last-start+1)
		found[i] = scan(p.real[min(from, to):to], start+from)
	})
	if ctx.Err() != nil {
		return 0, false
	}
	return pick(found, first, last)
}

func accumulate(sum, x, key []complex128) {
	x, key = x[:len(sum)], key[:len(sum)]
	for k := range sum {
		a, b := x[k], key[k]
		sum[k] += complex(real(a)*real(b)+imag(a)*imag(b), imag(a)*real(b)-real(a)*imag(b))
	}
}

// findShort 与 find 相同，用于两边都不长、只比对一次的情况。
func findShort(ref, window []float64) (at int, ok bool) {
	size := 1 << bits.Len(uint(len(ref)+len(window)-2))
	p, done := borrow(size)
	defer done()
	q, done := borrow(size)
	defer done()
	clear(p.real[copy(p.real, ref):])
	clear(q.real[copy(q.real, window):])
	p.fft.Forward(p.freq, p.real)
	q.fft.Forward(q.freq, q.real)
	for k, c := range q.freq {
		p.freq[k] *= cmplx.Conj(c)
	}
	p.fft.Inverse(p.real, p.freq)
	first, last := 1-len(window), len(ref)-1
	// 负的偏移绕到了末尾
	return pick([]extremes{scan(p.real[size+first:], first), scan(p.real[:last+1], 0)}, first, last)
}

type extremes struct{ high, low peak }

func scan(values []float64, start int) extremes {
	e := extremes{peak{math.Inf(-1), 0}, peak{math.Inf(1), 0}}
	for k, v := range values {
		if v > e.high.value {
			e.high = peak{v, start + k}
		}
		if v < e.low.value {
			e.low = peak{v, start + k}
		}
	}
	return e
}

// pick 从各段的最高和最低点里选出峰的位置。
//
// 有些录音与相机的声音反相，真正的峰是负的；两边差不多高时以正的为准。
func pick(found []extremes, first, last int) (at int, ok bool) {
	best := found[0]
	for _, e := range found[1:] {
		if e.high.value > best.high.value {
			best.high = e.high
		}
		if e.low.value < best.low.value {
			best.low = e.low
		}
	}
	top := 0.999 * max(best.high.value, -best.low.value)
	switch inside := func(at int) bool { return at > first && at < last }; {
	case best.high.value > top && inside(best.high.at):
		return best.high.at, true
	case -best.low.value > top && inside(best.low.at):
		return best.low.at, true
	}
	return 0, false
}

// halve 把采样率减半：先低通（Kaiser 窗，β = 5），再隔一个取一个。
func halve(x []int16) []int16 {
	const center = 0.5002587352980301
	odd := [...]float64{0.3167003456803007, -0.10093019739773382, 0.055288283911857014, -0.03434017988174492,
		0.02202312057407461, -0.013989973238435148, 0.008556559002481404, -0.004894834339287571,
		0.0025089668121477146, -0.0010514587726751215}
	at := func(i int) float64 {
		if i < 0 || i >= len(x) {
			return 0
		}
		return float64(x[i])
	}
	out := make([]int16, (len(x)+1)/2)
	for i := range out {
		sum := center * float64(x[2*i])
		for k, h := range odd {
			sum += h * (at(2*i-2*k-1) + at(2*i+2*k+1))
		}
		out[i] = int16(min(32767, max(-32768, sum)))
	}
	return out
}
