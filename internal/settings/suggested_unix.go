//go:build !windows

package settings

import (
	"path/filepath"
	"strings"
	"syscall"
)

// Suggested 是建议的文件夹：素材在外接盘上就用同一块盘，不占主硬盘。footage 可以为空。
func Suggested(footage string) string {
	if parts := strings.Split(footage, "/"); len(parts) > 3 && parts[1] == "Volumes" {
		if disk := filepath.Join("/Volumes", parts[2]); syscall.Access(disk, 2) == nil {
			return filepath.Join(disk, "bootleg")
		}
	}
	return "~/Movies/bootleg"
}
