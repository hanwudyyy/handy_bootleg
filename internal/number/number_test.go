package number

import "testing"

func TestFormats(t *testing.T) {
	for want, got := range map[string]string{
		"0.0": Float(0), "-3.5": Float(-3.5), "1e-05": Float(1e-5), "0.0001": Float(1e-4), "100000.0": Float(1e5),
		"48": Short(48), "44.1": Short(44.1), "1e+06": Short(1e6), "4233.6": Short(4233.6), "2.0": Float(Round(2.0000004, 6)),
	} {
		if got != want {
			t.Errorf("得到 %s，应为 %s", got, want)
		}
	}
	if Int(2.5) != 2 || Int(3.5) != 4 || Round(0.25, 1) != 0.2 {
		t.Error("正好一半时应取偶数")
	}
}

func TestRatio(t *testing.T) { // 期望值来自 Python 的 Fraction.limit_denominator
	for x, want := range map[float64][2]int64{0.5: {1, 2}, 1 - 7.31e-6: {957585, 957592}, 1.0000243: {781912, 781893}} {
		if a, b := Ratio(x, 1_000_000); a != want[0] || b != want[1] {
			t.Errorf("%v 得到 %d/%d，应为 %d/%d", x, a, b, want[0], want[1])
		}
	}
}
