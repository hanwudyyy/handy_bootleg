// Package temp 管理中间文件：写在成片旁边的 .bootleg-tmp 里，同一块盘，不占系统盘。
package temp

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"syscall"

	"handy_bootleg/internal/settings"
)

const name = ".bootleg-tmp"

// Space 建一个放中间文件的文件夹，名字里有进程号；用完调用 done 删掉。
// folder 为空或不能写时用系统的临时文件夹。
func Space(folder string) (path string, done func(), err error) {
	if folder != "" {
		if folder, err = filepath.Abs(folder); err == nil {
			parent := filepath.Join(folder, name)
			os.Mkdir(parent, 0o755)
			if path, err = os.MkdirTemp(parent, fmt.Sprintf("%d-*", os.Getpid())); err == nil {
				settings.NotePlace(folder)
				return path, func() { Clean([]string{path}) }, nil
			}
		}
	}
	path, err = os.MkdirTemp("", fmt.Sprintf("bootleg-%d-*", os.Getpid()))
	return path, func() { Clean([]string{path}) }, err
}

var owner = regexp.MustCompile(`^(?:bootleg-)?(\d+)-`)

// Leftovers 是中途被强行结束的 bootleg 留下的文件夹；还在运行的不算。
func Leftovers() []string {
	found, _ := filepath.Glob(filepath.Join(os.TempDir(), "bootleg-*-*"))
	for _, place := range settings.Places() {
		entries, _ := os.ReadDir(filepath.Join(place, name)) // 文件夹名里可能有通配符，不用 Glob
		for _, e := range entries {
			found = append(found, filepath.Join(place, name, e.Name()))
		}
	}
	var out []string
	for _, path := range found {
		if m := owner.FindStringSubmatch(filepath.Base(path)); m != nil {
			pid, _ := strconv.Atoi(m[1])
			if info, err := os.Lstat(path); err == nil && info.IsDir() && !running(pid) {
				out = append(out, path)
			}
		}
	}
	return out
}

// Size 是这些文件夹一共占多少字节。
func Size(folders []string) (total int64) {
	for _, folder := range folders {
		filepath.WalkDir(folder, func(_ string, e fs.DirEntry, err error) error {
			if err == nil && e.Type().IsRegular() {
				if info, err := e.Info(); err == nil {
					total += info.Size()
				}
			}
			return nil
		})
	}
	return total
}

// Clean 删除这些文件夹；.bootleg-tmp 空了也一起删掉。
func Clean(folders []string) {
	for _, folder := range folders {
		os.RemoveAll(folder)
		if parent := filepath.Dir(folder); filepath.Base(parent) == name {
			os.Remove(parent) // 别的 bootleg 还在用时不是空的，删不掉
		}
	}
}

func running(pid int) bool { return !errors.Is(syscall.Kill(pid, 0), syscall.ESRCH) }
