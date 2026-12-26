package media

import (
	"bufio"
	"bytes"
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/number"
)

// 每种输出容器能装、且常见播放器能读的编码；nil 表示不限制。
var videoCodecs = map[string][]string{
	".mkv": nil,
	".mp4": {"h264", "hevc", "av1", "vp9", "mpeg4"},
	".mov": {"h264", "hevc", "mpeg4", "prores", "dnxhd", "mjpeg"},
}

var audioCodecs = map[string][]string{
	".mkv": nil,
	".mp4": {"aac", "alac", "mp3", "ac3", "eac3", "flac", "opus", "pcm_s16le", "pcm_s16be", "pcm_s24le", "pcm_s24be"},
	".mov": {"aac", "alac", "mp3", "ac3", "eac3", "pcm_s32le", "pcm_f32le", "pcm_s16le", "pcm_s16be", "pcm_s24le", "pcm_s24be"},
}

// Ext 是小写的扩展名，带点。
func Ext(path string) string { return strings.ToLower(filepath.Ext(path)) }

// IsVideoContainer 表示能不能以这个扩展名导出视频。
func IsVideoContainer(ext string) bool { _, ok := videoCodecs[ext]; return ok }

// HoldsVideo 表示这种容器能不能装这种视频编码。
func HoldsVideo(ext, codec string) bool {
	allowed, ok := videoCodecs[ext]
	return ok && (allowed == nil || slices.Contains(allowed, codec))
}

// HoldsAudio 表示这种容器能不能装这种声音编码。
func HoldsAudio(ext, codec string) bool {
	return audioCodecs[ext] == nil || slices.Contains(audioCodecs[ext], codec)
}

// CheckContainer 确认输出格式装得下这些编码。
func CheckContainer(output, video string, audio ...string) error {
	ext := Ext(output)
	if !IsVideoContainer(ext) {
		if ext == "" {
			ext = lang.T("无扩展名的文件")
		}
		return Errorf("不支持输出 %s，请使用 .mkv、.mp4 或 .mov", ext)
	}
	if !HoldsVideo(ext, video) {
		return Errorf("%s 不适合封装 %s 视频，请改用 .mkv 输出", ext, video)
	}
	for _, codec := range audio {
		if !HoldsAudio(ext, codec) {
			return Errorf("%s 不适合封装 %s 音轨，请改用 .mkv 输出", ext, codec)
		}
	}
	return nil
}

// CheckOutput 确认输出路径能写；sources 是素材，绝不能覆盖。
func CheckOutput(output string, sources []string, overwrite, dryRun bool) error {
	info, err := os.Stat(output)
	exists := err == nil
	for _, path := range sources {
		// macOS 默认不分大小写，只比路径会漏掉 a.mp4 和 A.mp4
		if other, err := os.Stat(path); err == nil && exists && os.SameFile(info, other) {
			return Errorf("输出文件不能与素材相同")
		}
	}
	if exists && !overwrite && !dryRun {
		return Errorf("输出文件已存在：%s（加 -y 覆盖）", output)
	}
	if folder, err := os.Stat(filepath.Dir(output)); err != nil || !folder.IsDir() {
		return Errorf("输出目录不存在：%s", filepath.Dir(output))
	}
	return nil
}

// Runner 执行一条写文件的 ffmpeg 命令；duration 是成品的秒数，step 是给人看的步骤名。
type Runner func(ctx context.Context, cmd []string, output string, duration float64, step string) error

// Execute 返回执行命令并上报进度（0～1，步骤名）的 Runner；失败或取消时删除不完整的输出。
func Execute(progress func(fraction float64, step string)) Runner {
	return func(ctx context.Context, args []string, output string, duration float64, step string) error {
		progress(0, step)
		cmd := exec.CommandContext(ctx, args[0], append([]string{"-nostats", "-progress", "pipe:1"}, args[1:]...)...)
		var problem bytes.Buffer
		cmd.Stderr = &problem
		pipe, err := cmd.StdoutPipe()
		if err != nil {
			return err
		}
		if err = cmd.Start(); err == nil {
			for lines := bufio.NewScanner(pipe); lines.Scan(); {
				if value, ok := strings.CutPrefix(lines.Text(), "out_time_us="); ok && value != "N/A" {
					progress(min(1, max(0, parse(value)/1e6/duration)), step)
				}
			}
			err = cmd.Wait()
		}
		if err := explain(ctx, err, lang.T("ffmpeg 执行失败"), problem.String()); err != nil {
			os.Remove(output)
			return err
		}
		progress(1, step)
		return nil
	}
}

// AudioFilter 变速，再补静音或裁尾到 duration 秒。
func AudioFilter(rate int, duration, speed float64) string {
	var steps []string
	if speed != 1 {
		// asetrate 只接受整数，用两个整数之比逼近；误差不超过百万分之 0.5，两小时累计不到 4 毫秒
		a, b := number.Ratio(speed, 1_000_000)
		steps = append(steps, "aformat=sample_fmts=dblp", fmt.Sprintf("asetrate=%d", a), fmt.Sprintf("aresample=%d", b), "asetrate="+strconv.Itoa(rate))
	}
	steps = append(steps, "apad", "atrim=end_sample="+strconv.Itoa(number.Int(duration*float64(rate))))
	return strings.Join(steps, ",")
}
