// Package footage 为测试生成一场小演出。
package footage

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"math"
	"math/rand/v2"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

const Rate = 48000

// Sound 是演出从 start 秒起的现场声；同一时刻的声音总是相同，不同时刻互不相似。
func Sound(start, seconds float64) []float64 {
	const lead = 20 // 演出开始前也有声音
	r := rand.New(rand.NewPCG(1, 2))
	low, out := 0.0, make([]float64, 0, int(seconds*Rate))
	for i := range int((lead + start + seconds) * Rate) {
		low = 0.8*low + 0.2*r.NormFloat64()
		if i >= int(math.Round((lead+start)*Rate)) {
			out = append(out, low*(0.6+0.4*math.Sin(float64(i)/Rate)))
		}
	}
	return out
}

// WAV 写一个 16 bit 双声道文件，args 是另外的 ffmpeg 输出参数。
func WAV(t *testing.T, path string, sound []float64, gain float64, args ...string) string {
	t.Helper()
	var raw bytes.Buffer
	for _, x := range sound {
		v := int16(max(-1, min(1, x*gain)) * 32767)
		binary.Write(&raw, binary.LittleEndian, [2]int16{v, v})
	}
	run(t, raw.Bytes(), append([]string{"-f", "s16le", "-ar", fmt.Sprint(Rate), "-ac", "2", "-i", "-", "-c:a", "pcm_s16le"},
		append(args, path)...)...)
	return path
}

// H264 和 H265 都有 B 帧，关键帧间隔 2 秒。
var (
	H264 = []string{"-c:v", "libx264", "-preset", "ultrafast", "-bf", "3", "-g", "50", "-sc_threshold", "0", "-pix_fmt", "yuv420p"}
	H265 = []string{"-c:v", "libx265", "-preset", "ultrafast", "-tag:v", "hvc1", "-pix_fmt", "yuv420p",
		"-x265-params", "log-level=none:open-gop=0:bframes=3:keyint=50:min-keyint=50:scenecut=0"}
)

// Video 拍下从 start 秒起的一段，每一帧画面都不同。
func Video(t *testing.T, path string, start, seconds float64, codec []string) string {
	t.Helper()
	sound := WAV(t, path+".wav", Sound(start, seconds), 0.7)
	defer os.Remove(sound)
	args := []string{"-f", "lavfi", "-i", fmt.Sprintf("testsrc=s=160x120:r=25:d=%g", seconds), "-i", sound, "-map", "0:v", "-map", "1:a"}
	run(t, nil, append(append(args, codec...), "-c:a", "aac", "-b:a", "128k", "-shortest", path)...)
	return path
}

// Show 是一场演出：A 0～20 秒，B 30～50 秒，另一台相机 P 12～56 秒，录音 mic 从 -8 秒到 60 秒。
func Show(t *testing.T, codec []string) (a, b, p, mic string) {
	t.Helper()
	d := t.TempDir()
	return Video(t, filepath.Join(d, "A.mp4"), 0, 20, codec), Video(t, filepath.Join(d, "B.mp4"), 30, 20, codec),
		Video(t, filepath.Join(d, "P.mp4"), 12, 44, codec), WAV(t, filepath.Join(d, "mic.wav"), Sound(-8, 68), 0.9)
}

func run(t *testing.T, input []byte, args ...string) {
	t.Helper()
	cmd := exec.Command("ffmpeg", append([]string{"-v", "error", "-y"}, args...)...)
	cmd.Stdin = bytes.NewReader(input)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("无法生成素材：%v\n%s", err, out)
	}
}
