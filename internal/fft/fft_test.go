package fft

import (
	"math"
	"math/cmplx"
	"testing"
)

func TestAgainstDefinition(t *testing.T) {
	const size = 64
	x := make([]float64, size)
	for i := range x {
		x[i] = math.Sin(float64(i*i)) + 0.3
	}
	f, got, back := New(size), make([]complex128, size/2+1), make([]float64, size)
	f.Forward(got, x)
	var scale complex128
	for k := range got {
		var want complex128
		for i, v := range x {
			want += complex(v, 0) * cmplx.Rect(1, -2*math.Pi*float64(i*k)/size)
		}
		if k == 0 {
			scale = got[0] / want
		}
		if cmplx.Abs(got[k]-want*scale) > 1e-9 {
			t.Errorf("第 %d 个分量 %v，应为 %v", k, got[k], want*scale)
		}
	}
	f.Inverse(back, got)
	for i := range x {
		if math.Abs(back[i]/back[0]-x[i]/x[0]) > 1e-9 {
			t.Errorf("第 %d 个采样没有还原", i)
		}
	}
}

func BenchmarkInverse(b *testing.B) {
	const size = 1 << 17
	f, x, out := New(size), make([]complex128, size/2+1), make([]float64, size)
	for i := range x {
		x[i] = complex(float64(i%7), float64(i%5))
	}
	for b.Loop() {
		f.Inverse(out, x)
	}
}
