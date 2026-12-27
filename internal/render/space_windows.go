package render

import (
	"os"
	"path/filepath"

	"golang.org/x/sys/windows"
)

func available(dir string) (float64, bool) {
	// 导出目录可能还没建。
	for {
		name, err := windows.UTF16PtrFromString(dir)
		if err != nil {
			return 0, false
		}
		var free uint64
		err = windows.GetDiskFreeSpaceEx(name, &free, nil, nil)
		if err == nil {
			return float64(free), true
		}
		parent := filepath.Dir(dir)
		if !os.IsNotExist(err) || parent == dir {
			return 0, false
		}
		dir = parent
	}
}
