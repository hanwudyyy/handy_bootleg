// Package compress 是重编码的设置：成片的画面和声音各自压到多小、用什么编码器。
package compress

import (
	"fmt"
	"math"
	"os/exec"
	"slices"
	"strconv"
	"strings"
	"sync"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
)

// rates 是各档在 1080p 50 帧用 H.265 时的 Mbps，其他画面按比例换算。
var rates = map[string]float64{"high": 16, "mid": 8, "low": 4}

var (
	Heights     = []int{2160, 1080, 720}
	KBPS        = []int{320, 256, 192, 128}
	Depths      = []int{16, 24, 32} // 32 是浮点，超过 0 dB 也能完整保留
	SampleRates = []int{96000, 48000, 44100}
)

var names = map[string]string{"h265": "hevc", "h264": "h264"}

// Speed 是 Apple M5 每秒大约能处理多少像素；只用来估计时间。
func Speed(fast bool) float64 {
	if fast {
		return 6.8e8
	}
	return 4.6e8
}

// Encoders 是这台电脑上的 ffmpeg 支持的编码器。
var Encoders = sync.OnceValue(func() []string {
	out, _ := exec.Command("ffmpeg", "-hide_banner", "-encoders").Output()
	return strings.Fields(string(out))
})

func has(encoder string) bool { return slices.Contains(Encoders(), encoder) }

// Hardware 表示能不能用苹果的硬件编码。
func Hardware() bool { return has("hevc_videotoolbox") }

// Video 是画面的设置。
type Video struct {
	Codec  string  // h265 或 h264
	Rate   string  // high、mid、low；用 Mbps 指定时为空
	Mbps   float64 // 直接指定的码率
	Height int     // 短边的像素数，0 为原尺寸；比原片大时不放大
}

// DefaultVideo 是没有特意选过时的设置。
func DefaultVideo() Video { return Video{Codec: "h265", Rate: "mid"} }

func (v Video) Check() error {
	if names[v.Codec] == "" || v.Height != 0 && !slices.Contains(Heights, v.Height) {
		return media.Errorf("视频重编码的设置无效")
	}
	if rates[v.Rate] == 0 && !(v.Rate == "" && v.Mbps >= 0.1 && v.Mbps <= 500) {
		return media.Errorf("视频码率应在 0.1 到 500 Mbps 之间")
	}
	return nil
}

// Bandwidth 是成片画面的 Mbps；s 是成片的画面规格。
func (v Video) Bandwidth(s *media.Stream) float64 {
	if v.Rate == "" {
		return v.Mbps
	}
	rate := rates[v.Rate] * float64(s.Width) * float64(s.Height) / (1920 * 1080) * math.Sqrt(s.FrameRate()/50)
	if v.Codec == "h264" {
		rate *= 1.5
	}
	if rate >= 10 {
		return math.RoundToEven(rate)
	}
	return max(0.1, number.Round(rate, 1))
}

// Media 是成片的画面规格：以原片为准，摆正方向，换成重编码后的编码和尺寸。
func (v Video) Media(source *media.Media) *media.Media {
	s := source.Video()
	width, height := float64(s.Width), float64(s.Height)
	if sar := media.Fraction(s.SampleAspectRatio, ":"); sar != 0 {
		width *= sar
	}
	if r := s.Rotation(); r == 90 || r == 270 {
		width, height = height, width
	}
	scale := 1.0
	if v.Height != 0 {
		scale = min(1, float64(v.Height)/min(width, height))
	}
	out := media.Stream{CodecType: "video", CodecName: names[v.Codec],
		Width: number.Int(width*scale/2) * 2, Height: number.Int(height*scale/2) * 2,
		FrameRateText: s.FrameRateText, PixelFormat: "yuv420p", ColorRange: s.ColorRange,
		ColorSpace: s.ColorSpace, ColorPrimaries: s.ColorPrimaries, ColorTransfer: s.ColorTransfer}
	if out.ColorRange == "" {
		out.ColorRange = "tv"
	}
	fps, _, _ := strings.Cut(s.FrameRateText, "/")
	unit, _ := strconv.Atoi(fps)
	out.TimeBase = fmt.Sprintf("1/%d", unit*int(math.Ceil(10000/float64(unit))))
	if v.Codec == "h265" && slices.ContainsFunc([]string{"10", "12", "16"}, func(x string) bool {
		return strings.Contains(s.PixelFormat, x)
	}) {
		out.PixelFormat = "yuv420p10le"
		if Hardware() {
			out.PixelFormat = "p010le"
		}
	}
	if v.Codec == "h264" && (s.ColorTransfer == "arib-std-b67" || s.ColorTransfer == "smpte2084") {
		// H.264 只用 8 bit，HDR 转成普通画面
		out.ColorSpace, out.ColorPrimaries, out.ColorTransfer = "bt709", "bt709", "bt709"
	}
	return &media.Media{Path: lang.T("成片.mp4"), Format: "mp4", Streams: []media.Stream{out}}
}

// Encoder 是编码成 s 规格的 ffmpeg 参数。fast 让硬件编码器以速度优先：4K 快三分之一，画质几乎不变。
func (v Video) Encoder(s *media.Stream, fast bool) []string {
	rate := []string{"-b:v", strconv.Itoa(number.Int(v.Bandwidth(s) * 1e6))}
	switch {
	case Hardware():
		profile := "main"
		if v.Codec == "h264" {
			profile = "high"
		} else if strings.Contains(s.PixelFormat, "10") {
			profile = "main10"
		}
		args := []string{names[v.Codec] + "_videotoolbox", "-allow_sw", "1", "-profile:v", profile, "-bf", "0"}
		if fast {
			args = append(args, "-prio_speed", "1")
		}
		return append(args, rate...)
	case v.Codec == "h264":
		return append([]string{"libx264", "-preset", "fast", "-bf", "0"}, rate...)
	}
	return slices.Concat([]string{"libx265", "-preset", "fast"}, rate,
		[]string{"-x265-params", "bframes=0:open-gop=0:log-level=none"})
}

// Sound 是声音的设置。
type Sound struct {
	Codec string // aac 或 pcm
	KBPS  int    // AAC 用
	Depth int    // PCM 用
	Rate  int    // 采样率，0 为原样；比录音高时不提高
}

// DefaultSound 是没有特意选过时的设置。
func DefaultSound() Sound { return Sound{Codec: "aac", KBPS: 256, Depth: 24} }

func (s Sound) Check() error {
	if s.Codec != "aac" && s.Codec != "pcm" || !slices.Contains(KBPS, s.KBPS) || !slices.Contains(Depths, s.Depth) ||
		s.Rate != 0 && !slices.Contains(SampleRates, s.Rate) {
		return media.Errorf("音频重编码的设置无效")
	}
	return nil
}

// SampleRate 是成片的采样率；source 是录音的。
func (s Sound) SampleRate(source int) int {
	rate := source
	if s.Rate != 0 {
		rate = min(s.Rate, source)
	}
	if s.Codec == "aac" {
		return min(rate, 48000) // 更高采样率的 AAC 很多播放器不认
	}
	return rate
}

// Bits 是每秒的 bit 数（双声道）。
func (s Sound) Bits(source int) int {
	if s.Codec == "aac" {
		return s.KBPS * 1000
	}
	return s.SampleRate(source) * 2 * s.Depth
}

func (s Sound) Describe(source int) string {
	rate := number.Short(float64(s.SampleRate(source)) / 1000)
	if s.Codec == "aac" {
		return lang.F("AAC %d kbps，%s kHz", s.KBPS, rate)
	}
	float := ""
	if s.Float() {
		float = " float"
	}
	return lang.F("PCM %d bit%s，%s kHz，%s kbps", s.Depth, float, rate, number.Short(float64(s.Bits(source))/1000))
}

// Float 表示保存成浮点，超过 0 dB 的部分也能保留。
func (s Sound) Float() bool { return s.Codec == "pcm" && s.Depth == 32 }

// Filter 是转换采样率和位深的滤镜。
func (s Sound) Filter(source int) string {
	form := "s16:dither_method=triangular" // 降到 16 bit 时加抖动，轻的地方才不会有颗粒声
	switch {
	case s.Codec == "pcm" && s.Depth == 24:
		form = "s32"
	case s.Float():
		form = "flt"
	case s.Codec == "aac" && !has("aac_at"):
		form = "fltp"
	}
	return fmt.Sprintf("aresample=%d:osf=%s", s.SampleRate(source), form)
}

// Encoder 是编码第 n 条音轨的 ffmpeg 参数。
func (s Sound) Encoder(n int) []string {
	if s.Float() {
		return []string{"pcm_f32le"}
	}
	if s.Codec == "pcm" {
		return []string{fmt.Sprintf("pcm_s%dle", s.Depth)}
	}
	encoder := "aac"
	if has("aac_at") {
		encoder = "aac_at"
	}
	return []string{encoder, fmt.Sprintf("-b:a:%d", n), fmt.Sprintf("%dk", s.KBPS)}
}
