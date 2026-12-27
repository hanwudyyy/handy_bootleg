package tui

import (
	"image/color"
	"strings"

	"charm.land/bubbles/v2/filepicker"
	"charm.land/bubbles/v2/help"
	"charm.land/huh/v2"
	"charm.land/lipgloss/v2"

	"handy_bootleg/internal/lang"
)

// 每种颜色只管一件事：lavender 标题和视频（iris 是它深一档，相邻的视频源用来区分），glacier 音频，orchid 按键正在作用的地方，
// mint 当前的值、已勾选、完成，amber 需要注意，coral 错误和削波。
var palettes = map[string]map[string]string{
	"dark": {"canvas": "#141318", "line": "#393442", "text": "#EAE6F0", "secondary": "#A19BAE", "muted": "#706A7E",
		"lavender": "#B69CFF", "iris": "#8E78CC", "orchid": "#F18BC3", "mint": "#82D8B5", "amber": "#E9BF80", "coral": "#F08091",
		"glacier": "#8DBCE8", "sel": "#2A2635", "ink": "#141318"},
	"light": {"canvas": "#F7F4EF", "line": "#D5CEDA", "text": "#312B3A", "secondary": "#5F576B", "muted": "#82798C",
		"lavender": "#7952BD", "iris": "#5B3A96", "orchid": "#B44483", "mint": "#287D60", "amber": "#94621C", "coral": "#B94259",
		"glacier": "#386DA5", "sel": "#E9E0F4", "ink": "#F7F4EF"},
}

var glyphs = map[string]string{"mint": "✓", "amber": "!", "coral": "✗", "glacier": "•", "muted": "•"} // 各种状态的记号

type theme struct {
	name   string
	colors map[string]color.Color
	styles map[string]lipgloss.Style
	form   *huh.Styles
}

func newTheme(name string) *theme {
	t := &theme{name: name, colors: map[string]color.Color{}, styles: map[string]lipgloss.Style{}}
	for key, hex := range palettes[name] {
		t.colors[key] = lipgloss.Color(hex)
	}
	f := huh.ThemeBase(name == "dark")
	f.Focused.Base = f.Focused.Base.BorderForeground(t.colors["line"])
	f.Focused.Title = t.style("bold lavender")
	f.Focused.Description = t.style("secondary")
	f.Focused.ErrorIndicator = t.style("coral").SetString(" ✗")
	f.Focused.ErrorMessage = t.style("coral").SetString("✗ ")
	f.Focused.SelectSelector = t.style("bold orchid").SetString("> ")
	f.Focused.MultiSelectSelector = f.Focused.SelectSelector
	f.Focused.Option = t.style("text")
	f.Focused.SelectedOption = t.style("mint")
	f.Focused.UnselectedOption = t.style("text")
	f.Focused.SelectedPrefix = t.style("mint").SetString("✓ ")
	f.Focused.UnselectedPrefix = t.style("muted").SetString("• ")
	f.Focused.FocusedButton = t.style("bold ink on orchid").Padding(0, 2).MarginRight(1)
	f.Focused.BlurredButton = t.style("lavender on sel").Padding(0, 2).MarginRight(1)
	f.Focused.TextInput.Cursor = t.style("mint")
	f.Focused.TextInput.Prompt = t.style("orchid")
	f.Focused.TextInput.Text = t.style("text")
	f.Focused.TextInput.Placeholder = t.style("muted")
	f.Blurred = f.Focused
	f.Blurred.Base = f.Blurred.Base.BorderStyle(lipgloss.HiddenBorder())
	t.form = f
	return t
}

// style 的写法如 "bold ink on orchid"：粗体，ink 色的字，orchid 色的底。
func (t *theme) style(spec string) lipgloss.Style {
	s, ok := t.styles[spec]
	if !ok {
		text, back, _ := strings.Cut(spec, " on ")
		text, bold := strings.CutPrefix(text, "bold ")
		s = lipgloss.NewStyle().Foreground(t.colors[text]).Bold(bold)
		if back != "" {
			s = s.Background(t.colors[back])
		}
		t.styles[spec] = s
	}
	return s
}

func (t *theme) paint(spec, text string) string {
	if text == "" {
		return ""
	}
	return t.style(spec).Render(text)
}

func (t *theme) help(width int) help.Model {
	h := help.New()
	h.SetWidth(width)
	h.Styles.ShortKey, h.Styles.ShortDesc = t.style("secondary"), t.style("muted")
	h.Styles.ShortSeparator, h.Styles.Ellipsis = t.style("line"), t.style("line")
	return h
}

func (t *theme) files() filepicker.Styles {
	s := filepicker.DefaultStyles()
	s.Cursor, s.Selected = t.style("bold orchid"), t.style("mint")
	s.Directory, s.Symlink, s.File = t.style("lavender"), t.style("lavender"), t.style("text")
	s.DisabledFile, s.DisabledCursor, s.DisabledSelected = t.style("muted"), t.style("muted"), t.style("muted")
	s.EmptyDirectory = t.style("muted").PaddingLeft(2).SetString(lang.T("没有文件"))
	return s
}

// finish 给没有上色的格子补上底色和字色；behind 为真时整体变暗，衬托上面的对话框。
func (t *theme) finish(c *lipgloss.Canvas, behind bool) {
	canvas, text := t.colors["canvas"], t.colors["text"]
	for y := range c.Height() {
		for x := range c.Width() {
			cell := c.CellAt(x, y)
			if cell == nil || cell.Width == 0 { // 全角字的后一半
				continue
			}
			if cell.Style.Bg == nil {
				cell.Style.Bg = canvas
			}
			if cell.Style.Fg == nil {
				cell.Style.Fg = text
			}
			if behind {
				cell.Style.Fg, cell.Style.Bg = blend(cell.Style.Fg, canvas), blend(cell.Style.Bg, canvas)
			}
		}
	}
}

// blend 是 a 盖上六成的 b。
func blend(a, b color.Color) color.Color {
	r1, g1, b1, _ := a.RGBA()
	r2, g2, b2, _ := b.RGBA()
	mix := func(x, y uint32) uint8 { return uint8((x*4 + y*6) / 10 >> 8) }
	return color.RGBA{mix(r1, r2), mix(g1, g2), mix(b1, b2), 255}
}
