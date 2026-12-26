package cli

import (
	"fmt"
	"slices"
	"strconv"
	"strings"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

// sound 是 preview 和 export 共有的参数。
type sound struct {
	path              string
	audio, fill, size *string
	mix               []project.Gain
}

func (s *sound) add(c *command) {
	c.place("PROJECT", "工程文件", one(&s.path, text))
	c.option("--audio", "TRACK", "输出哪条声音", given(&s.audio, text)).only(append(slices.Clone(project.AllTracks), project.Mix)...)
	c.option("--mix", "TRACK=DB", "混音，并指定比例，如 mic1=0 mic2=-3", s.readMix).several()
	c.option("--fill", "HOW", "录音中断处用视频原声补上，还是静音", given(&s.fill, text)).only("original", "silence")
	c.option("--size", "SIZE", "成片尺寸：视频规格不同时从素材里选一种，如 1920x1080；没有视频时可选 "+
		"1920x1080、3840x2160 或 photo（照片原尺寸）；auto 为默认", given(&s.size, text))
}

func (s *sound) readMix(values []string) error {
	s.mix = nil
	for _, v := range values {
		track, gain, _ := strings.Cut(v, "=")
		if !slices.Contains(project.AllTracks, track) {
			return fmt.Errorf(lang.T("未知音轨 %s"), track)
		}
		db := 0.0
		if gain != "" {
			var err error
			if db, err = decimal(gain); err != nil {
				return fmt.Errorf(lang.T("无效增益 %s，格式如 mic2=-3"), v)
			}
		}
		if i := slices.IndexFunc(s.mix, func(g project.Gain) bool { return g.Track == track }); i >= 0 {
			s.mix[i].DB = db
		} else {
			s.mix = append(s.mix, project.Gain{Track: track, DB: db})
		}
	}
	return nil
}

// options 是保存的设置加上命令行里写了的参数。只改内存里的 p，不写进工程文件。
func (s *sound) options(p *project.Project) (render.Options, error) {
	audio := s.audio
	if s.mix != nil {
		p.Export.Mix = s.mix
		if audio == nil {
			audio = new(project.Mix)
		}
	}
	p.Export.Audio = or(audio, p.Export.Audio)
	if size := or(s.size, "auto"); size != "auto" && !slices.Contains(p.Sizes(), size) {
		return render.Options{}, media.Errorf("没有这种尺寸：%s（可选 auto、%s）", size, strings.Join(p.Sizes(), lang.T("、")))
	}
	p.Size = or(s.size, p.Size)
	o, err := render.OptionsOf(p)
	if err != nil {
		return o, err
	}
	o.Audio = or(audio, o.Audio)
	if s.mix != nil {
		o.Mix = s.mix
	}
	if s.fill != nil {
		o.Fill = *s.fill == "original"
	}
	return o, nil
}

// encoding 是 sync 和 export 共有的重编码参数。
type encoding struct {
	video                           *string
	rate                            *bitrate
	height                          *int
	speed, videoDepth, fps, encoder *string
	sound                           *string
	kbps, depth, hertz              *int
}

// bitrate 是 high、mid、low，或直接给出的 Mbps 数。
type bitrate struct {
	name string
	mbps float64
}

func readBitrate(value string) (bitrate, error) {
	if slices.Contains([]string{"high", "mid", "low"}, value) {
		return bitrate{name: value}, nil
	}
	mbps, err := strconv.ParseFloat(value, 64)
	if err != nil {
		return bitrate{}, fmt.Errorf(lang.T("无效码率 %s，请用 high、mid、low 或 Mbps 数"), value)
	}
	return bitrate{mbps: mbps}, nil
}

func (e *encoding) add(c *command) {
	c.group = "视频重编码"
	c.option("--video-codec", "CODEC", "copy 为原样复制", given(&e.video, text)).only("h265", "h264", "copy")
	c.option("--video-bitrate", "RATE", "high、mid（默认）、low，按画面大小换算；或 Mbps 数，如 12", given(&e.rate, readBitrate))
	c.option("--video-height", "N", "缩小到 4K、1080p 或 720p", given(&e.height, integer)).only(numbers(compress.Heights)...)
	c.option("--video-depth", "DEPTH", "位深和色度采样，默认尽量与源相同", given(&e.videoDepth, text)).only(compress.VideoDepths...)
	c.option("--video-fps", "FPS", "原帧率，或在原片至少 47 fps 时减半", given(&e.fps, text)).only("source", "half")
	c.option("--video-encoder", "ENCODER", "默认优先使用硬件编码", given(&e.encoder, text)).only("hardware", "software")
	c.option("--video-speed", "SPEED", "画面需要编码时：fast（默认）速度优先，standard 为编码器的标准设置", given(&e.speed, text)).only("fast", "standard")
	c.group = "音频重编码"
	c.option("--audio-codec", "CODEC", "lossless 按容器选择 FLAC 或 ALAC；source 与源同规格，不用工程里保存的设置", given(&e.sound, text)).only("pcm", "flac", "alac", "aac", "lossless", "source")
	c.option("--audio-bitrate", "KBPS", "AAC 的 kbps，默认 256", given(&e.kbps, integer)).only(numbers(compress.KBPS)...)
	c.option("--audio-depth", "BITS", "PCM、FLAC、ALAC 的位深；仅 PCM 支持 32 位浮点", given(&e.depth, integer)).only(numbers(compress.Depths)...)
	c.option("--audio-rate", "HZ", "采样率，只降不升", given(&e.hertz, integer)).only(numbers(compress.SampleRates)...)
}

// apply 把重编码的参数并进 p.Export；没给编码时从其他参数推断。
func (e *encoding) apply(p *project.Project) error {
	codec := or(e.sound, "")
	if e.kbps != nil && (e.depth != nil || codec != "" && codec != "aac") {
		return media.Errorf("--audio-bitrate 只用于 AAC")
	}
	if codec == "aac" && e.depth != nil {
		return media.Errorf("--audio-depth 只用于 PCM、FLAC、ALAC")
	}
	copied := or(e.video, "") == "copy"
	videoOptions := e.rate != nil || e.height != nil || e.videoDepth != nil || e.fps != nil || e.encoder != nil
	if copied && videoOptions {
		return media.Errorf("copy 不能与其他视频重编码参数一起使用")
	}
	if codec == "source" && (e.kbps != nil || e.depth != nil || e.hertz != nil) {
		return media.Errorf("source 不能与其他音频重编码参数一起使用")
	}
	saved := &p.Export
	if e.speed != nil {
		saved.Fast = *e.speed == "fast"
	}
	if copied {
		if !p.HasVideo() {
			return media.Errorf("图片画面只能使用 H.264")
		}
		saved.Video = nil
	} else if e.video != nil || videoOptions {
		v := or(saved.Video, compress.DefaultVideo())
		if saved.Video == nil && !p.HasVideo() {
			v.Codec = "h264"
		}
		v.Depth = or(e.videoDepth, v.Depth)
		if e.fps != nil {
			v.Half = *e.fps == "half"
		}
		if e.encoder != nil {
			v.Software = *e.encoder == "software"
		}
		v.Codec, v.Height = or(e.video, v.Codec), or(e.height, v.Height)
		if e.rate != nil {
			v.Rate, v.Mbps = e.rate.name, e.rate.mbps
		}
		saved.Video = &v
	}
	if codec == "source" {
		saved.Sound = nil
	} else if e.sound != nil || e.kbps != nil || e.depth != nil || e.hertz != nil {
		s := or(saved.Sound, compress.DefaultSound())
		if saved.Sound == nil {
			s.Codec = ""
			if p.SoundOnly() {
				s.Codec = "pcm"
			}
		}
		switch {
		case codec == "lossless":
			s.Codec = "flac"
			switch p.Extension() {
			case "mov", "mp4", "m4a":
				s.Codec = "alac"
			}
		case codec != "":
			s.Codec = codec
		case e.kbps != nil:
			s.Codec = "aac"
		case e.depth != nil && s.Codec != "alac" && s.Codec != "flac":
			s.Codec = "pcm"
		case s.Codec == "":
			return media.Errorf("--audio-rate 需要与 --audio-codec 一起使用")
		}
		if (s.Codec == "flac" || s.Codec == "alac") && s.Depth == 32 {
			s.Depth = 0
		}
		s.KBPS, s.Depth, s.Rate = or(e.kbps, s.KBPS), or(e.depth, s.Depth), or(e.hertz, s.Rate)
		saved.Sound = &s
	}
	return nil
}
