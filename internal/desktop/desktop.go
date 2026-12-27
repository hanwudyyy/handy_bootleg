//go:build !windows

// Package desktop 处理系统通知、显示文件和外观。
package desktop

import (
	"os/exec"
	"runtime"
	"strings"
)

const RevealLabel = "在访达中显示"
const CanReveal = runtime.GOOS == "darwin"

// Open 启动一条命令，不等它结束；测试时换掉。
var Open = func(name string, args ...string) {
	if cmd := exec.Command(name, args...); CanReveal && cmd.Start() == nil {
		go cmd.Wait()
	}
}

func Notify(text string) {
	Open("osascript", "-e", "on run argv", "-e",
		`display notification (item 1 of argv) with title "handy_bootleg" sound name "Glass"`, "-e", "end run", text)
}

func Reveal(path string) { Open("open", "-R", path) }

// Dark 表示 macOS 现在是不是深色外观；其他系统按深色。
func Dark() bool {
	out, _ := exec.Command("defaults", "read", "-g", "AppleInterfaceStyle").Output()
	return !CanReveal || strings.TrimSpace(string(out)) == "Dark"
}
