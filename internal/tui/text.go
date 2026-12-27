package tui

import (
	"fmt"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"

	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

var codecs = map[string]string{"h264": "H.264", "hevc": "H.265", "prores": "ProRes", "mjpeg": "MJPEG", "av1": "AV1", "vp9": "VP9",
	"aac": "AAC", "mp3": "MP3", "flac": "FLAC", "alac": "ALAC", "ac3": "AC-3", "eac3": "E-AC-3", "opus": "Opus"}

func codecName(codec string) string {
	if name := codecs[codec]; name != "" {
		return name
	}
	return codec
}

var digits = regexp.MustCompile(` ?(\d)`)

// title 是音轨的名字，如“机位 1”。
func title(track string) string {
	if track == project.Mix {
		return lang.T("混音")
	}
	return digits.ReplaceAllString(lang.T(project.TrackNames[track]), " $1")
}

// brief 是简短的时刻：0:12.340、42:10、1:24:45。
func brief(seconds float64, decimals int) string {
	sign := ""
	if number.Round(seconds, decimals) < 0 {
		sign = "-"
	}
	seconds = number.Round(math.Abs(seconds), decimals)
	hours, minutes, rest := int(seconds/3600), int(seconds/60)%60, math.Mod(seconds, 60)
	width := 2
	if decimals > 0 {
		width = decimals + 3
	}
	if hours > 0 {
		return fmt.Sprintf("%s%d:%02d:%0*.*f", sign, hours, minutes, width, decimals, rest)
	}
	return fmt.Sprintf("%s%d:%0*.*f", sign, minutes, width, decimals, rest)
}

func readNumber(text, unit string) (float64, error) {
	value, err := strconv.ParseFloat(strings.TrimSpace(text), 64)
	if err != nil || math.IsInf(value, 0) || math.IsNaN(value) {
		return 0, media.Errorf("无效数值 '%s'，单位为 %s", text, unit)
	}
	return value, nil
}

func decibels(value float64) string {
	if math.Abs(value) < 0.05 {
		return "0.0 dB"
	}
	return fmt.Sprintf("%+.1f dB", value)
}

func fullScale(value float64) string {
	if math.Abs(value) < 0.05 {
		return "0.0 dBFS"
	}
	return project.Signed(value) + " dBFS"
}

func kilohertz(rate int) string { return number.Short(float64(rate)/1000) + " kHz" }

func three(x float64) string { return strconv.FormatFloat(x, 'g', 3, 64) }

// short 把主文件夹写成 ~。
func short(path string) string {
	if home, err := os.UserHomeDir(); err == nil {
		if rest, ok := strings.CutPrefix(filepath.FromSlash(path), home+string(filepath.Separator)); ok {
			return "~" + string(filepath.Separator) + rest
		}
	}
	return path
}

func expand(path string) string {
	if home, err := os.UserHomeDir(); err == nil && (path == "~" || strings.HasPrefix(filepath.ToSlash(path), "~/")) {
		return home + path[1:]
	}
	return path
}

func stem(path string) string {
	return strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
}

// videoFormat 是编码、尺寸、帧率、码率。
func videoFormat(c *project.Clip) []string {
	s := c.Media.Video()
	width, height := s.Width, s.Height
	if r := s.Rotation(); r == 90 || r == 270 {
		width, height = height, width
	}
	rate, scan := s.FrameRate(), "p"
	if s.FieldOrder != "" && s.FieldOrder != "progressive" && s.FieldOrder != "unknown" {
		rate, scan = rate*2, "i"
	}
	bits, _ := render.VideoBitrate(c)
	return []string{codecName(s.CodecName), fmt.Sprintf("%d×%d", width, height), number.Short(number.Round(rate, 2)) + scan, three(bits/1e6) + " Mbps"}
}

func videoDepth(format string) string {
	if format == "p210le" || format == "p010le" {
		return "10-bit " + pick(format == "p210le", "4:2:2", "4:2:0")
	}
	if m := pixels.FindStringSubmatch(format); m != nil {
		return fmt.Sprintf("%s-bit %s:%s:%s", or(m[4], "8"), m[1], m[2], m[3])
	}
	return format
}

// soundFormat 是编码、位深、采样率。
func soundFormat(s *media.Stream) []string {
	depth := "24-bit"
	switch {
	case strings.HasPrefix(s.SampleFormat, "flt"):
		depth = "32-bit float"
	case strings.HasPrefix(s.SampleFormat, "dbl"):
		depth = "64-bit float"
	case strings.HasPrefix(s.SampleFormat, "s16"):
		depth = "16-bit"
	case s.BitsPerRawSample != "" && s.BitsPerRawSample != "0":
		depth = s.BitsPerRawSample + "-bit"
	}
	rate := kilohertz(s.Rate())
	switch {
	case strings.HasPrefix(s.CodecName, "pcm_"):
		return []string{depth, rate}
	case s.CodecName == "flac" || s.CodecName == "alac":
		return []string{codecName(s.CodecName), depth, rate}
	}
	return []string{codecName(s.CodecName), rate}
}

var (
	pixels = regexp.MustCompile(`^yuva?j?(\d)(\d)(\d)p(\d*)`)
	size   = regexp.MustCompile(`^(\d+)x(\d+)$`)
)

// readable 把“160x120 hevc yuv420p10le”一类的规格换成常用写法。
func readable(text string) string {
	words := strings.Fields(text)
	for i, w := range words {
		if m := pixels.FindStringSubmatch(w); m != nil {
			if m[4] == "" {
				m[4] = "8"
			}
			words[i] = fmt.Sprintf("%s:%s:%s %s-bit", m[1], m[2], m[3], m[4])
		} else {
			words[i] = size.ReplaceAllString(codecName(w), "$1×$2")
		}
	}
	return strings.Join(words, " ")
}

// fit 截断或用空格补到正好 width 格。
func fit(text string, width int) string {
	text = ansi.Truncate(text, max(0, width), "…")
	return text + strings.Repeat(" ", max(0, width-ansi.StringWidth(text)))
}

// tail 太长时只留结尾。
func tail(text string, width int) string {
	if over := ansi.StringWidth(text) - width; over > 0 {
		return ansi.TruncateLeft(text, over+1, "…")
	}
	return text
}

// parsePaths 解析拖入或粘贴的路径（终端会给空格加反斜杠或引号）；不全是现存文件则返回空。
func parsePaths(text string) []string {
	text = strings.TrimSpace(text)
	for _, names := range [][]string{{text}, splitShell(text)} {
		var paths []string
		for _, name := range names {
			info, err := os.Stat(expand(name))
			if err != nil || !info.Mode().IsRegular() {
				paths = nil
				break
			}
			paths = append(paths, expand(name))
		}
		if len(paths) > 0 {
			return paths
		}
	}
	return nil
}

// splitShell 按终端的写法拆开几个词；引号没有配对时返回空。
func splitShell(text string) []string { return splitPaths(text, filepath.Separator == '\\') }

func splitPaths(text string, windows bool) (words []string) {
	var word strings.Builder
	quote, inside, escaped := rune(0), false, false
	for _, r := range text {
		switch {
		case escaped:
			if quote == '"' && r != '"' && r != '\\' {
				word.WriteRune('\\')
			}
			word.WriteRune(r)
			escaped = false
		case !windows && r == '\\' && quote != '\'':
			escaped, inside = true, true
		case quote != 0:
			if r == quote {
				quote = 0
			} else {
				word.WriteRune(r)
			}
		case !windows && r == '\'' || r == '"':
			quote, inside = r, true
		case strings.ContainsRune(" \t\r\n", r):
			if inside {
				words = append(words, word.String())
				word.Reset()
			}
			inside = false
		default:
			word.WriteRune(r)
			inside = true
		}
	}
	if quote != 0 || escaped {
		return nil
	}
	if inside {
		words = append(words, word.String())
	}
	return words
}
