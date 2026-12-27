package tui

import (
	"fmt"
	"math"
	"path/filepath"
	"slices"
	"strconv"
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

// block 画一段素材；末尾留一道细缝，与下一段分开。窄得放不下名称时只写编号。
func (m *model) block(l lane, start, end float64, name, color, ink, number string) {
	low, high, ok := m.span(start, end, len(l.cells))
	if !ok {
		return
	}
	l.fill(low, high, " ", ink+" on "+color)
	if high-low > 1 {
		l.cells[high-1] = cell{"▊", color}
	}
	room := high - low - 3
	if number != "" && room < len(number)+5 {
		name = ""
	}
	name = strings.TrimSpace(number + " " + name)
	if name != "" && room >= min(4, ansi.StringWidth(name)) {
		l.put(low+1, ansi.Truncate(name, room, "…"))
	} else if number != "" && high-low > len(number) {
		l.put(low, number)
	}
}

// ---- 时间线：刻度，输出，各路视频，各个机位的声音；放大时最后一行标出现在看的是全长的哪一部分 ----

// micTracks 是有录音的机位。
func (m *model) micTracks() []string {
	return slices.DeleteFunc(slices.Clone(m.p.Tracks()), project.IsOriginal)
}

// plan 是每个机位几行、轨道之间空不空一行：先保证下面的列表有几行，再给波形和间隔；列表放得下，多出来的都给波形。
func (m *model) plan(height int) (rows int, spaced bool) {
	mics, lanes, listed := len(m.micTracks()), 1, m.partCount()
	if n := len(m.p.Lanes()); n > 1 {
		lanes += n
	}
	spare := max(0, height-2-lanes-mics-min(listed, 6))
	if mics > 0 {
		rows = 1 + min(2, spare/mics)
		spare -= (rows - 1) * mics
	}
	spaced = spare >= lanes+mics // 各轨道之间，以及与列表之间
	if spaced && mics > 0 {
		rows += min(6, max(0, spare-lanes-mics-max(0, listed-5))/mics)
	}
	return rows, spaced
}

func (m *model) drawTimeline(height int) string {
	p, width := m.p, m.columns(lineMargin)
	rows, spaced := m.plan(height)
	groups := [][]lane{{m.drawOutput(width)}}
	if lanes := p.Lanes(); len(lanes) > 1 {
		for _, x := range lanes {
			l := newLane(laneName(true, x.Number), width)
			for _, c := range x.Clips {
				m.block(l, c.Position, c.End(), stem(c.File), "sel", "text", "")
			}
			groups = append(groups, []lane{l})
		}
	}
	for _, t := range m.micTracks() {
		groups = append(groups, m.drawSound(t, width, rows))
	}
	cursor := min(width-1, max(0, m.column(m.cursor, width)))
	out := []lane{m.drawTicks(width, cursor)}
	for i, group := range groups {
		if spaced && i > 0 {
			out = append(out, newLane("", width))
		}
		out = append(out, group...)
	}
	for _, l := range out[1:] {
		l.mark(cursor)
	}
	out = append(out, m.drawWhole(width))
	if spaced {
		out = append(out, newLane("", width))
	}
	var lines []string
	for _, l := range out {
		lines = append(lines, l.draw(m.theme, lineMargin))
	}
	return strings.Join(lines, "\n")
}

// mark 画光标：空处画细线；正好在名称的字上时只反衬那个字。
func (l lane) mark(at int) {
	if l.cells[at].text == "" { // 全角字的后一半
		at--
	}
	c := &l.cells[at]
	_, ground, _ := strings.Cut(c.style, " on ")
	if !strings.Contains(" ▊╌", c.text) && (c.text < "⠀" || c.text > "⣿") {
		c.style = "ink on orchid"
		return
	}
	c.text = "│"
	switch ground {
	case "":
		c.style = "orchid"
	case "lavender", "iris":
		c.style = "ink on " + ground
	default:
		c.style = "orchid on " + ground
	}
}

var tickSteps = []int{1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600} // 秒；刻度的间隔

// drawTicks 是整分、整秒的刻度，和光标处的时间。
func (m *model) drawTicks(width, cursor int) lane {
	l := newLane("", width)
	l.fill(0, width, " ", "muted")
	step := tickSteps[len(tickSteps)-1]
	for _, s := range tickSteps {
		if float64(s)/(m.view[1]-m.view[0])*float64(width) >= 11 {
			step = s
			break
		}
	}
	for time := int(math.Ceil(m.view[0]/float64(step))) * step; time <= int(m.view[1]); time += step {
		if text := "╷" + brief(float64(time), 0); m.column(float64(time), width)+ansi.StringWidth(text) <= width {
			l.put(m.column(float64(time), width), text)
		}
	}
	text := " " + m.stamp(m.cursor) + " "
	low := max(0, min(width-len(text), cursor-len(text)/2))
	high := low + len(text)
	for i := low; i > 0 && l.cells[i-1].text != " "; i-- { // 不留下半截刻度
		l.cells[i-1].text = " "
	}
	for i := high; i < width && l.cells[i].text != " " && l.cells[i].text != "╷"; i++ {
		l.cells[i].text = " "
	}
	l.fill(low, high, " ", "orchid")
	l.put(low, text)
	return l
}

func (m *model) drawWhole(width int) lane {
	l, end := newLane("", width), m.p.End()
	if m.view[1]-m.view[0] > end-0.001 {
		return l
	}
	l.name = lang.T("全长")
	l.fill(0, width, "─", "line")
	low := min(width-1, int(m.view[0]/end*float64(width)))
	l.fill(low, min(width, max(low+1, int(math.Round(m.view[1]/end*float64(width))))), "━", "secondary")
	l.cells[min(width-1, int(m.cursor/end*float64(width)))] = cell{"┃", "orchid"}
	return l
}

// drawOutput 是成片的每一段，或每个选段，标着列表里的编号；不导出的部分是暗的。
func (m *model) drawOutput(width int) lane {
	p, listed, several := m.p, m.listed(), len(m.p.Lanes()) > 1
	l := newLane(pick(several, lang.T("输出"), pick(p.HasVideo(), lang.T("视频"), lang.T("画面"))), width)
	for _, s := range m.scenes() {
		m.block(l, s.Start, s.End, "", "sel", "muted", "")
	}
	ranges := p.Picks
	if len(ranges) == 0 {
		start, end := p.Range()
		ranges = []project.Pick{{Start: start, End: end}}
	}
	numbered := map[int]bool{} // 已经写过编号的段落
	for n, k := range ranges {
		titled := false
		for i, x := range m.parts() {
			a, b := max(x.Start, k.Start), min(x.End, k.End)
			if b-a < 0.001 {
				continue
			}
			name, number := "", ""
			switch {
			case listed == "picks":
				if !titled {
					number, name, titled = p.PickNumber(n), k.Name, true
				}
			case x.Scene != nil && !several:
				name = stem(x.Scene.Clip.File)
			case x.Scene == nil && x.Picture != "":
				name = filepath.Base(x.Picture)
			}
			if listed == "parts" && !numbered[i] {
				number, numbered[i] = strconv.Itoa(i+1), true
			}
			if x.Scene != nil {
				m.block(l, a, b, name, pick(x.Scene.Video%2 == 0, "iris", "lavender"), "ink", number)
			} else if x.Picture != "" {
				m.block(l, a, b, name, "line", "text", number)
			} else if low, high, ok := m.span(a, b, width); ok {
				l.fill(low, high, "╌", "secondary")
				label := or(number, pick(listed == "", lang.T("黑场"), "")) // 没有列表时，写明是什么画面
				if label != "" && high-low > ansi.StringWidth(label)+1 {
					l.put(low+1, label)
				}
			}
		}
	}
	return l
}

// waveform 是画好的波形；key 不变时不用重算。
type waveform struct {
	key   string
	lines []string
}

// drawSound 是机位的声音，有录音的地方有底色。
func (m *model) drawSound(track string, width, rows int) (out []lane) {
	p := m.p
	clips := p.Clips(track)
	key := fmt.Sprint(m.view, width, rows, p.Levels[track].Declip)
	for _, c := range clips {
		key += fmt.Sprint(c.File, c.Zero(), c.Drift)
	}
	if m.waveforms[track].key != key {
		loud, err := p.Loudness(background, track, m.view[0], m.view[1], width*2)
		if err != nil {
			loud = make([]float64, width*2)
		}
		m.waveforms[track] = waveform{key, wave.Braille(loud, rows)}
	}
	for i, line := range m.waveforms[track].lines {
		l, letters := newLane(pick(i == (rows-1)/2, title(track), ""), width), []rune(line)
		for n, c := range clips {
			low, high, ok := m.span(c.ToTimeline(0), c.ToTimeline(c.Media.Duration), width)
			if !ok {
				continue
			}
			for x := low; x < high; x++ {
				l.cells[x] = cell{string(letters[x]), "glacier on sel"}
			}
			if high-low > 1 && n < len(clips)-1 {
				l.cells[high-1] = cell{"▊", "sel"}
			}
		}
		out = append(out, l)
	}
	return out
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
