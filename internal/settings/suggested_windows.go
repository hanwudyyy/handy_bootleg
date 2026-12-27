package settings

import (
	"os"
	"path/filepath"
	"strings"

	"golang.org/x/sys/windows"
)

// Suggested 素材在别的盘时，先看能否在盘根目录建文件夹。
func Suggested(footage string) string {
	home, _ := os.UserHomeDir()
	path, _ := filepath.Abs(footage)
	drive := filepath.VolumeName(path)
	if footage != "" && drive != "" && !strings.EqualFold(drive, filepath.VolumeName(home)) && canCreateDir(drive+`\`) {
		return filepath.Join(drive+`\`, "bootleg")
	}
	return `~\Videos\bootleg`
}

func canCreateDir(root string) bool {
	name, err := windows.UTF16PtrFromString(root)
	if err != nil {
		return false
	}
	// 对目录，FILE_APPEND_DATA 就是 FILE_ADD_SUBDIRECTORY。
	share := uint32(windows.FILE_SHARE_READ | windows.FILE_SHARE_WRITE | windows.FILE_SHARE_DELETE)
	h, err := windows.CreateFile(name, windows.FILE_APPEND_DATA, share, nil, windows.OPEN_EXISTING, windows.FILE_FLAG_BACKUP_SEMANTICS, 0)
	if err != nil {
		return false
	}
	windows.CloseHandle(h)
	return true
}
