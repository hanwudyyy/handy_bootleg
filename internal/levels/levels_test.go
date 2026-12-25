package levels

import (
	"slices"
	"testing"
)

func TestPeaksAndClipping(t *testing.T) {
	x := make([][2]float32, 40)
	x[3] = [2]float32{0.5, -0.8}
	for i := 9; i < 12; i++ { // 右声道连续 3 个采样削顶，跨过格子的边界
		x[i][1] = -1
	}
	x[25][0], x[26][0] = 1, 1 // 只有两个，不算
	for _, chunk := range []int{40, 10} {
		var m Measure
		s := scanner{last: [2]float32{2, 2}}
		for part := range slices.Chunk(x, chunk) {
			m.add(&s, part, 10)
		}
		if want := [][2]float32{{0.5, 1}, {0, 1}, {1, 0}, {0, 0}}; !slices.Equal(m.Peaks, want) {
			t.Error(m.Peaks)
		}
		if want := []bool{false, true, false, false}; !slices.Equal(m.Clipped, want) {
			t.Error(m.Clipped)
		}
		if m.Power[0] != 2.25 {
			t.Error(m.Power)
		}
	}
}
