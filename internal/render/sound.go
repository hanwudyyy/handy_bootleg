package render

import (
	"context"
	"fmt"
	"math"
	"slices"
	"strings"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/levels"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
)

// graph 收集合成命令的输入、滤镜和输出音轨。
type graph struct {
	*job
	start, stop           float64
	sound                 *compress.Sound
	inputs, filters, maps []string
}

// next 是下一个输入文件的编号。
func (g *graph) next() (n int) {
	for _, a := range g.inputs {
		if a == "-i" {
			n++
		}
	}
	return n
}

func (g *graph) filter(format string, args ...any) {
	g.filters = append(g.filters, fmt.Sprintf(format, args...))
}

// tracks 添加全部要导出的音轨，第一条为默认。
func (g *graph) tracks(mix []project.Gain) error {
	if len(g.p.Tracks()) == 0 {
		return nil
	}
	ext := media.Ext(g.Output)
	for n, track := range append([]string{g.Audio}, g.Attach...) {
		disposition := "default"
		if n > 0 {
			disposition = "0"
		}
		about := []string{fmt.Sprintf("-metadata:s:a:%d", n), "title=" + title(track),
			fmt.Sprintf("-disposition:a:%d", n), disposition}
		if clip := Copied(g.p, track, g.Output, g.sound, n > 0); clip != nil {
			input, seek := g.next(), clip.ToFile(g.start)
			if late := clip.Media.AudioStart() - seek; strings.Contains(clip.Media.Format, "mpegts") && late > 0 {
				g.inputs = append(g.inputs, "-itsoffset", number.Fixed(late, 6)) // 只取声音时，ffmpeg 会把 0 秒改到声音的起点
			}
			g.inputs = append(g.inputs, "-ss", number.Fixed(seek, 6), "-i", clip.File)
			g.maps = slices.Concat(g.maps, []string{"-map", fmt.Sprintf("%d:a:0", input), fmt.Sprintf("-c:a:%d", n), "copy"}, about)
			if g.Start != 0 {
				g.maps = append(g.maps, fmt.Sprintf("-copypriorss:a:%d", n), "0") // 丢弃起点之前的包；从头导出时开头那个包要留着
			}
			continue
		}
		chosen := SoundFor(g.p, track, g.Output, g.sound, mix, g.Fill)
		label := fmt.Sprintf("out%d", n)
		if track == project.Mix {
			rate := trackRate(g.p, mix[0].Track)
			if err := g.mixed(mix, rate, label); err != nil {
				return err
			}
		} else {
			rate := trackRate(g.p, track)
			g.track(track, g.start, g.stop, rate, g.Fill, label, false)
			if !chosen.Float() {
				if err := g.warnOverload(track); err != nil {
					return err
				}
			}
		}
		// 未处理的 16 bit 原声无需再加抖动。
		if chosen.Depth != 16 || chosen.Codec == "aac" || track == project.Mix || !SixteenBit(g.p, track, chosen.Rate, g.Fill) {
			g.filter("[%s]%s[small%d]", label, chosen.Filter(chosen.Rate), n)
			label = fmt.Sprintf("small%d", n)
		}
		g.maps = append(g.maps, "-map", "["+label+"]", fmt.Sprintf("-c:a:%d", n))
		g.maps = append(g.maps, chosen.Encoder(n)...)
		if ext == ".wav" {
			g.maps = append(g.maps, "-rf64", "auto")
		}
		if !isSoundOnly(g.Output) {
			g.maps = append(g.maps, about...)
		}
	}
	return nil
}

func trackRate(p *project.Project, track string) int { return p.Clips(track)[0].Sound().Rate() }

// piece 是音轨上的一段；没有录音的部分 clips 为空。
type piece struct {
	start, end float64
	track      string // 实际取自哪条音轨
	clips      []*project.Clip
}

// pieces 把 [start, stop) 切成几段；fill 是没有录音时依次用来补的音轨。
func pieces(p *project.Project, track string, start, stop float64, fill []string) (out []piece) {
	cursor := start
	gap := func(a, b float64) {
		if b-a < 1e-6 {
			return
		}
		if len(fill) > 0 {
			out = append(out, pieces(p, fill[0], a, b, fill[1:])...)
		} else {
			out = append(out, piece{a, b, track, nil})
		}
	}
	for _, c := range p.Clips(track) {
		a := max(cursor, c.ToTimeline(c.Media.AudioStart()))
		if a-cursor < 1e-5 { // 无缝衔接的文件只差取整误差，不能夹进静音
			a = cursor
		}
		b := min(stop, c.ToTimeline(c.Media.AudioEnd()))
		if b-a < 0.001 {
			continue
		}
		gap(cursor, a)
		out = append(out, piece{a, b, track, []*project.Clip{c}})
		cursor = b
	}
	gap(cursor, stop)
	return out
}

// filling 是没有录音时依次用来补 track 的音轨；fill 为假时不补。
func filling(p *project.Project, track string, fill bool) []string {
	if !fill || project.IsOriginal(track) {
		return nil
	}
	return slices.DeleteFunc(p.Tracks(), func(t string) bool { return !project.IsOriginal(t) })
}

// Pieces 是一条音轨自己的各段录音。
func Pieces(p *project.Project, track string) (recorded, missing []project.Span) {
	for _, x := range pieces(p, track, 0, p.End(), nil) {
		if s := (project.Span{Start: x.start, End: x.end}); x.clips != nil {
			recorded = append(recorded, s)
		} else {
			missing = append(missing, s)
		}
	}
	return recorded, missing
}

// joined 把首尾相接的录音文件并成一段，先拼接再重采样，接缝才没有痕迹。
func joined(all []piece) (out []piece) {
	same := func(a, b *project.Clip) bool {
		x, y := a.Sound(), b.Sound()
		return a.Drift == b.Drift && a.Inverted == b.Inverted && x.CodecName == y.CodecName &&
			x.SampleRate == y.SampleRate && x.Channels == y.Channels
	}
	for _, x := range all {
		if n := len(out) - 1; n >= 0 && x.clips != nil && out[n].clips != nil {
			last, c := &out[n], x.clips[0]
			if last.end == x.start && last.track == x.track && !project.IsOriginal(x.track) &&
				same(c, last.clips[len(last.clips)-1]) && c.Sound().CodecName != "mp3" && math.Abs(c.ToFile(x.start)) < 1e-5 {
				last.end, last.clips = x.end, append(last.clips, c)
				continue
			}
		}
		out = append(out, x)
	}
	return out
}

// track 为一条音轨 [start, stop) 的部分添加输入和滤镜，输出为 [label]。
// 所有拼接点都按整条音轨的采样序号取整。
func (g *graph) track(track string, start, stop float64, rate int, fill bool, label string, mixing bool) {
	var names []string
	// 混音时全部以相机的极性为准；单独输出时录音保持原样，补进来的原声跟着录音走
	reference := !mixing && g.p.Clips(track)[0].Inverted
	for _, x := range joined(pieces(g.p, track, start, stop, filling(g.p, track, fill))) {
		samples := number.Int((x.end-start)*float64(rate)) - number.Int((x.start-start)*float64(rate))
		if samples < 1 {
			continue
		}
		name := fmt.Sprintf("%sp%d", label, len(names))
		names = append(names, "["+name+"]")
		if len(x.clips) == 0 {
			g.filter("anullsrc=r=%d:cl=stereo,atrim=end_sample=%d,aformat=sample_fmts=dblp[%s]", rate, samples, name)
			continue
		}
		clip, first := x.clips[0], g.next()
		stream, level := clip.Sound(), g.p.Levels[x.track]
		seek := max(0, clip.ToFile(x.start))
		var steps []string
		if stream.CodecName == "mp3" { // MP3 跳转不精确，从头解码再裁
			steps = append(steps, "atrim=start="+number.Fixed(seek, 6), "asetpts=PTS-STARTPTS")
		} else if seek > 1e-6 {
			g.inputs = append(g.inputs, "-ss", number.Fixed(seek, 6))
		}
		pads := ""
		for i, c := range x.clips {
			g.inputs = append(g.inputs, "-i", c.File)
			pads += fmt.Sprintf("[%d:a:0]", first+i)
		}
		if len(x.clips) > 1 {
			steps = append(steps, fmt.Sprintf("concat=n=%d:v=0:a=1", len(x.clips)))
		}
		if project.IsOriginal(x.track) {
			steps = append(steps, "aresample=async=1:first_pts=0")
		}
		if level.Declip {
			steps = append(steps, levels.DeclipFilter)
		}
		steps = append(steps, levels.StereoFilter(stream.Channels), "aformat=sample_fmts=dblp")
		gains := level.Gains()
		if clip.Inverted != reference && (mixing || x.track != track) {
			gains[0], gains[1] = -gains[0], -gains[1]
		}
		if gains != [2]float64{1, 1} {
			steps = append(steps, fmt.Sprintf("pan=stereo|c0=%.9f*c0|c1=%.9f*c1", gains[0], gains[1]))
		}
		if stream.Rate() != rate {
			steps = append(steps, "aresample="+itoa(rate))
		}
		steps = append(steps, media.AudioFilter(rate, float64(samples)/float64(rate), 1-clip.Drift))
		g.filter("%s%s[%s]", pads, strings.Join(steps, ","), name)
	}
	g.filter("%sconcat=n=%d:v=0:a=1[%s]", strings.Join(names, ""), len(names), label)
}

func (g *graph) mixed(mix []project.Gain, rate int, label string) error {
	names := ""
	for _, m := range mix {
		name := label + m.Track
		g.track(m.Track, g.start, g.stop, rate, g.Fill, name, true)
		g.filter("[%s]volume=%sdB:precision=double[%sg]", name, number.Float(m.DB), name)
		names += "[" + name + "g]"
	}
	peak, err := MixPeak(g.ctx, g.p, mix)
	if err != nil {
		return err
	}
	lower := 0.0
	if peak > 0 {
		lower = min(0, project.TargetPeak-peak)
		g.logf("混音    相加后峰值可能到 %+.1f dB，整体拉低 %.1f dB", peak, -lower)
	}
	g.filter("%samix=inputs=%d:normalize=0,volume=%.4fdB:precision=double[%s]", names, len(mix), lower, label)
	return nil
}

// MixPeak 用各音轨逐格峰值之和估计混音峰值（只会偏高），按整个工程计算，预览与导出才一致。
func MixPeak(ctx context.Context, p *project.Project, mix []project.Gain) (float64, error) {
	count := max(1, int(p.End()*levels.BinsPerSecond))
	total := make([][2]float64, count)
	top := 0.0
	for _, m := range mix {
		peaks, _, err := p.Envelope(ctx, m.Track, 0, p.End(), count)
		if err != nil {
			return 0, err
		}
		gain := math.Pow(10, m.DB/20)
		for i, x := range peaks {
			for ch := range x {
				total[i][ch] += x[ch] * gain
				top = max(top, total[i][ch])
			}
		}
	}
	return project.DB(top), nil
}

// SoundFor 是这条音轨实际使用的编码参数。
func SoundFor(p *project.Project, track, output string, sound *compress.Sound, mix []project.Gain, fill bool) compress.Sound {
	first := track
	if track == project.Mix {
		first = mix[0].Track
	}
	source := p.Clips(first)[0].Sound()
	touched := track == project.Mix || !SixteenBit(p, track, source.Rate(), fill)
	return compress.SoundFor(sound, source, media.Ext(output), touched)
}

// Copied 在原声可复制时返回文件。主音轨只在单片未指定声音设置时复制。
func Copied(p *project.Project, track, output string, sound *compress.Sound, attached bool) *project.Clip {
	if isSoundOnly(output) || !attached && (!p.CutOnly() || sound != nil) {
		return nil
	}
	if project.IsOriginal(track) && len(p.VideoClips()) == 1 && p.Levels[track].IsDefault() && (sound == nil || sound.Float()) {
		if c := p.Clips(track)[0]; media.HoldsAudio(media.Ext(output), c.Sound().CodecName) {
			return c
		}
	}
	return nil
}

// SixteenBit 表示全部来源都是 16 bit 且没有任何处理，输出也用 16 bit。
func SixteenBit(p *project.Project, track string, rate int, fill bool) bool {
	return !fill && p.Levels[track].IsDefault() && !slices.ContainsFunc(p.Clips(track), func(c *project.Clip) bool {
		return !strings.HasPrefix(c.Sound().CodecName, "pcm_s16") || c.Drift != 0 || c.Sound().Rate() != rate
	})
}

// warnOverload 提醒会削掉的部分：浮点录音和 AAC、MP3 解码后可以超过 0 dB，但导出为浮点以外的格式时会削掉。
func (g *graph) warnOverload(track string) error {
	if g.p.Levels[track].IsDefault() && !slices.ContainsFunc(g.p.Clips(track), func(c *project.Clip) bool {
		return strings.HasPrefix(c.Sound().SampleFormat, "flt") || strings.HasPrefix(c.Sound().SampleFormat, "dbl")
	}) {
		return nil
	}
	top, err := g.p.PeakAfter(g.ctx, track)
	if err == nil && top > 0 {
		g.logf("注意    %s峰值 %+.1f dB，超出部分会削顶；建议把 %s 的增益设为自动（level --gain auto）", title(track), top, track)
	}
	return err
}
