package media

import (
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

func TestMissingMPV(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("PATH", dir)
	for _, name := range []string{"ffmpeg", "ffprobe"} {
		if runtime.GOOS == "windows" {
			name += ".exe"
		}
		if err := os.WriteFile(filepath.Join(dir, name), nil, 0755); err != nil {
			t.Fatal(err)
		}
	}
	want := "找不到 mpv，请先安装（macOS：brew install ffmpeg mpv）"
	if runtime.GOOS == "windows" {
		want = "找不到 mpv，请先安装并加入 PATH（Windows：winget install Gyan.FFmpeg shinchiro.mpv）"
	}
	if err := CheckTools(); err == nil || err.Error() != want {
		t.Error(err)
	}
}
