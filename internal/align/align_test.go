package align

import (
	"context"
	"math"
	"math/rand/v2"
	"testing"
)

// noise 生成类似现场声的随机信号：不同时刻互不相似，能量随时间起伏。
func noise(seconds float64) []int16 {
	r := rand.New(rand.NewPCG(1, 2))
	x := make([]int16, int(seconds*Rate))
	low := 0.0
	for i := range x {
		low = 0.7*low + 0.3*r.NormFloat64()
		x[i] = int16(9000 * low * (1.2 + math.Sin(float64(i)/Rate)))
	}
	return x
}

func track(samples []int16) *Track {
	t := NewTrack()
	t.Set(samples)
	return t
}

func run(t *testing.T, video, audio []int16) *Alignment {
	t.Helper()
	a, err := Align(context.Background(), track(video), track(audio), func(float64) {})
	if err != nil {
		t.Fatal(err)
	}
	return a
}

func TestOffsetPolarityDrift(t *testing.T) {
	recording := noise(400)
	inverted := make([]int16, len(recording))
	for i, v := range recording {
		inverted[i] = -v
	}
	const drift = 20e-6
	for _, c := range []struct {
		name          string
		video, audio  []int16
		offset, drift float64
		polarity      int
	}{
		{"录音先开始", recording[50*Rate : 250*Rate], recording, -50, 0, 1},
		{"录音后开始", recording, recording[70*Rate+3 : 200*Rate], 70 + 3.0/Rate, 0, 1},
		{"极性相反", recording[50*Rate : 250*Rate], inverted, -50, 0, -1},
		{"时钟漂移", recording[:300*Rate], stretch(recording, 1/(1-drift)), 0, drift, 1},
	} {
		t.Run(c.name, func(t *testing.T) {
			a := run(t, c.video, c.audio)
			if math.Abs(a.OffsetAt(0)-c.offset) > 0.000125 ||
				math.Abs(a.Drift-c.drift) > 3e-6 || a.Polarity != c.polarity ||
				len(a.Points) != a.Windows {
				t.Errorf("得到 %.6f 秒、%.1f ppm、极性 %d、%d/%d", a.Offset(), a.Drift*1e6, a.Polarity, len(a.Points), a.Windows)
			}
		})
	}
}

func TestNothingToMatch(t *testing.T) {
	x := noise(60)
	for name, y := range map[string][]int16{"静音": make([]int16, len(x)), "空": nil} {
		if _, err := Align(context.Background(), track(x), track(y), func(float64) {}); err != ErrSilent {
			t.Errorf("%s：%v", name, err)
		}
	}
	if _, err := Align(context.Background(), track(x), track(x[:3*Rate]), func(float64) {}); err != ErrShort {
		t.Errorf("太短：%v", err)
	}
}

func TestCancel(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	x := track(noise(120))
	_, err := All(ctx, []*Track{x, x}, []Pair{{0, 1}}, func(float64) { cancel() })
	if err != context.Canceled {
		t.Error(err)
	}
}

// 分块和不分块的相关必须找到同一处，窗口伸出两头时也一样。
func TestCorrelationMatchesDirectSum(t *testing.T) {
	ref := filtered(noise(1)[:3000], Rate)
	for _, at := range []int{-200, 0, 1234, 2700} {
		window := make([]float64, 500)
		for i := range window {
			if k := at + i; k >= 0 && k < len(ref) {
				window[i] = ref[k]
			}
		}
		best, where := math.Inf(-1), 0
		for lag := 1 - len(window); lag < len(ref); lag++ {
			sum := 0.0
			for i, w := range window {
				if k := lag + i; k >= 0 && k < len(ref) {
					sum += w * ref[k]
				}
			}
			if sum > best {
				best, where = sum, lag
			}
		}
		blocks := newSpectrum(context.Background(), ref, 256) // 强制分成多块
		a, okA := blocks.find(context.Background(), window)
		b, okB := findShort(ref, window)
		if !okA || !okB || a != where || b != where {
			t.Errorf("应为 %d，分块 %d %v，不分块 %d %v", where, a, okA, b, okB)
		}
	}
}

// 窗口无论先开始、后开始，还是只重叠一小段，都要找到同一个位置。
func TestEveryOffsetIsFound(t *testing.T) {
	const block = 1 << 10
	source := filtered(noise(2), coarseRate)
	ref := source[3000:9000]
	s := newSpectrum(t.Context(), ref, block)
	for _, length := range []int{300, 512, 1300, 2500} {
		for start := 3000 - length + 200; start < 9000-200; start += 97 {
			window := source[start : start+length]
			at, ok := s.find(t.Context(), window)
			if short, _ := findShort(ref, window); !ok || short != at {
				t.Fatalf("长 %d，应在 %d，得到 %d，%t；直接计算 %d", length, start-3000, at, ok, short)
			}
			if missing := max(0, 3000-start, start+length-9000); missing < length/2 && at != start-3000 {
				t.Fatalf("长 %d，应在 %d，得到 %d", length, start-3000, at)
			}
		}
	}
}
