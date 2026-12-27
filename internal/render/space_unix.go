//go:build !windows

package render

import "syscall"

func available(dir string) (float64, bool) {
	var disk syscall.Statfs_t
	if syscall.Statfs(dir, &disk) != nil {
		return 0, false
	}
	return float64(disk.Bavail) * float64(disk.Bsize), true
}
