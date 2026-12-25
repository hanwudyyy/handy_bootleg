// Package settings 是用户设置，存在 ~/.config/handy-bootleg/settings.json。
package settings

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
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

func remembered() (paths []string) {
	json.Unmarshal(load()["recent"], &paths)
	return paths
}

// Recent 是最近打开过、现在还在的工程，新的在前。
func Recent() []string {
	return slices.DeleteFunc(remembered(), func(path string) bool {
		info, err := os.Stat(path)
		return err != nil || info.IsDir()
	})
}

// Remember 记下最近打开过的工程，新的在前。
func Remember(path string) {
	if full, err := filepath.Abs(path); err == nil {
		path = full
	}
	if real, err := filepath.EvalSymlinks(path); err == nil {
		path = real
	}
	known := append([]string{path}, slices.DeleteFunc(remembered(), func(p string) bool { return p == path })...)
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

// Folder 是新工程的文件夹；nil 表示还没选过，空文字表示放在素材旁边。
func Folder() (folder *string) {
	json.Unmarshal(load()["folder"], &folder)
	return folder
}

// SetFolder 记下新工程的文件夹；nil 为重新选。
func SetFolder(folder *string) { save("folder", folder) }

// Suggested 是建议的文件夹：素材在外接盘上就用同一块盘，不占主硬盘。footage 可以为空。
func Suggested(footage string) string {
	if parts := strings.Split(footage, "/"); len(parts) > 3 && parts[1] == "Volumes" {
		if disk := filepath.Join("/Volumes", parts[2]); syscall.Access(disk, 2) == nil {
			return filepath.Join(disk, "bootleg")
		}
	}
	return "~/Movies/bootleg"
}

// Appearance 是 auto（跟随系统）、dark 或 light。
func Appearance() string {
	var name string
	json.Unmarshal(load()["appearance"], &name)
	if name == "dark" || name == "light" {
		return name
	}
	return "auto"
}

func SetAppearance(name string) { save("appearance", name) }

// Language 是 auto（跟随系统）、zh 或 en。
func Language() string {
	var name string
	json.Unmarshal(load()["language"], &name)
	if name == "zh" || name == "en" {
		return name
	}
	return "auto"
}

func SetLanguage(name string) { save("language", name) }
