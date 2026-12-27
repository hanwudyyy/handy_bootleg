// Package compress 是重编码的设置：成片的画面和声音各自压到多小、用什么编码器。
package compress

import (
	"fmt"
	"math"
	"math/big"
	"regexp"
	"slices"
	"strconv"
	"strings"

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

// Video 是画面的设置。
type Video struct {
	Codec          string  // h265 或 h264
	Rate           string  // high、mid、low；用 Mbps 指定时为空
	Mbps           float64 // 直接指定的码率
	Depth          string  // VideoDepths 里的一项，空为最接近原片的规格
	Half, Software bool    // 帧率减半；用软件编码
	Height         int     // 短边的像素数，0 为原尺寸；比原片大时不放大
	pending        bool
}

// VideoDepths 是位深和色度采样，从高到低。
var VideoDepths = []string{"422-10", "420-10", "420-8"}
var Pixels = map[string][2]string{ // 硬件、软件
	"422-10": {"p210le", "yuv422p10le"}, "420-10": {"p010le", "yuv420p10le"}, "420-8": {"yuv420p", "yuv420p"},
}
var highDepth = regexp.MustCompile(`(10|12|14|16)(le|be)?$`)

// Soft 表示用软件编码：选了它，或没有硬件编码器。
func (v Video) Soft() bool { return v.family() == "" }

func (v Video) family() string {
	if v.Software {
		return ""
	}
	return v.Hardware()
}

// Depths 是可选的位深：不高于原片，编码器也支持。
func (v Video) Depths(s *media.Stream) []string {
	pix := s.PixelFormat
	if v.Codec == "h264" && !v.Soft() || !highDepth.MatchString(pix) {
		return VideoDepths[2:]
	}
	choices := VideoDepths
	if strings.HasPrefix(pix, "yuv420") || strings.HasPrefix(pix, "yuva420") || strings.HasPrefix(pix, "p0") {
		choices = VideoDepths[1:]
	}
	family := v.family()
	if family == "" || family == "videotoolbox" {
		return choices
	}
	return slices.DeleteFunc(slices.Clone(choices), func(d string) bool { return !Supports(family, v.Codec, d) })
}

// PickedDepth 是实际用的位深。
func (v Video) PickedDepth(s *media.Stream) string {
	choices := v.Depths(s)
	if slices.Contains(choices, v.Depth) {
		return v.Depth
	}
	return choices[0]
}

// DefaultVideo 是没有特意选过时的设置。
func DefaultVideo() Video { return Video{Codec: "h265", Rate: "mid"} }

func (v Video) Check() error {
	if v.Depth != "" && !slices.Contains(VideoDepths, v.Depth) || names[v.Codec] == "" || v.Height != 0 && !slices.Contains(Heights, v.Height) {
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
		FrameRateText: s.FrameRateText, ColorRange: s.ColorRange,
		ColorSpace: s.ColorSpace, ColorPrimaries: s.ColorPrimaries, ColorTransfer: s.ColorTransfer}
	if out.ColorRange == "" {
		out.ColorRange = "tv"
	}
	fps, _ := new(big.Rat).SetString(s.FrameRateText)
	if fps != nil && fps.Sign() > 0 {
		if v.Half && fps.Cmp(big.NewRat(47, 1)) >= 0 {
			fps.Quo(fps, big.NewRat(2, 1))
		}
		unit := fps.Num().Int64()
		out.FrameRateText = fmt.Sprintf("%d/%d", unit, fps.Denom())
		out.TimeBase = fmt.Sprintf("1/%d", unit*((9999+unit)/unit))
	}
	depth := v.PickedDepth(s)
	out.PixelFormat = Pixels[depth][0]
	if v.Soft() {
		out.PixelFormat = Pixels[depth][1]
	}
	if depth == "420-8" && (s.ColorTransfer == "arib-std-b67" || s.ColorTransfer == "smpte2084") {
		out.ColorSpace, out.ColorPrimaries, out.ColorTransfer = "bt709", "bt709", "bt709"
	}
	return &media.Media{Path: lang.T("成片.mp4"), Format: "mp4", Streams: []media.Stream{out}}
}

// Encoder 是编码成 s 规格的 ffmpeg 参数。fast 让硬件编码器以速度优先：4K 快三分之一，画质几乎不变。
func (v Video) Encoder(s *media.Stream, fast bool) []string {
	bits := number.Int(v.Bandwidth(s) * 1e6)
	rate := []string{"-b:v", strconv.Itoa(bits)}
	family := v.family()
	switch {
	case family != "" && family != "videotoolbox":
		return gpuArgs(family, v.Codec, v.PickedDepth(s), bits, fast)
	case family == "videotoolbox":
		profile := map[string]string{"422-10": "main42210", "420-10": "main10", "420-8": "main"}[v.PickedDepth(s)]
		if v.Codec == "h264" {
			profile = "high"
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
	Codec string // aac、pcm、flac 或 alac
	KBPS  int    // AAC 用
	Depth int    // 0 按原声和处理方式决定
	Rate  int    // 采样率，0 为原样；比录音高时不提高
}

// DefaultSound 是没有特意选过时的设置。
func DefaultSound() Sound { return Sound{Codec: "aac", KBPS: 256} }

func (s Sound) Check() error {
	if !slices.Contains([]string{"aac", "pcm", "flac", "alac"}, s.Codec) || !slices.Contains(KBPS, s.KBPS) || s.Depth != 0 && !slices.Contains(Depths, s.Depth) || s.Rate < 0 {
		return media.Errorf("音频重编码的设置无效")
	}
	if s.Depth == 32 && (s.Codec == "alac" || s.Codec == "flac") {
		return media.Errorf("%s 只支持 16-bit 或 24-bit", strings.ToUpper(s.Codec))
	}
	return nil
}

// SoundFor 根据工程设置、原声和容器确定这条音轨的编码参数。
func SoundFor(saved *Sound, source *media.Stream, ext string, touched bool) Sound {
	s := DefaultSound()
	name := source.CodecName
	if saved != nil {
		s = *saved
	} else {
		s.Codec = "pcm"
		if ext == ".flac" {
			s.Codec = "flac"
		} else if ext == ".m4a" {
			s.Codec = "aac"
		} else if !strings.HasPrefix(name, "pcm_") && media.IsVideoContainer(ext) {
			s.Codec = "alac"
		}
	}
	if s.Codec == "flac" || s.Codec == "alac" {
		switch ext {
		case ".mkv":
			s.Codec = "flac"
		case ".mov", ".mp4":
			s.Codec = "alac"
		}
	}
	s.Rate = s.SampleRate(source.Rate())
	if s.Depth == 0 {
		s.Depth = 24
		if strings.HasPrefix(name, "pcm_f") && s.Codec == "pcm" {
			s.Depth = 32
		} else if strings.HasPrefix(name, "pcm_s16") && !touched && s.Rate == source.Rate() {
			s.Depth = 16
		}
	}
	return s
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
	if s.Codec != "pcm" {
		return lang.F("%s %d bit，%s kHz", strings.ToUpper(s.Codec), s.Depth, rate)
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
	case s.Codec != "aac" && s.Depth == 24:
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
	if s.Codec == "flac" || s.Codec == "alac" {
		form := "s32"
		if s.Depth == 16 {
			form = "s16"
		}
		if s.Codec == "alac" {
			form += "p"
		}
		return []string{s.Codec, fmt.Sprintf("-sample_fmt:a:%d", n), form}
	}
	encoder := "aac"
	if has("aac_at") {
		encoder = "aac_at"
	}
	return []string{encoder, fmt.Sprintf("-b:a:%d", n), fmt.Sprintf("%dk", s.KBPS)}
}
