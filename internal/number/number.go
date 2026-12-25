// Package number 按工程文件、滤镜和界面统一的写法格式化数字。
package number

import (
	"math"
	"math/big"
	"strconv"
	"strings"
)

// Round 四舍五入到 digits 位小数，正好一半时取偶数。
func Round(x float64, digits int) float64 {
	y, _ := strconv.ParseFloat(strconv.FormatFloat(x, 'f', digits, 64), 64)
	return y
}

// Int 四舍五入到整数，正好一半时取偶数。
func Int(x float64) int { return int(math.RoundToEven(x)) }

// Float 是能还原出同一个数的最短写法，总带小数点或指数：0.0、-3.5、1e-05。
func Float(x float64) string {
	if a := math.Abs(x); a != 0 && (a < 1e-4 || a >= 1e16) {
		return strconv.FormatFloat(x, 'e', -1, 64)
	}
	text := strconv.FormatFloat(x, 'f', -1, 64)
	if !strings.Contains(text, ".") {
		text += ".0"
	}
	return text
}

// Short 最多 6 位有效数字，不带多余的零。
func Short(x float64) string { return strconv.FormatFloat(x, 'g', 6, 64) }

// Fixed 是固定 digits 位小数的写法。
func Fixed(x float64, digits int) string { return strconv.FormatFloat(x, 'f', digits, 64) }

// Ratio 返回分母不超过 limit、最接近 x 的分数。
func Ratio(x float64, limit int64) (num, den int64) {
	exact := new(big.Rat).SetFloat64(x)
	if exact.Denom().IsInt64() && exact.Denom().Int64() <= limit {
		return exact.Num().Int64(), exact.Denom().Int64()
	}
	n, d := new(big.Int).Set(exact.Num()), new(big.Int).Set(exact.Denom())
	p0, q0, p1, q1 := int64(0), int64(1), int64(1), int64(0)
	for {
		a := new(big.Int).Div(n, d)
		if next := new(big.Int).Add(new(big.Int).Mul(a, big.NewInt(q1)), big.NewInt(q0)); next.Cmp(big.NewInt(limit)) > 0 {
			break
		}
		p0, q0, p1, q1 = p1, q1, p0+a.Int64()*p1, q0+a.Int64()*q1
		n, d = d, new(big.Int).Sub(n, new(big.Int).Mul(a, d))
	}
	k := (limit - q0) / q1
	one, two := big.NewRat(p0+k*p1, q0+k*q1), big.NewRat(p1, q1)
	away := func(r *big.Rat) *big.Rat { return new(big.Rat).Abs(new(big.Rat).Sub(r, exact)) }
	if away(two).Cmp(away(one)) <= 0 {
		return p1, q1
	}
	return p0 + k*p1, q0 + k*q1
}
