package render

import (
	"context"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"syscall"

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
	if p.CutOnly() {
		return []Row{{lang.T("总长"), Clock(p.End())}, {lang.T("处理"), lang.T("只裁剪，画面和声音都原样复制")}}, nil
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
	picture, err := pictureRows(ctx, p, output, o, video, sound, stop)
	if err != nil {
		return nil, err
	}
	rows = append(rows, picture...)

	var peaks, names []string
	rate := 0
	for n, track := range append([]string{o.Audio}, o.Attach...) {
		copied := n > 0 && Copied(p, track, output, sound) != nil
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
		if n == 0 {
			first := track
			if track == project.Mix {
				first = mix[0].Track
			}
			rate = trackRate(p, first)
		}
		note := ""
		switch {
		case peak <= 0.05 || copied:
		case sound != nil && sound.Float():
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
	if sound != nil {
		rows = append(rows, Row{lang.T("编码"), sound.Describe(rate)})
	}
	rows = append(rows, Row{lang.T("峰值"), strings.Join(peaks, lang.T("，"))}, Row{lang.T("无录音"), silence(p, o, mix, stop)})

	text := lang.T("约 ") + ShowSize(size.Film)
	if video != nil || sound != nil {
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
	video *compress.Video, sound *compress.Sound, stop float64) ([]Row, error) {
	if isSoundOnly(output) {
		text := lang.T("只要声音，") + media.Ext(output)[1:]
		if sound == nil {
			text += " 24 bit"
		}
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
	if video != nil && compress.Hardware() {
		seconds, err := EncodeTime(ctx, p, o.Start, stop, s, o.Fast)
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

// EncodeTime 是画面全部重新编码大约要多少秒；s 是成片的画面规格。
func EncodeTime(ctx context.Context, p *project.Project, start, stop float64, s *media.Stream, fast bool) (float64, error) {
	scenes, err := p.Scenes(ctx)
	pixels := func(s *media.Stream) float64 { return float64(s.Width*s.Height) * s.FrameRate() }
	work := 0.0
	for _, scene := range scenes {
		// 实测用时：读原片约占三分之一，编码成片约占三分之二
		work += (pixels(scene.Clip.Media.Video()) + 2*pixels(s)) / 3 * max(0, min(stop, scene.End)-max(start, scene.Start))
	}
	return work / compress.Speed(fast), err
}

// FreeSpace 是 output 所在的盘还能用多少；要覆盖的旧文件会让出来。文件夹不存在时 ok 为假。
func FreeSpace(output string) (free float64, ok bool) {
	var disk syscall.Statfs_t
	if syscall.Statfs(filepath.Dir(output), &disk) != nil {
		return 0, false
	}
	free = float64(disk.Bavail) * float64(disk.Bsize)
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
	if p.CutOnly() {
		m := p.VideoClips()[0].Media
		info, err := os.Stat(m.Path)
		if err != nil {
			return size, err
		}
		film := float64(info.Size()) * max(0, min(o.End, m.Duration)-start) / m.Duration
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
				info, err := os.Stat(scene.Clip.File)
				if err != nil {
					return size, err
				}
				own := 0.0
				for _, a := range scene.Clip.Media.Audio() {
					own += math.Trunc(a.Bits()) / 8
				}
				part = max(0, float64(info.Size())/scene.Clip.Media.Duration-own) * used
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
	for n, track := range append([]string{o.Audio}, o.Attach...) {
		if c := Copied(p, track, output, sound); n > 0 && c != nil {
			same := math.Trunc(c.Sound().Bits()) / 8 * seconds
			size.Lossless += same
			size.Film += same
			continue
		}
		if track == project.Mix {
			track = mix[0].Track
		}
		rate := trackRate(p, track)
		plain := float64(rate*2*3) * seconds // 双声道 24 bit 未压缩时的大小
		size.Lossless += plain
		if sound != nil {
			plain = float64(sound.Bits(rate)) / 8 * seconds
		}
		size.Film += plain
	}
	return size, nil
}

// Shortage 在空间不够时返回说明，否则返回空文字。都是估算。
func Shortage(ctx context.Context, p *project.Project, output string, o Options) (string, error) {
	free, ok := FreeSpace(output)
	if !ok {
		return "", nil // 文件夹不存在，导出时会说明
	}
	if err := p.Check(); err != nil {
		return "", err
	}
	size, err := Sizes(ctx, p, output, o)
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
