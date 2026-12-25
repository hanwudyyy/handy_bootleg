// Package settings 是用户设置，存在 ~/.config/handy-bootleg/settings.json。
package settings

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
)

func file() string {
	base := os.Getenv("XDG_CONFIG_HOME")
	if base == "" {
		home, _ := os.UserHomeDir()
		base = filepath.Join(home, ".config")
	}
	return filepath.Join(base, "handy-bootleg", "settings.json")
}

func load() map[string]json.RawMessage {
	data := map[string]json.RawMessage{}
	if raw, err := os.ReadFile(file()); err != nil || json.Unmarshal(raw, &data) != nil || data == nil {
		return map[string]json.RawMessage{}
	}
	return data
}

// save 改一项，其余不变。记不住只是下次要再选一遍，不影响做事，所以不报错。
func save(key string, value any) {
	data := load()
	raw, err := encode(value)
	if err != nil {
		return
	}
	data[key] = raw
	if raw, err = encode(data); err != nil {
		return
	}
	path := file()
	if os.MkdirAll(filepath.Dir(path), 0o755) == nil && os.WriteFile(path+".tmp", raw, 0o644) == nil {
		os.Rename(path+".tmp", path)
	}
}

func encode(value any) ([]byte, error) {
	var out bytes.Buffer
	e := json.NewEncoder(&out)
	e.SetEscapeHTML(false)
	e.SetIndent("", "  ")
	err := e.Encode(value)
	return out.Bytes(), err
}

const recent = 8 // 最多记住几个工程

// Remember 记下最近打开过的工程，新的在前。
func Remember(path string) {
	if full, err := filepath.Abs(path); err == nil {
		path = full
	}
	if real, err := filepath.EvalSymlinks(path); err == nil {
		path = real
	}
	var known []string
	json.Unmarshal(load()["recent"], &known)
	known = append([]string{path}, slices.DeleteFunc(known, func(p string) bool { return p == path })...)
	save("recent", known[:min(recent, len(known))])
}

// Places 是放过中间文件的文件夹，启动时在这些地方找残留。
func Places() (places []string) {
	json.Unmarshal(load()["places"], &places)
	return places
}

// NotePlace 记下一个放过中间文件的文件夹。
func NotePlace(folder string) {
	if places := Places(); !slices.Contains(places, folder) {
		places = append([]string{folder}, places...)
		save("places", places[:min(50, len(places))])
	}
}
