package lang

import (
	"go/ast"
	"go/parser"
	"go/token"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"
	"unicode"
)

// 不给用户看、不需要翻译的。
var internal = []string{`[/\s,，]+`, `^\d+\s*[.、．)）]\s*`}

func chinese(s string) bool {
	return strings.ContainsFunc(s, func(r rune) bool {
		return unicode.Is(unicode.Han, r) || strings.ContainsRune("，。、；：（）？“”", r)
	})
}

// literal 是一段文字，包括用 + 接起来的。
func literal(x ast.Expr) (string, bool) {
	switch x := x.(type) {
	case *ast.BasicLit:
		if x.Kind == token.STRING {
			s, err := strconv.Unquote(x.Value)
			return s, err == nil
		}
	case *ast.BinaryExpr:
		a, left := literal(x.X)
		b, right := literal(x.Y)
		return a + b, left && right && x.Op == token.ADD
	}
	return "", false
}

// TestComplete 核对源码里每一句中文都有英文，也没有多余的译文。
func TestComplete(t *testing.T) {
	files, _ := filepath.Glob("../*/*.go")
	used := map[string]bool{}
	for _, file := range files {
		if strings.HasSuffix(file, "_test.go") || strings.Contains(file, "footage") || filepath.Base(file) == "english.go" {
			continue
		}
		set := token.NewFileSet()
		tree, err := parser.ParseFile(set, file, nil, 0)
		if err != nil {
			t.Fatal(err)
		}
		ast.Inspect(tree, func(n ast.Node) bool {
			x, ok := n.(ast.Expr)
			if !ok {
				return true
			}
			text, ok := literal(x)
			if ok && chinese(text) && !slices.Contains(internal, text) {
				used[text] = true
				if english[text] == "" {
					t.Errorf("%s 没有英文：%q", set.Position(x.Pos()), text)
				}
			}
			return !ok
		})
	}
	for text := range english {
		if !used[text] {
			t.Errorf("用不到的译文：%q", text)
		}
	}
}

var verb = regexp.MustCompile(`%[-+0# ]*[0-9]*(?:\.[0-9]+)?(?:\[(\d+)\])?([a-zA-Z%])`)

// verbs 是格式里每个参数的写法，按参数的先后。
func verbs(format string) map[int]string {
	out, next := map[int]string{}, 1
	for _, m := range verb.FindAllStringSubmatch(format, -1) {
		if m[2] == "%" {
			continue
		}
		if m[1] != "" {
			next, _ = strconv.Atoi(m[1])
		}
		out[next] = strings.Replace(m[0], "["+m[1]+"]", "", 1)
		next++
	}
	return out
}

func TestTranslations(t *testing.T) {
	for text, translated := range english {
		a, b := verbs(text), verbs(translated)
		if len(a) != len(b) {
			t.Errorf("参数个数不同：%q → %q", text, translated)
		}
		for i, v := range a {
			if b[i] != v {
				t.Errorf("第 %d 个参数不同：%q → %q", i, text, translated)
			}
		}
		if chinese(translated) && text != "中文" {
			t.Errorf("译文里还有中文：%q", translated)
		}
		if strings.Count(text, "\n") != strings.Count(translated, "\n") {
			t.Errorf("行数不同：%q → %q", text, translated)
		}
	}
}

func TestUse(t *testing.T) {
	defer func() { current = Chinese }()
	for _, key := range []string{"LC_ALL", "LC_MESSAGES"} {
		t.Setenv(key, "")
	}
	for _, x := range [][3]string{{"zh", "en_US.UTF-8", Chinese}, {"en", "zh_CN.UTF-8", English}, {"auto", "zh_CN.UTF-8", Chinese}, {"", "zh_TW.UTF-8", Chinese},
		{"auto", "en_US.UTF-8", English}, {"auto", "ja_JP.UTF-8", English}, {"乱写", "zh_CN.UTF-8", Chinese}} {
		t.Setenv("LANG", x[1])
		if Use(x[0]); Now() != x[2] {
			t.Errorf("设置 %q、系统 %q：用了 %s", x[0], x[1], Now())
		}
	}
	Use(English)
	if got := F("偏移    %+.1f ms（录音比视频%s开始 %.3f 秒）", -1500.0, T("早"), 1.5); got != "Offset  -1500.0 ms (the recording starts 1.500 s before the video)" {
		t.Error(got)
	}
	if T("没有译文") != "没有译文" {
		t.Error("没有译文时应当用原文")
	}
}
