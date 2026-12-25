// Package desktop 与 macOS 桌面打交道：系统通知、在访达里显示、外观。其他系统上什么也不做。
package desktop

import (
	"os/exec"
	"runtime"
	"strings"
)

const Mac = runtime.GOOS == "darwin"

// Open 启动一条命令，不等它结束；测试时换掉。
var Open = func(name string, args ...string) {
	if cmd := exec.Command(name, args...); Mac && cmd.Start() == nil {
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
	return !Mac || strings.TrimSpace(string(out)) == "Dark"
}
