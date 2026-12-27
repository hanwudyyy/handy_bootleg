package project

import (
	"context"
	"fmt"
	"math"
	"path/filepath"
	"strconv"
	"strings"
	"sync"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
)

// 文件的位置是怎么来的，除此之外是“高 20/20”这样的对齐结果。
const (
	Stamped = "时间戳"  // 按录音机写入的时间定位
	Named   = "按文件名" // 没有任何依据，按文件名顺序首尾相接
	Alone   = "单独"   // 只有这一个录音，就是时间线本身
	Manual  = "手动"   // 重新对齐时保留位置
)

// Clip 是工程里的一个文件。
type Clip struct {
	File       string
	Placed     bool    // 有没有位置
	Position   float64 // 视频：第一帧画面的时间线位置；录音：文件开头的位置
	Drift      float64
	Match      string
	Inverted   bool // 声音极性与相机相反；混音和用原声补空时会统一
	MixedPhase bool // 与相机只有部分频段反相，混音会变薄
	Auto       bool // 属于第几路视频、第几个机位由程序判断，用户改过后为 false

	Media       *media.Media
	First, Last float64 // 画面的起止（文件内时间）；录音为 0
	keyframes   *keyframes
}

type moment struct {
	time   float64
	joined bool
}

// keyframes 记住查过的关键帧，界面反复用到。
type keyframes struct {
	mu    sync.Mutex
	known map[moment][2]float64
}

// open 探测文件；之后的计算都不用再读它。
func (c *Clip) open(ctx context.Context) (err error) {
	c.keyframes = &keyframes{known: map[moment][2]float64{}}
	if c.Media, err = media.Probe(ctx, c.File); err == nil && c.Media.Video() != nil {
		c.First, c.Last, err = c.Media.VideoSpan(ctx)
	}
	return err
}

// Name 是文件名。
func (c *Clip) Name() string { return filepath.Base(c.File) }

// IsVideo 表示有没有画面。
func (c *Clip) IsVideo() bool { return c.Media.Video() != nil }

// HasSound 表示有没有声音。
func (c *Clip) HasSound() bool { return len(c.Media.Audio()) > 0 }

// Sound 是第一条音轨。
func (c *Clip) Sound() *media.Stream { return c.Media.Audio()[0] }

// End 是画面结束的时间线位置。
func (c *Clip) End() float64 { return c.ToTimeline(c.Last) }

// Zero 是文件开头的时间线位置。
func (c *Clip) Zero() float64 { return c.Position - c.First }

func (c *Clip) ToFile(time float64) float64     { return (time - c.Zero()) * (1 - c.Drift) }
func (c *Clip) ToTimeline(time float64) float64 { return c.Zero() + time/(1-c.Drift) }

// Matching 是显示出来的 Match；工程文件里总是存中文。
func (c *Clip) Matching() string {
	word, rest, _ := strings.Cut(c.Match, " ")
	return strings.TrimSpace(lang.T(word) + " " + rest)
}

// Place 手动指定位置。
func (c *Clip) Place(seconds float64) { c.Position, c.Placed, c.Match = seconds, true, Manual }

// aroundKeyframes 是时间线上 time 前后最近的关键帧，见 media.KeyframesAround；没有则为 NaN。
func (c *Clip) aroundKeyframes(ctx context.Context, time float64, joined bool) (before, after float64, err error) {
	key := moment{number.Round(c.ToFile(time), 4), joined}
	c.keyframes.mu.Lock()
	defer c.keyframes.mu.Unlock()
	found, ok := c.keyframes.known[key]
	if !ok {
		if before, after, err = c.Media.KeyframesAround(ctx, key.time, joined); err != nil {
			return 0, 0, err
		}
		found = [2]float64{before, after}
		c.keyframes.known[key] = found
	}
	return c.ToTimeline(found[0]), c.ToTimeline(found[1]), nil
}

// Look 是画面规格。不同就必须重新编码才能接在一起。
type Look struct {
	Codec         string
	Width, Height int
	Rotation      int
	PixelFormat   string
	PixelAspect   string
}

func (c *Clip) Look() Look {
	s := c.Media.Video()
	aspect := s.SampleAspectRatio
	if aspect == "" || aspect == "0:1" || aspect == "N/A" {
		aspect = "1:1"
	}
	return Look{s.CodecName, s.Width, s.Height, s.Rotation(), s.PixelFormat, aspect}
}

// size 是观看时的尺寸。
func (l Look) size() string {
	if l.Rotation == 90 || l.Rotation == 270 {
		return fmt.Sprintf("%dx%d", l.Height, l.Width)
	}
	return fmt.Sprintf("%dx%d", l.Width, l.Height)
}

// format 比 Look 多出的项不同时，重新封装就能接上，不用重新编码。
type format struct {
	Look
	timeBase, parameters string
}

func (c *Clip) format() format {
	s := c.Media.Video()
	f := format{c.Look(), s.TimeBase, ""}
	if s.CodecName == "hevc" { // H.264 拼接时会自动带上各自的解码参数，H.265 不会
		f.parameters = s.ExtradataHash
	}
	return f
}

// ParseTime 接受 秒、MM:SS、HH:MM:SS，均可带小数。
func ParseTime(text string) (float64, error) {
	parts := strings.Split(text, ":")
	seconds := 0.0
	for _, part := range parts {
		p, err := strconv.ParseFloat(strings.TrimSpace(part), 64)
		if err != nil || len(parts) > 3 || math.IsInf(p, 0) || math.IsNaN(p) || p < 0 {
			return 0, media.Errorf("无效时间 '%s'，格式如 90、01:30 或 00:01:30.5", text)
		}
		seconds = seconds*60 + p
	}
	return seconds, nil
}
