package tui

import (
	"path/filepath"
	"slices"
	"strings"

	"charm.land/bubbles/v2/viewport"
	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/lang"
)

const indent = 4 // 参数行左侧留给竖条和指针的宽度

// labelWidth 是参数行里名称占的宽度。
func labelWidth() int { return pick(lang.Now() == lang.English, 14, 10) }

// row 是列表里的一行；没有 id 的是小标题，没有 change 和 enter 的只供查看。
type row struct {
	id, label, value, note string
	tone                   string // 标题或内容的颜色；空则按能不能改、是不是当前行来定
	noteTone               string
	state                  string // 文件列表里的状态，见 glyphs
	tail                   bool   // 放不下时留结尾，用于路径
	check                  string // 内容前的记号：on、off，空为没有
	first, last            bool   // 已经是第一项、最后一项，←、→ 不能再改
	change                 func(step int)
	enter                  func()
	typed                  bool // 内容是数值，按数字键直接输入
}

func (r *row) usable() bool { return r.id != "" && (r.change != nil || r.enter != nil) }

// rows 是上下选择的列表：←→ 改值，回车编辑。
type rows struct {
	export, compact bool // 导出页对齐注释，窗口矮时省去组间空行
	files           bool // 文件列表：名称在左、时长在右，选中时下面多一行说明
	items           []row
	at              int
	follow          bool // 选中的行变了，要滚进来
	view            viewport.Model
	owner           []int // 画出来的每一行属于哪一项，-1 为小标题
}

// show 换内容；选中的还是原来那一行，它不在了就选最近的。
func (r *rows) show(items []row) {
	before := r.current()
	r.items = items
	if before != nil {
		r.selectID(before.id)
	}
	if usable := r.usable(); r.current() == nil && len(usable) > 0 {
		r.at = slices.MinFunc(usable, func(a, b int) int { return max(a-r.at, r.at-a) - max(b-r.at, r.at-b) })
	}
	r.follow = true
}

func (r *rows) selectID(id string) {
	if i := slices.IndexFunc(r.items, func(x row) bool { return x.id == id }); i >= 0 {
		r.at, r.follow = i, true
	}
}

func (r *rows) usable() (out []int) {
	for i := range r.items {
		if r.items[i].usable() {
			out = append(out, i)
		}
	}
	return out
}

func (r *rows) current() *row {
	if r.at < len(r.items) && r.items[r.at].usable() {
		return &r.items[r.at]
	}
	return nil
}

// step 移到上一行或下一行，到头时返回 false。
func (r *rows) step(step int) bool {
	usable := r.usable()
	at := slices.Index(usable, r.at) + step
	if at < 0 || at >= len(usable) {
		return false
	}
	r.at, r.follow = usable[at], true
	return true
}

func (r *rows) edge(last bool) {
	if usable := r.usable(); len(usable) > 0 {
		r.at, r.follow = usable[0], true
		if last {
			r.at = usable[len(usable)-1]
		}
	}
}

// height 是全部内容的行数。
func (r *rows) height() (n int) {
	for i := range r.items {
		n++
		if r.items[i].id == "" && i > 0 && !r.compact || r.files && i == r.at && r.items[i].note != "" {
			n++
		}
	}
	return n
}

func (r *rows) draw(t *theme, focused bool, width, height int) string {
	r.view.SetWidth(width)
	r.view.SetHeight(height)
	inner := width
	if r.height() > height {
		inner -= 2 // 留给滚动条
	}
	group := func(at int) (n int) {
		for i := range r.items[:min(at+1, len(r.items))] {
			if r.items[i].id == "" {
				n++
			}
		}
		return n
	}
	var lines []string
	r.owner = nil
	add := func(owner int, text string) {
		lines, r.owner = append(lines, ansi.Truncate(text, inner, "…")), append(r.owner, owner)
	}
	for i := range r.items {
		x, bar, pointer := &r.items[i], "  ", "  "
		here := i == r.at && x.usable()
		if focused && r.current() != nil && group(i) == group(r.at) {
			bar = t.paint("line", "┃ ")
		}
		if here {
			pointer = t.paint(pick(focused, "bold orchid", "muted"), "> ")
		}
		switch {
		case x.id == "":
			if i > 0 && !r.compact {
				add(-1, "")
			}
			add(-1, bar+t.paint("bold "+or(x.tone, "lavender"), x.label))
		case r.files:
			glyph := glyphs[x.state]
			if glyph != "" {
				glyph += " "
			}
			name := fit(x.label, inner-indent-ansi.StringWidth(glyph+x.value))
			add(i, bar+pointer+t.paint(pick(here && focused, "mint", "text"), name)+t.paint(x.state, glyph)+
				t.paint(or(x.tone, pick(here, "secondary", "muted")), x.value))
			if here && x.note != "" {
				add(i, bar+"  "+t.paint("muted", x.note))
			}
		default:
			now := here && focused
			left, right := "  ", ""
			if now && x.change != nil {
				left, right = t.paint(pick(x.first, "line", "bold orchid"), "← "), t.paint(pick(x.last, "line", "bold orchid"), " →")
			}
			mark := map[string]string{"on": t.paint("mint", "✓ "), "off": t.paint("muted", "• ")}[x.check]
			note, value := x.note, x.value
			if x.tail {
				room := inner - indent - labelWidth() - 2
				if ansi.StringWidth(value) > room {
					value = tail(value, room)
					if i := strings.IndexByte(value, filepath.Separator); i >= 0 {
						value = "…" + value[i:]
					}
				}
			}
			if note != "" && x.value != "" {
				gap := 2
				if r.export {
					gap = max(gap, 20-ansi.StringWidth(mark+value+right))
				}
				note = strings.Repeat(" ", gap) + note
			}
			add(i, bar+pointer+t.paint(pick(now, "text", "secondary"), fit(x.label, labelWidth()))+left+mark+
				t.paint(or(x.tone, pick(now, "mint", pick(x.usable(), "text", "secondary"))), value)+right+
				t.paint(or(x.noteTone, "muted"), note))
		}
	}
	r.view.SetContentLines(lines)
	if r.follow && r.current() != nil {
		first, last := slices.Index(r.owner, r.at), len(r.owner)-1
		for r.owner[last] != r.at {
			last--
		}
		if r.at == r.usable()[0] { // 第一行连同上面的标题
			first = 0
		}
		if first < r.view.YOffset() {
			r.view.SetYOffset(first)
		} else if last >= r.view.YOffset()+height {
			r.view.SetYOffset(last + 1 - height)
		}
	}
	r.follow = false
	return scrolled(t, &r.view)
}

// scrolled 在放不下时加一道滚动条。
func scrolled(t *theme, v *viewport.Model) string {
	total, height := v.TotalLineCount(), v.Height()
	if total <= height || height < 1 {
		return v.View()
	}
	size := max(1, height*height/total)
	top := v.YOffset() * (height - size) / (total - height)
	lines := strings.Split(v.View(), "\n")
	for i := range lines {
		bar := t.paint("line", "│")
		if i >= top && i < top+size {
			bar = t.paint("muted", "┃")
		}
		lines[i] = ansi.Truncate(lines[i], v.Width()-1, "") + bar
	}
	return strings.Join(lines, "\n")
}

// segment 是横排的几个选项，←→ 切换。
type segment struct {
	values, names []string
	now           string
}

func (s *segment) draw(t *theme, focused bool, width int, note string) string {
	var out strings.Builder
	for i, v := range s.values {
		style := "secondary"
		if v == s.now {
			style = pick(focused, "bold ink on orchid", "bold lavender on sel")
		}
		out.WriteString(t.paint(style, " "+s.names[i]+" ") + " ")
	}
	return fit(out.String(), width-ansi.StringWidth(note)) + t.paint("muted", note)
}

// step 是左边或右边的选项；到头时为空。
func (s *segment) step(step int) string {
	if at := slices.Index(s.values, s.now) + step; at >= 0 && at < len(s.values) {
		return s.values[at]
	}
	return ""
}

// under 是第 x 格上的选项。
func (s *segment) under(x int) string {
	for i, name := range s.names {
		if width := ansi.StringWidth(name) + 2; x < width {
			return s.values[i]
		} else if x -= width + 1; x < 0 {
			return ""
		}
	}
	return ""
}

func pick[T any](yes bool, a, b T) T {
	if yes {
		return a
	}
	return b
}

func or(text, other string) string { return pick(text != "", text, other) }
