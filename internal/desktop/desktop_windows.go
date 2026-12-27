package desktop

import (
	"os"
	"os/exec"
	"path/filepath"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

const CanReveal = true
const RevealLabel = "在资源管理器中显示"

// 通知文字只经环境变量传入，不拼进脚本。
const balloon = `
Add-Type -AssemblyName System.Windows.Forms
$icon = New-Object System.Windows.Forms.NotifyIcon
$icon.Icon = [System.Drawing.SystemIcons]::Information
$icon.Visible = $true
try {
    $icon.ShowBalloonTip(4000, 'handy_bootleg', $env:BOOTLEG_NOTIFICATION, 'Info')
    Start-Sleep -Seconds 5
} finally { $icon.Dispose() }`

var Open = func(name string, args ...string) {
	cmd := exec.Command(name)
	cmd.SysProcAttr = &windows.SysProcAttr{CreationFlags: windows.CREATE_NO_WINDOW}
	if name == "explorer.exe" {
		cmd.SysProcAttr.CmdLine = `explorer.exe /select,"` + args[0] + `"`
	} else {
		cmd.SysProcAttr.HideWindow = true
		cmd.Args = append(cmd.Args, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", balloon)
		cmd.Env = append(os.Environ(), "BOOTLEG_NOTIFICATION="+args[0])
	}
	if cmd.Start() == nil {
		go cmd.Wait()
	}
}

func Notify(text string) { Open("powershell.exe", text) }
func Reveal(path string) {
	if full, err := filepath.Abs(path); err == nil {
		Open("explorer.exe", full)
	}
}

func Dark() bool {
	key, err := registry.OpenKey(registry.CURRENT_USER, `Software\Microsoft\Windows\CurrentVersion\Themes\Personalize`, registry.QUERY_VALUE)
	if err != nil {
		return true
	}
	defer key.Close()
	light, _, err := key.GetIntegerValue("AppsUseLightTheme")
	return err != nil || light == 0
}
