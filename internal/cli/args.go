package cli

import (
	"cmp"
	"context"
	"fmt"
	"math"
	"slices"
	"strconv"
	"strings"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/project"
)

// command 是一条命令的写法。
//
// 不用现成的解析库：它们不支持 --mic1 A.wav B.wav 这样一个选项带几个值的写法。
type command struct {
	name, help, note string
	group            string // 接下来添加的选项在说明里归在哪个标题下
	places, options  []*param
	run              func(context.Context) error
}

// param 是一个位置参数或选项。
type param struct {
	names      []string // 选项的写法，如 -o、--output；位置参数没有
	meta, help string   // meta 是说明里代表数值的字，开关没有
	group      string
	many       bool // 可以给几个值
	optional   bool // 位置参数可以不写
	choices    []string
	set        func(values []string) error
}

// place 添加一个位置参数。
func (c *command) place(meta, help string, set func([]string) error) *param {
	x := &param{meta: meta, help: help, set: set}
	c.places = append(c.places, x)
	return x
}

// option 添加一个选项；names 以空格分隔。
func (c *command) option(names, meta, help string, set func([]string) error) *param {
	x := &param{names: strings.Fields(names), meta: meta, help: help, group: c.group, set: set}
	c.options = append(c.options, x)
	return x
}

// toggle 添加一个开关。
func (c *command) toggle(names, help string, target *bool) {
	c.option(names, "", help, func([]string) error { *target = true; return nil })
}

func (x *param) several() *param               { x.many = true; return x }
func (x *param) maybe() *param                 { x.optional = true; return x }
func (x *param) only(choices ...string) *param { x.choices = choices; return x }

func (x *param) label() string {
	if len(x.names) == 0 {
		return x.meta
	}
	return x.names[len(x.names)-1]
}

func (x *param) apply(values []string) error {
	for _, v := range values {
		if x.choices != nil && !slices.Contains(x.choices, v) {
			return usage("%s 不能是 %s，可选 %s", x.label(), v, strings.Join(x.choices, lang.T("、")))
		}
	}
	if err := x.set(values); err != nil {
		return usage("%s：%v", x.label(), err)
	}
	return nil
}

// usageError 是命令写错了。
type usageError struct{ text string }

func (e usageError) Error() string { return e.text }

func usage(format string, args ...any) error { return usageError{lang.F(format, args...)} }

const errHelp = lang.Error("要看说明")

// isOption 表示 arg 是选项，不是数值；-3 和 -0:05 是数值。
func isOption(arg string) bool {
	return len(arg) > 1 && arg[0] == '-' && !strings.ContainsRune(".0123456789", rune(arg[1]))
}

func (c *command) parse(args []string) error {
	var loose []string
	for i := 0; i < len(args); i++ {
		if args[i] == "--" {
			loose = append(loose, args[i+1:]...)
			break
		}
		if !isOption(args[i]) {
			loose = append(loose, args[i])
			continue
		}
		name, value, attached := strings.Cut(args[i], "=")
		if name[1] != '-' && len(name) > 2 { // -o成片.mkv、-yo 成片.mkv
			name, value, attached = args[i][:2], args[i][2:], true
		}
		x, err := c.find(name)
		if err != nil {
			return err
		}
		var values []string
		switch {
		case x.meta == "" && attached && name[1] != '-':
			args[i] = "-" + value
			i--
		case x.meta == "" && attached:
			return usage("%s 不带数值", x.label())
		case x.meta == "":
		case attached:
			values = []string{value}
		default:
			for i+1 < len(args) && !isOption(args[i+1]) && (x.many || len(values) == 0) {
				i++
				values = append(values, args[i])
			}
			if len(values) == 0 {
				return usage("%s 后面缺少 %s", x.label(), x.meta)
			}
		}
		if err := x.apply(values); err != nil {
			return err
		}
	}
	var missing []string
	for _, x := range c.places {
		count := min(1, len(loose))
		if x.many {
			count = len(loose)
		}
		if count > 0 {
			if err := x.apply(loose[:count]); err != nil {
				return err
			}
		} else if !x.optional {
			missing = append(missing, x.meta)
		}
		loose = loose[count:]
	}
	if len(missing) > 0 {
		return usage("缺少 %s", strings.Join(missing, lang.T("、")))
	}
	if len(loose) > 0 {
		return usage("多余的参数：%s", strings.Join(loose, " "))
	}
	return nil
}

// find 按名字找选项；长的名字可以只写开头，只要不会混淆。
func (c *command) find(name string) (*param, error) {
	if name == "-h" || name == "--help" {
		return nil, errHelp
	}
	var found *param
	var names []string
	for _, x := range c.options {
		for _, n := range x.names {
			if n == name {
				return x, nil
			}
			if strings.HasPrefix(name, "--") && strings.HasPrefix(n, name) {
				found, names = x, append(names, n)
			}
		}
	}
	switch len(names) {
	case 0:
		return nil, usage("没有 %s 这个参数", name)
	case 1:
		return found, nil
	}
	return nil, usage("%s 可能是 %s，请写完整", name, strings.Join(names, lang.T("、")))
}

// usage 是命令的说明。
func (c *command) usage() string {
	var out strings.Builder
	fmt.Fprintf(&out, lang.T("用法：bootleg %s"), c.name)
	for _, x := range c.places {
		text := x.meta
		if x.many {
			text += " …"
		}
		if x.optional {
			text = "[" + text + "]"
		}
		out.WriteString(" " + text)
	}
	fmt.Fprintf(&out, " %s\n\n%s\n", lang.T("[参数]"), lang.T(c.help))
	if c.note != "" {
		out.WriteString(lang.T(c.note) + "\n")
	}
	const column = 26
	line := func(left, help string) {
		if len(left) > column-2 { // 太长时说明另起一行
			left += "\n" + strings.Repeat(" ", column+2)
		}
		fmt.Fprintf(&out, "  %-*s%s\n", column, left, help)
	}
	out.WriteString("\n")
	for _, x := range c.places {
		line(x.meta, x.about())
	}
	last := ""
	for _, x := range c.options {
		if x.help == "" { // 说明里不单独列出
			continue
		}
		if group := cmp.Or(x.group, "参数"); group != last {
			fmt.Fprintf(&out, "\n%s\n", lang.T(group))
			last = group
		}
		left := strings.Join(x.names, ", ")
		if x.meta != "" {
			left += " " + x.meta
		}
		if x.many {
			left += " …"
		}
		line(left, x.about())
	}
	return out.String()
}

func (x *param) about() string {
	if x.choices == nil {
		return lang.T(x.help)
	}
	return lang.F("%s（%s）", lang.T(x.help), strings.Join(x.choices, lang.T("、")))
}

// one 把一个值存进 target。
func one[T any](target *T, read func(string) (T, error)) func([]string) error {
	return func(values []string) (err error) {
		*target, err = read(values[0])
		return err
	}
}

// given 与 one 相同，target 为 nil 表示没有写。
func given[T any](target **T, read func(string) (T, error)) func([]string) error {
	return func(values []string) error {
		value, err := read(values[0])
		*target = &value
		return err
	}
}

func all(target *[]string) func([]string) error {
	return func(values []string) error { *target = values; return nil }
}

func text(value string) (string, error) { return value, nil }

func decimal(value string) (float64, error) {
	x, err := strconv.ParseFloat(value, 64)
	if err != nil || math.IsInf(x, 0) || math.IsNaN(x) {
		return 0, fmt.Errorf(lang.T("%s 不是数字"), value)
	}
	return x, nil
}

func integer(value string) (int, error) {
	x, err := strconv.Atoi(value)
	if err != nil {
		return 0, fmt.Errorf(lang.T("%s 不是整数"), value)
	}
	return x, nil
}

// position 是时间线上的位置，可以早于开头。
func position(value string) (float64, error) {
	if rest, early := strings.CutPrefix(value, "-"); early {
		x, err := project.ParseTime(rest)
		return -x, err
	}
	return project.ParseTime(value)
}

func numbers(values []int) (out []string) {
	for _, v := range values {
		out = append(out, strconv.Itoa(v))
	}
	return out
}
