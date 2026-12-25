package tui

import (
	"slices"
	"strings"

	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/wave"
)

const (
	lineMargin = 8 // 时间线左侧留给名称的宽度
	waveMargin = 4
)

type cell struct{ text, style string }

// lane 是绘图区的一行，逐格上色；全角字的后一格为空文字。
type lane struct {
	name  string
	cells []cell
}

func newLane(name string, width int) lane {
	return lane{name, slices.Repeat([]cell{{" ", ""}}, width)}
}

// put 从第 column 格写起，颜色不变。
func (l lane) put(column int, text string) {
	for text != "" {
		letter, width := ansi.FirstGraphemeCluster(text, ansi.GraphemeWidth)
		if letter == "" || column+width > len(l.cells) {
			return
		}
		text = text[len(letter):]
		for i := range width {
			l.cells[column+i].text = pick(i == 0, letter, "")
		}
		column += width
	}
}

func (l lane) fill(low, high int, text, style string) {
	for i := low; i < high; i++ {
		l.cells[i] = cell{text, style}
	}
}

func (l lane) draw(t *theme, margin int) string {
	var out strings.Builder
	out.WriteString(t.paint("secondary", fit(l.name, margin)))
	for i := 0; i < len(l.cells); {
		style, text := l.cells[i].style, ""
		for ; i < len(l.cells) && l.cells[i].style == style; i++ {
			text += l.cells[i].text
		}
		out.WriteString(pick(style == "", text, t.paint(style, text)))
	}
	return out.String()
}

// columns 是绘图区有多少格。
func (m *model) columns(margin int) int { return max(10, m.inner()-margin) }

func (m *model) column(time float64, width int) int {
	return int((time - m.view[0]) / (m.view[1] - m.view[0]) * float64(width))
}

// canvas 画光标、光标处的时间和时间轴。
func (m *model) canvas(lanes []lane, margin int, cursorStyle string) string {
	width := m.columns(margin)
	cursor := min(width-1, max(0, m.column(m.cursor, width)))
	for _, l := range lanes {
		c := &l.cells[cursor]
		if strings.Contains(c.style, " on ") { // 色块上反衬，空白处画竖线
			if c.text == "" {
				c = &l.cells[cursor-1]
			}
			c.style = "ink on " + cursorStyle
		} else {
			*c = cell{"│", cursorStyle}
		}
	}
	time, axis := newLane("", width), newLane("", width)
	text := m.stamp(m.cursor)
	time.fill(0, width, " ", cursorStyle)
	time.put(max(0, min(width-len(text), cursor-len(text)/2)), text)
	axis.fill(0, width, " ", "muted")
	axis.put(0, wave.Axis(m.view[0], m.view[1], width))
	var out []string
	for _, l := range append(lanes, time, axis) {
		out = append(out, l.draw(m.theme, margin))
	}
	return strings.Join(out, "\n")
}

// span 是一段时间占用的列；再短也占一格，不在画面里时 ok 为假。
func (m *model) span(start, end float64, width int) (low, high int, ok bool) {
	low, high = max(0, m.column(start, width)), min(width, max(m.column(end, width), m.column(start, width)+1))
	return low, high, end > m.view[0] && high > low
}

// block 画一段素材；末尾留一道细缝，与下一段分开。
func (m *model) block(l lane, start, end float64, name, color, ink string) {
	low, high, ok := m.span(start, end, len(l.cells))
	if !ok {
		return
	}
	l.fill(low, high, " ", ink+" on "+color)
	if high-low > 1 {
		l.cells[high-1] = cell{"▊", color}
	}
	if room := high - low - 3; room >= min(4, ansi.StringWidth(name)) {
		l.put(low+1, ansi.Truncate(name, room, "…"))
	}
}

func (m *model) drawTimeline(height int) string {
	p, width := m.p, m.columns(lineMargin)
	var out []lane
	add := func(name string) lane {
		out = append(out, newLane(name, width))
		return out[len(out)-1]
	}
	several := len(p.Lanes()) > 1
	if several {
		for _, x := range p.Lanes() {
			l := add(laneName(true, x.Number))
			for _, c := range x.Clips {
				m.block(l, c.Position, c.End(), stem(c.File), "sel", "text")
			}
		}
	}
	main := add(pick(several, lang.T("输出"), pick(p.HasVideo(), lang.T("视频"), lang.T("画面"))))
	for _, s := range m.scenes() {
		m.block(main, s.Start, s.End, pick(several, laneName(true, s.Video), stem(s.Clip.File)), "lavender", "ink")
	}
	here := m.gap()
	for i, v := range m.visuals() {
		if v.Picture != "" {
			m.block(main, v.Start, v.End, stem(v.Picture), "line", "text")
		} else if low, high, ok := m.span(v.Start, v.End, width); ok {
			main.fill(low, high, "╌", pick(i+1 == here, "text", "muted"))
		}
	}
	for _, t := range p.Tracks() {
		if project.IsMic(t) {
			l := add(title(t))
			for _, c := range p.Clips(t) {
				m.block(l, c.ToTimeline(0), c.ToTimeline(c.Media.Duration), stem(c.File), "sel", "glacier")
			}
		}
	}
	if 2*len(out)+5 <= height { // 放得下就隔行
		spaced := make([]lane, 0, 2*len(out))
		for _, l := range out {
			spaced = append(spaced, l, newLane("", width))
		}
		out = spaced
	}
	return m.canvas(out, lineMargin, "orchid")
}

func (m *model) drawWaves(height int) string {
	width := m.columns(waveMargin)
	if !contains(m.p.Tracks(), m.track) || height < 4 {
		return ""
	}
	rows, space := 1, 1 // 奇数行，中线才能落在一行正中；左右声道之间能空一行就空
	for n := 3; 2*n+2 <= height; n += 2 {
		rows, space = n, pick(2*n+3 <= height, 1, 0)
	}
	peaks, clipped, err := m.p.Envelope(background, m.track, m.view[0], m.view[1], width*2)
	if err != nil {
		return ""
	}
	var out []lane
	for ch, side := range []string{"L", "R"} {
		one := make([]float64, len(peaks))
		for i := range peaks {
			one[i] = peaks[i][ch]
		}
		for i, line := range wave.Braille(one, rows) {
			l := newLane(pick(i == rows/2, " "+side, ""), width)
			for x, r := range []rune(line) {
				style := pick(ch == 0, "glacier", "lavender")
				if clipped[2*x] || clipped[2*x+1] {
					style = "coral"
				}
				l.cells[x] = cell{pick(r == 0x2800, " ", string(r)), style}
			}
			out = append(out, l)
		}
		if ch == 0 && space > 0 {
			out = append(out, newLane("", width))
		}
	}
	return m.canvas(out, waveMargin, "text")
}

func contains(list []string, x string) bool { return slices.Contains(list, x) }

// laneName 是“视频 2”“机位 1”。
func laneName(video bool, number int) string {
	return lang.F(pick(video, "视频 %d", "机位 %d"), number)
}
