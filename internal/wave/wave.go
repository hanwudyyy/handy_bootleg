// Package wave 用盲文点阵画波形，不使用颜色。
package wave

import (
	"context"
	"fmt"
	"math"
	"slices"
	"strings"

	"handy_bootleg/internal/project"
)

const rows = 3 // 命令行里每个声道占几行

// dots 是盲文字符里 [列][行] 对应的点。
var dots = [2][4]rune{{0x01, 0x02, 0x04, 0x40}, {0x08, 0x10, 0x20, 0x80}}

// Draw 返回多行文字：左右声道波形、标记行（! 爆音，| 文件接缝）、时间轴。
func Draw(ctx context.Context, p *project.Project, track string, start, end float64, width int) ([]string, error) {
	peaks, clipped, err := p.Envelope(ctx, track, start, end, width*2)
	if err != nil {
		return nil, err
	}
	var lines []string
	for ch, side := range []string{"L", "R"} {
		one := make([]float64, len(peaks))
		for i := range peaks {
			one[i] = peaks[i][ch]
		}
		for i, row := range Braille(one, rows) {
			name := " "
			if i == rows/2 {
				name = side
			}
			lines = append(lines, name+" "+row)
		}
	}
	marks := []byte(strings.Repeat(" ", width))
	for _, c := range p.Clips(track) {
		for _, t := range []float64{c.ToTimeline(0), c.ToTimeline(c.Media.Duration)} {
			if start < t && t < end {
				marks[min(width-1, int((t-start)/(end-start)*float64(width)))] = '|'
			}
		}
	}
	for i := range marks {
		if clipped[i*2] || clipped[i*2+1] {
			marks[i] = '!'
		}
	}
	if text := strings.TrimRight(string(marks), " "); text != "" {
		lines = append(lines, "  "+text)
	}
	return append(lines, "  "+Axis(start, end, width)), nil
}

// Braille 把峰值画成 rows 行文字，每个峰值占半格宽；从中线向上下伸展，静音也保留中线。
func Braille(peaks []float64, rows int) []string {
	height := rows * 4
	out := make([]string, rows)
	for row := range out {
		cells := slices.Repeat([]rune{0x2800}, len(peaks)/2)
		for i := range len(cells) * 2 {
			reach := max(0.5, min(1, max(0, peaks[i]))*float64(height)/2)
			for k, dot := range dots[i%2] {
				if math.Abs(float64(row*4+k)-float64(height-1)/2) <= reach {
					cells[i/2] |= dot
				}
			}
		}
		out[row] = string(cells)
	}
	return out
}

// Axis 是时间轴，每 16 格写一个时刻。
func Axis(start, end float64, width int) string {
	line := []byte(strings.Repeat(" ", width))
	for column := 0; column < width-8; column += 16 {
		n := int(start + (end-start)*float64(column)/float64(width))
		copy(line[column:], fmt.Sprintf("%d:%02d:%02d", n/3600, n/60%60, n%60))
	}
	return strings.TrimRight(string(line), " ")
}
