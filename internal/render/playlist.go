package render

import (
	"cmp"
	"context"
	"fmt"
	"hash/fnv"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/levels"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
)

const (
	stillSeconds = 60 // 黑场、图片和静音做成一小段，不够长就重复
	stillRate    = 10 // 帧率
)

// playlistEntry 是 mpv 播放列表（EDL）里的一段。
func playlistEntry(path string, start, length float64) string {
	return fmt.Sprintf("%%%d%%%s,%.6f,%.6f", len(path), path, start, length)
}

func repeated(path string, length float64) (out []string) {
	for i := 0.0; i < math.Ceil(length); i += stillSeconds {
		out = append(out, playlistEntry(path, 0, min(stillSeconds, length-i)))
	}
	return out
}

// stillVideo 把黑场或图片做成一小段成片画幅的视频。
func stillVideo(ctx context.Context, p *project.Project, picture, folder string) (string, error) {
	key := fnv.New64a()
	if picture != "" {
		info, err := os.Stat(picture)
		if err != nil {
			return "", err
		}
		fmt.Fprint(key, picture, info.ModTime().UnixNano())
	}
	path := filepath.Join(folder, fmt.Sprintf("still-%d.mp4", key.Sum64()))
	if exists(path) {
		return path, nil
	}
	source, err := Source(ctx, p)
	if err != nil {
		return "", err
	}
	s := compress.Video{Codec: "h264", Height: 720}.Media(source).Video()
	input := []string{"-f", "lavfi", "-i", fmt.Sprintf("color=black:s=%dx%d:r=%d", s.Width, s.Height, stillRate)}
	if picture != "" {
		png := strings.TrimSuffix(path, ".mp4") + ".png"
		if err := still(ctx, picture, png); err != nil {
			return "", err
		}
		input = []string{"-loop", "1", "-framerate", itoa(stillRate), "-i", png}
	}
	size := fmt.Sprintf("%d:%d", s.Width, s.Height)
	_, err = media.Output(ctx, lang.T("无法生成空档画面"), "ffmpeg", slices.Concat([]string{"-v", "error"}, input,
		[]string{"-t", itoa(stillSeconds), "-vf", fmt.Sprintf("scale=%s:force_original_aspect_ratio=decrease,"+
			"pad=%s:-1:-1:black,setsar=1,format=yuv420p", size, size),
			"-c:v", "libx264", "-preset", "ultrafast", "-g", itoa(stillRate), "-y", path})...)
	return path, err
}

// soundFormat 是解码后的声音格式。
type soundFormat struct {
	sample         string
	rate, channels int
}

func formatOf(s *media.Stream) soundFormat { return soundFormat{s.SampleFormat, s.Rate(), s.Channels} }

// silentFile 是一小段静音，解码后的格式与 s 相同。
func silentFile(ctx context.Context, s *media.Stream, folder string) (string, error) {
	f, layout := formatOf(s), s.ChannelLayout
	if layout == "" {
		layout = fmt.Sprintf("%dc", f.channels)
		if f.channels <= 2 {
			layout = []string{"", "mono", "stereo"}[f.channels]
		}
	}
	codec, ext := []string{"wavpack", "-sample_fmt", f.sample}, "wv" // 分声道存放的格式，只有 WavPack 能照原样解出来
	if pcm := map[string]string{"u8": "pcm_u8", "s16": "pcm_s16le", "s32": "pcm_s32le", "flt": "pcm_f32le", "dbl": "pcm_f64le"}[f.sample]; pcm != "" {
		codec, ext = []string{pcm}, "wav"
	}
	path := filepath.Join(folder, fmt.Sprintf("silence-%s-%d-%s.%s", f.sample, f.rate, layout, ext))
	if exists(path) {
		return path, nil
	}
	_, err := media.Output(ctx, lang.T("无法准备要听的声音"), "ffmpeg", slices.Concat([]string{"-v", "error", "-f", "lavfi", "-i",
		fmt.Sprintf("anullsrc=r=%d:cl=%s", f.rate, layout), "-t", itoa(stillSeconds), "-c:a"}, codec, []string{"-y", path})...)
	return path, err
}

// voice 是播放列表里的一条音轨。
type voice struct {
	name   string
	pieces []piece
}

// parts 在混音时把一条音轨按来源和格式拆成几条，同一条里别处为静音。
//
// mpv 遇到格式变化会重建整个混音滤镜，各条音轨就对不齐了，所以每条从头到尾格式不变。
func parts(p *project.Project, track string, fill bool) (out []voice) {
	type kind struct {
		track string
		soundFormat
	}
	all := pieces(p, track, 0, p.End(), filling(p, track, fill))
	var kinds []kind
	of := func(x piece) kind { return kind{x.track, formatOf(x.clips[0].Sound())} }
	for _, x := range all {
		if x.clips != nil && !slices.Contains(kinds, of(x)) {
			kinds = append(kinds, of(x))
		}
	}
	for i, k := range kinds {
		own := slices.Clone(all)
		for n, x := range own {
			if x.clips != nil && of(x) != k {
				own[n].clips = nil
			}
		}
		out = append(out, voice{fmt.Sprintf("%s/%d", track, i), own})
	}
	return out
}

// Playlist 是整条时间线的 mpv 播放列表：第一条是画面，之后每条音轨一条，再是混音要用的。
func Playlist(ctx context.Context, p *project.Project, folder string, fill bool, mix []project.Gain) (string, error) {
	type shot struct {
		start   float64
		clip    *project.Clip
		picture string
	}
	var shots []shot
	if p.HasVideo() {
		scenes, err := p.Scenes(ctx)
		if err != nil {
			return "", err
		}
		for _, s := range scenes {
			shots = append(shots, shot{s.Start, s.Clip, ""})
		}
	}
	visuals, err := p.Visuals(ctx)
	if err != nil {
		return "", err
	}
	for _, v := range visuals {
		if !isFile(v.Picture) {
			v.Picture = ""
		}
		shots = append(shots, shot{v.Start, nil, v.Picture})
	}
	slices.SortStableFunc(shots, func(a, b shot) int { return cmp.Compare(a.start, b.start) })
	if shots[0].start > 1e-6 {
		shots = slices.Insert(shots, 0, shot{})
	}
	var picture []string
	for i, s := range shots {
		length := p.End() - s.start // 很短的间隙没有列出来，前一段延长过去，停在最后一帧，与导出一致
		if i+1 < len(shots) {
			length = shots[i+1].start - s.start
		}
		if s.clip != nil {
			picture = append(picture, playlistEntry(s.clip.File, s.clip.ToFile(s.start)+s.clip.Media.StartTime, length))
			continue
		}
		path, err := stillVideo(ctx, p, s.picture, folder)
		if err != nil {
			return "", err
		}
		picture = append(picture, repeated(path, length)...)
	}
	streams := []string{strings.Join(picture, ";")}

	var voices []voice
	for _, t := range p.Tracks() {
		voices = append(voices, voice{t, pieces(p, t, 0, p.End(), filling(p, t, fill))})
	}
	for _, g := range mix {
		voices = append(voices, parts(p, g.Track, fill)...)
	}
	for _, v := range voices {
		like := &media.Stream{SampleFormat: "s16", SampleRate: "48000", Channels: 2} // 整条都没有录音时用这个
		if i := slices.IndexFunc(v.pieces, func(x piece) bool { return x.clips != nil }); i >= 0 {
			like = v.pieces[i].clips[0].Sound()
		}
		sound := []string{"!track_meta,title=" + v.name}
		for _, x := range v.pieces {
			if x.clips == nil {
				path, err := silentFile(ctx, like, folder)
				if err != nil {
					return "", err
				}
				sound = append(sound, repeated(path, x.end-x.start)...)
				continue
			}
			clip, count := x.clips[0], 1.0
			if clip.Drift != 0 { // 录音机走时偏差：切成小段，每段开头重新对准，错开的只有一两个采样
				count = max(1, math.Ceil((x.end-x.start)/max(0.25, 1/(float64(clip.Sound().Rate())*math.Abs(clip.Drift)))))
			}
			// 先把接缝取整再相减，否则几百段的误差会累积
			seam := func(i float64) float64 { return number.Round(x.start+(x.end-x.start)*i/count, 6) }
			for i := 0.0; i < count; i++ {
				sound = append(sound, playlistEntry(clip.File, max(0, clip.ToFile(seam(i)))+clip.Media.StartTime, seam(i+1)-seam(i)))
			}
		}
		streams = append(streams, strings.Join(sound, ";"))
	}
	return "edl://" + strings.Join(streams, ";!new_stream;"), nil
}

// soundFilter 是一条音轨的电平和极性，与 graph.track 一致；用原声补上的部分各用各的。
func soundFilter(p *project.Project, track string, all []piece, mixing bool) string {
	reference := !mixing && p.Clips(track)[0].Inverted
	type stage struct {
		until float64
		gains [2]float64
	}
	var stages []stage
	declip := false
	for _, x := range all {
		if x.clips == nil {
			continue
		}
		clip, level := x.clips[0], p.Levels[x.track]
		declip = declip || level.Declip
		gains := level.Gains()
		if clip.Sound().Channels == 1 { // 单声道变成立体声时会低 3 dB
			gains[0], gains[1] = gains[0]*math.Sqrt2, gains[1]*math.Sqrt2
		}
		if clip.Inverted != reference && (mixing || x.track != track) {
			gains[0], gains[1] = -gains[0], -gains[1]
		}
		if n := len(stages); n > 0 && stages[n-1].gains == gains {
			stages = stages[:n-1]
		}
		stages = append(stages, stage{x.end, gains})
	}
	var steps []string
	if declip {
		steps = append(steps, levels.DeclipFilter)
	}
	steps = append(steps, "aformat=sample_fmts=dblp:channel_layouts=stereo")
	if len(stages) == 1 {
		steps = append(steps, fmt.Sprintf("pan=stereo|c0=%.9f*c0|c1=%.9f*c1", stages[0].gains[0], stages[0].gains[1]))
	} else if n := len(stages) - 1; n > 0 {
		var sides [2]string
		for ch := range sides {
			value := number.Fixed(stages[n].gains[ch], 9)
			for i := n - 1; i >= 0; i-- {
				value = fmt.Sprintf("if(lt(t,%.6f),%.9f,%s)", stages[i].until, stages[i].gains[ch], value)
			}
			sides[ch] = fmt.Sprintf("val(%d)*%s", ch, value)
		}
		steps = append(steps, "aeval='"+strings.Join(sides[:], "|")+"':c=same")
	}
	return strings.Join(steps, ",")
}

// Heard 是要听的一条音轨和它的滤镜。
type Heard struct{ Name, Filter string }

// Listening 是要听的声音：一条音轨，或混音的几条和相加后要降低的 dB 数。
func Listening(ctx context.Context, p *project.Project, o Options) (tracks []Heard, lower float64, err error) {
	if o.Audio != project.Mix {
		if slices.Contains(p.Tracks(), o.Audio) {
			all := pieces(p, o.Audio, 0, p.End(), filling(p, o.Audio, o.Fill))
			tracks = append(tracks, Heard{o.Audio, soundFilter(p, o.Audio, all, false)})
		}
		return tracks, 0, nil
	}
	peak, err := MixPeak(ctx, p, o.Mix)
	if err != nil {
		return nil, 0, err
	}
	if peak > 0 {
		lower = project.TargetPeak - peak
	}
	for _, g := range o.Mix {
		for _, v := range parts(p, g.Track, o.Fill) {
			tracks = append(tracks, Heard{v.name, soundFilter(p, g.Track, v.pieces, true) +
				",volume=" + number.Float(g.DB) + "dB:precision=double"})
		}
	}
	return tracks, lower, nil
}
