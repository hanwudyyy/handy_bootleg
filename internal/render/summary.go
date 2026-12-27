package render

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
)

// Row 是摘要里的一行。
type Row struct{ Name, Text string }

// Summary 是导出前的摘要。需要先测量过电平。
func Summary(ctx context.Context, p *project.Project, output string, o Options) ([]Row, error) {
	if err := p.Check(); err != nil {
		return nil, err
	}
	if o.copyAll(p, output) {
		if o.Start >= min(o.End, p.End()) {
			return nil, outOfRange(p)
		}
		return []Row{{lang.T("总长"), Clock(min(o.End, p.End()) - o.Start)}, {lang.T("处理"), lang.T("只裁剪，画面和声音都原样复制")}}, nil
	}
	mix, err := o.mix(p)
	if err != nil {
		return nil, err
	}
	start, stop := o.Start, min(o.End, p.End())
	if start >= stop {
		return nil, outOfRange(p)
	}
	size, err := Sizes(ctx, p, output, o)
	if err != nil {
		return nil, err
	}
	video, sound, err := o.compression(p, output)
	if err != nil {
		return nil, err
	}
	rows := []Row{{lang.T("总长"), Clock(stop - start)}}
	picture, err := pictureRows(ctx, p, output, o, video, stop)
	if err != nil {
		return nil, err
	}
	rows = append(rows, picture...)

	var peaks, names []string
	if len(p.Tracks()) == 0 {
		return append(rows, Row{lang.T("大小"), lang.T("约 ") + ShowSize(size.Film)}), nil
	}
	encoding := ""
	for n, track := range append([]string{o.Audio}, o.Attach...) {
		copied := Copied(p, track, output, sound, n > 0) != nil
		chosen := SoundFor(p, track, output, sound, mix, o.Fill)
		label, peak := title(track), 0.0
		if track == project.Mix {
			if peak, err = MixPeak(ctx, p, mix); peak > 0 {
				peak = min(peak, project.TargetPeak)
			}
		} else {
			peak, err = p.PeakAfter(ctx, track)
		}
		if err != nil {
			return nil, err
		}
		if n == 0 && !copied {
			encoding = chosen.Describe(chosen.Rate)
		}
		note := ""
		switch {
		case peak <= 0.05 || copied:
		case chosen.Float():
			note = lang.T("（超过 0 dB，float 会保留）")
		default:
			note = lang.T("（会削顶）")
		}
		peaks = append(peaks, label+" "+project.Signed(peak)+" dB"+note)
		if n == 0 && len(o.Attach) > 0 {
			label += lang.T("（主）")
		} else if copied {
			label += lang.T("（原样复制）")
		}
		names = append(names, label)
	}
	rows = append(rows, Row{lang.T("音轨"), strings.Join(names, lang.T("、"))})
	if encoding != "" {
		rows = append(rows, Row{lang.T("编码"), encoding})
	}
	rows = append(rows, Row{lang.T("峰值"), strings.Join(peaks, lang.T("，"))}, Row{lang.T("无录音"), silence(p, o, mix, stop)})

	text := lang.T("约 ") + ShowSize(size.Film)
	if video != nil {
		text += lang.T("（不重编码约 ") + ShowSize(size.Lossless)
		if size.Film >= size.Lossless {
			text += lang.T("，不会变小")
		}
		text += lang.T("）")
	}
	if size.Temporary > 0 {
		text += lang.T("，中间文件约 ") + ShowSize(size.Temporary)
	}
	if free, ok := FreeSpace(output); ok {
		text += lang.T("，磁盘剩余 ") + ShowSize(free)
		if free < size.Film+size.Temporary {
			text += lang.T("（空间不够）")
		}
	}
	return append(rows, Row{lang.T("大小"), text}), nil
}

func pictureRows(ctx context.Context, p *project.Project, output string, o Options,
	video *compress.Video, stop float64) ([]Row, error) {
	if isSoundOnly(output) {
		text := lang.T("只要声音，") + media.Ext(output)[1:]
		return []Row{{lang.T("输出"), text}}, nil
	}
	source, err := Source(ctx, p)
	if err != nil {
		return nil, err
	}
	if video != nil {
		source = video.Media(source)
	}
	s := source.Video()
	shape := fmt.Sprintf("%s %dx%d", s.CodecName, s.Width, s.Height)
	visuals, err := p.Visuals(ctx)
	if err != nil {
		return nil, err
	}
	gaps, missing, black := 0, 0.0, false
	images := map[string]bool{}
	for _, v := range visuals {
		if v.Start < stop && v.End > o.Start {
			gaps++
			missing += min(v.End, stop) - max(v.Start, o.Start)
			if v.Picture == "" {
				black = true
			} else {
				images[v.Picture] = true
			}
		}
	}
	if !p.HasVideo() {
		var parts []string
		if len(images) > 0 {
			parts = append(parts, lang.F("%d 张图片", len(images)))
		}
		if black {
			parts = append(parts, lang.T("黑场"))
		}
		return []Row{{lang.T("画面"), strings.Join(parts, lang.T("、")) + lang.T("，") + shape}}, nil
	}

	scenes, err := p.Scenes(ctx)
	if err != nil {
		return nil, err
	}
	odd := p.Converted()
	count, converted, turned := 0, 0, 0.0
	var lanes [project.Lanes + 1]float64
	for _, scene := range scenes {
		if used := min(stop, scene.End) - max(o.Start, scene.Start); used > 0 {
			count++
			lanes[scene.Video] += used
			if slices.Contains(odd, scene.Clip) {
				converted++
				turned += used
			}
		}
	}
	how := lang.T("不重编码")
	if video != nil {
		how = lang.F("约 %s Mbps，全部重新编码", number.Short(video.Bandwidth(s)))
	} else if converted > 0 {
		how = lang.F("%d 段规格不同需转换（%s），其余不重编码", converted, Clock(turned))
	}
	rows := []Row{{lang.T("画面"), lang.F("%d 段，%s，%s", count, shape, how)}}
	if video != nil && video.Hardware() == "videotoolbox" {
		seconds, err := EncodeTime(ctx, p, o.Start, stop, video, o.Fast)
		if err != nil {
			return nil, err
		}
		rows = append(rows, Row{lang.T("用时"), lang.F("大约 %s，视电脑而定", Clock(seconds))})
	}
	if len(p.Lanes()) > 1 {
		var parts []string
		for n, used := range lanes {
			if used > 0 {
				parts = append(parts, lang.F("视频%d %s", n, Clock(used)))
			}
		}
		rows = append(rows, Row{lang.T("来源"), strings.Join(parts, lang.T("，"))})
	}
	if gaps == 0 {
		return append(rows, Row{lang.T("空档"), lang.T("无")}), nil
	}
	var kinds []string
	switch {
	case fillEncoders[s.CodecName] == nil:
		kinds = []string{lang.T("停在上一帧")}
	default:
		if len(images) > 0 {
			kinds = append(kinds, lang.T("图片"))
		}
		if black {
			kinds = append(kinds, lang.T("黑场"))
		}
	}
	return append(rows, Row{lang.T("空档"), lang.F("%d 个，共 %s，%s", gaps, Clock(missing), strings.Join(kinds, lang.T("、")))}), nil
}

// silence 说明主音轨有多久没有录音。
func silence(p *project.Project, o Options, mix []project.Gain, stop float64) string {
	tracks := []string{o.Audio}
	if o.Audio == project.Mix {
		tracks = nil
		for _, m := range mix {
			tracks = append(tracks, m.Track)
		}
	}
	var parts []string
	for _, t := range tracks {
		missing := 0.0
		for _, x := range pieces(p, t, o.Start, stop, nil) {
			if x.clips == nil {
				missing += x.end - x.start
			}
		}
		if missing >= 0.5 {
			parts = append(parts, title(t)+" "+Clock(missing))
		}
	}
	switch {
	case len(parts) == 0:
		return lang.T("无")
	case o.Fill && !project.IsOriginal(o.Audio):
		return strings.Join(parts, lang.T("，")) + lang.T("，用原声补上")
	}
	return strings.Join(parts, lang.T("，")) + lang.T("，静音")
}

// Realtime 按参考画面估算编码速度（倍实时）。
func Realtime(ctx context.Context, p *project.Project, video *compress.Video, fast bool) (float64, error) {
	if video.Hardware() != "videotoolbox" {
		return 0, nil
	}
	source, err := Source(ctx, p)
	if err != nil {
		return 0, err
	}
	return 1 / secondsPerSecond(source.Video(), video.Media(source).Video(), video, fast), nil
}

// 以 M5 上的 4K 50p 为基准，解码按原片、编码按成片的像素量换算。
func secondsPerSecond(source, target *media.Stream, video *compress.Video, fast bool) float64 {
	pixels := func(s *media.Stream) float64 { return float64(s.Width*s.Height) * s.FrameRate() }
	const base = 3840 * 2160 * 50
	if !video.Soft() {
		return (pixels(source) + 2*pixels(target)) / (3 * base * 1.28) * compress.Speed(true) / compress.Speed(fast)
	}
	speed := 0.16
	if video.Codec == "h264" {
		speed = 0.41
	}
	if target.PixelFormat != "yuv420p" {
		speed = 0.13
		if video.Codec == "h264" {
			speed = 0.30
		}
	}
	// x265 8-bit 缩到 1080p 25p 实测 0.87 倍，据此分离解码用时。
	const decode = (8/0.87 - 1/0.16) / 7
	return (pixels(source)*decode + pixels(target)*(1/speed-decode)) / base
}

// EncodeTime 是画面全部重新编码大约要多少秒。
func EncodeTime(ctx context.Context, p *project.Project, start, stop float64, video *compress.Video, fast bool) (float64, error) {
	source, err := Source(ctx, p)
	if err != nil {
		return 0, err
	}
	target := video.Media(source).Video()
	scenes, err := p.Scenes(ctx)
	work := 0.0
	for _, scene := range scenes {
		work += max(0, min(stop, scene.End)-max(start, scene.Start)) * secondsPerSecond(scene.Clip.Media.Video(), target, video, fast)
	}
	return work, err
}

// VideoBitrate 只计画面；流没有标明码率时，用文件总码率扣除声音和附加数据。
func VideoBitrate(c *project.Clip) (float64, error) {
	m := c.Media
	video := m.Video()
	if rate := video.Bits(); rate != 0 {
		return rate, nil
	}
	info, err := os.Stat(c.File)
	if err != nil {
		return 0, err
	}
	other := 0.0
	for i := range m.Streams {
		if s := &m.Streams[i]; s != video {
			other += s.Bits()
		}
	}
	return max(0, float64(info.Size())*8/m.Duration-other), nil
}

// FreeSpace 是 output 所在的盘还能用多少；要覆盖的旧文件会让出来。无法查询时 ok 为假。
func FreeSpace(output string) (free float64, ok bool) {
	free, ok = available(filepath.Dir(output))
	if !ok {
		return 0, false
	}
	if info, err := os.Stat(output); err == nil {
		free += float64(info.Size())
	}
	return free, true
}

// Size 是对一次导出的估算，字节。
type Size struct {
	Film      float64 // 成片
	Lossless  float64 // 不重编码时的成片
	Temporary float64 // 导出过程中的中间文件
}

// Sizes 估算成片和中间文件的大小。
func Sizes(ctx context.Context, p *project.Project, output string, o Options) (size Size, err error) {
	start, stop := o.Start, min(o.End, p.End())
	seconds := stop - start
	if o.copyAll(p, output) {
		c := p.VideoClips()[0]
		rate, err := VideoBitrate(c)
		if err != nil {
			return size, err
		}
		for _, a := range c.Media.Audio() {
			rate += a.Bits()
		}
		film := rate * max(0, seconds) / 8
		return Size{film, film, 0}, nil
	}
	video, sound, err := o.compression(p, output)
	if err != nil {
		return size, err
	}
	mix, err := o.mix(p)
	if err != nil {
		return size, err
	}
	if !isSoundOnly(output) && p.HasVideo() {
		scenes, err := p.Scenes(ctx)
		if err != nil {
			return size, err
		}
		reference, odd := p.Reference().Media.Video(), p.Converted()
		hevc, differs := reference.CodecName == "hevc", false
		var parts []float64
		for _, scene := range scenes {
			part := 0.0
			if used := min(stop, scene.End) - max(start, scene.Start); used > 0 {
				rate, err := VideoBitrate(scene.Clip)
				if err != nil {
					return size, err
				}
				part = rate / 8 * used
				differs = differs || scene.Clip.Media.Video().ExtradataHash != reference.ExtradataHash
			}
			parts = append(parts, part)
			size.Film += part
		}
		// 转换、截取、重新封装的画面要先写成中间文件；H.265 的 MKV 里参数不一致时，全部都要重新封装
		every := hevc && media.Ext(output) == ".mkv" && differs
		for i, scene := range scenes {
			s := scene.Clip.Media.Video()
			if every || slices.Contains(odd, scene.Clip) || !scene.Whole() || s.TimeBase != reference.TimeBase ||
				s.ExtradataHash != reference.ExtradataHash && s.CodecName == "hevc" {
				size.Temporary += parts[i]
			}
		}
	}
	size.Lossless = size.Film
	if video != nil {
		source, err := Source(ctx, p)
		if err != nil {
			return size, err
		}
		size.Film = video.Bandwidth(video.Media(source).Video()) * 1e6 / 8 * seconds
		size.Temporary = size.Film
	}
	if len(p.Tracks()) == 0 {
		return size, nil
	}
	audioSize := func(track string, saved *compress.Sound, attached bool) float64 {
		if c := Copied(p, track, output, saved, attached); c != nil && c.Sound().Bits() != 0 {
			return c.Sound().Bits() * seconds / 8
		}
		chosen := SoundFor(p, track, output, saved, mix, o.Fill)
		return float64(chosen.Bits(chosen.Rate)) * seconds / 8
	}
	for n, track := range append([]string{o.Audio}, o.Attach...) {
		original := audioSize(track, nil, n > 0)
		size.Lossless += original
		if sound != nil {
			original = audioSize(track, sound, n > 0)
		}
		size.Film += original
	}
	return size, nil
}

// Shortage 在空间不够时返回说明，否则返回空文字。都是估算。
func Shortage(ctx context.Context, p *project.Project, output string, o Options) (string, error) {
	return shortage(ctx, p, output, o, false)
}

// PicksShortage 是每个选段一个文件时的空间检查。
func PicksShortage(ctx context.Context, p *project.Project, output string, o Options) (string, error) {
	return shortage(ctx, p, output, o, true)
}

var freeSpace = FreeSpace

func shortage(ctx context.Context, p *project.Project, output string, o Options, split bool) (string, error) {
	path, sizes := output, Sizes
	if split {
		path, sizes = strings.TrimSuffix(output, filepath.Ext(output)), PicksSizes
	}
	free, ok := freeSpace(path)
	if !ok {
		return "", nil // 文件夹不存在，导出时会说明
	}
	if err := p.Check(); err != nil {
		return "", err
	}
	size, err := sizes(ctx, p, output, o)
	if split {
		for _, f := range p.PickFiles(output) {
			if info, err := os.Stat(f.Path); err == nil && info.Mode().IsRegular() {
				free += float64(info.Size())
			}
		}
	}
	if err != nil || size.Film+size.Temporary <= free {
		return "", err
	}
	note := ""
	if size.Temporary > 0 {
		note = lang.T("（其中中间文件 ") + ShowSize(size.Temporary) + lang.T("，用完就删）")
	}
	return lang.T("空间不够：大约需要 ") + ShowSize(size.Film+size.Temporary) + note + lang.T("，磁盘只剩 ") + ShowSize(free), nil
}

// Clock 是 时:分:秒。
func Clock(seconds float64) string {
	n := number.Int(seconds)
	return fmt.Sprintf("%d:%02d:%02d", n/3600, n/60%60, n%60)
}

// ShowSize 是给人看的文件大小。
func ShowSize(count float64) string {
	if count >= 1e9 {
		return fmt.Sprintf("%.1f GB", count/1e9)
	}
	return fmt.Sprintf("%.1f MB", count/1e6)
}
