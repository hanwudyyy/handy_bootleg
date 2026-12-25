package project

import (
	"crypto/sha1"
	"encoding/gob"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// 工程旁的 .bootleg-cache：电平测量和声音比对的结果。删掉也没关系，需要时会重新计算。

// cachePath 是结果存在哪里。文件的位置、大小、修改时间有一样变了，就是另一个结果。
func (p *Project) cachePath(detail string, clips ...*Clip) (string, error) {
	var parts []string
	for _, c := range clips {
		info, err := os.Stat(c.File)
		if err != nil {
			return "", err
		}
		parts = append(parts, fmt.Sprintf("%s|%d|%d", resolve(c.File), info.Size(), info.ModTime().UnixNano()))
	}
	key := sha1.Sum([]byte(strings.Join(append(parts, detail), "|")))
	return filepath.Join(p.Folder(), ".bootleg-cache", fmt.Sprintf("%x.gob", key)), nil
}

// saveCache 写完才换上去，不会读到半个文件。
func saveCache(path string, value any) error {
	os.Mkdir(filepath.Dir(path), 0o755)
	f, err := os.CreateTemp(filepath.Dir(path), "*.tmp")
	if err != nil {
		return err
	}
	err = gob.NewEncoder(f).Encode(value)
	if closed := f.Close(); err == nil {
		err = closed
	}
	if err == nil {
		err = os.Rename(f.Name(), path)
	}
	if err != nil {
		os.Remove(f.Name())
	}
	return err
}

// loadCache 读出 value，没有或读不了时返回 false。
func loadCache(path string, value any) bool {
	f, err := os.Open(path)
	if err != nil {
		return false
	}
	defer f.Close()
	return gob.NewDecoder(f).Decode(value) == nil
}
