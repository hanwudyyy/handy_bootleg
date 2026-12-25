// Package lang 决定程序用中文还是英文。源码里写中文，英文在 english.go 里按中文原文查。
package lang

import (
	"fmt"
	"os"
	"os/exec"
	"strings"
)

const (
	Chinese = "zh"
	English = "en"
)

var current = Chinese

// Now 是正在用的语言。
func Now() string { return current }

// Use 换成 name；auto 为跟随系统。环境变量 BOOTLEG_LANG 优先。
func Use(name string) {
	if set := os.Getenv("BOOTLEG_LANG"); set != "" {
		name = set
	}
	if name != Chinese && name != English {
		name = system()
	}
	current = name
}

// system 是系统的语言：先看终端的 LC_ALL、LC_MESSAGES、LANG，都没有时看 macOS 的首选语言。
func system() string {
	for _, key := range []string{"LC_ALL", "LC_MESSAGES", "LANG"} {
		if value := os.Getenv(key); value != "" && !strings.HasPrefix(value, "C") && value != "POSIX" {
			return pick(value)
		}
	}
	out, _ := exec.Command("defaults", "read", "-g", "AppleLanguages").Output()
	return pick(strings.Trim(string(out), "( \n\""))
}

func pick(locale string) string {
	if strings.HasPrefix(strings.ToLower(locale), Chinese) {
		return Chinese
	}
	return English
}

// T 是 text 在当前语言里的写法；没有译文就用原文。
func T(text string) string {
	if current == English {
		if translated, ok := english[text]; ok {
			return translated
		}
	}
	return text
}

// F 与 fmt.Sprintf 相同，格式先翻译。
func F(format string, args ...any) string { return fmt.Sprintf(T(format), args...) }

// Error 是内容固定的错误，显示时才翻译。
type Error string

func (e Error) Error() string { return T(string(e)) }
