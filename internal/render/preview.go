package render

import (
	"bytes"
	"cmp"
	"context"
	"encoding/binary"
	"fmt"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
)

func needPlayer() error {
	if _, err := exec.LookPath("ffplay"); err != nil {
		return media.Errorf("找不到 ffplay，请安装完整版 FFmpeg（macOS：brew install ffmpeg）")
	}
	return nil
}

// Preview 渲染一小段到 folder 里，走的就是正式导出的流程；返回播放它的命令。
// r 里只用 Audio、Mix、Fill、Log 和 Run。
func Preview(ctx context.Context, p *project.Project, folder string, at, duration float64, r Request) ([]string, error) {
	if err := needPlayer(); err != nil {
		return nil, err
	}
	log := r.Log
	r.Output, r.Start, r.End, r.Fast, r.Overwrite = filepath.Join(folder, "preview.mkv"), at, at+duration, true, true
	r.Attach, r.Sound, r.Video = nil, nil, nil
	names := []string{title(r.Audio)}
	for _, t := range p.Tracks() {
		if t != r.Audio {
			r.Attach, names = append(r.Attach, t), append(names, title(t))
		}
	}
	if p.HasVideo() {
		scenes, err := p.Scenes(ctx)
		if err != nil {
			return nil, err
		}
		odd := p.Converted()
		if slices.ContainsFunc(scenes, func(s project.Scene) bool {
			return slices.Contains(odd, s.Clip) && s.Start < at+duration && s.End > at
		}) { // 要转换规格的画面用原尺寸编码太慢，整段改用小画面
			log(lang.T("预览    这一段有画面要转换规格，先用 720p 显示，导出时仍是原尺寸"))
			r.Video = &compress.Video{Codec: "h264", Rate: "high", Height: 720}
		}
	}
	r.Log = func(text string) {
		if !strings.HasPrefix(text, lang.T("输出")) {
			log(text)
		}
	}
	if err := render(ctx, p, r); err != nil {
		return nil, err
	}
	log(lang.F("预览    按 a 切换音轨（%s），左右方向键快进快退，q 关闭", strings.Join(names, " → ")))
	return player(lang.T("handy_bootleg 预览"), r.Output), nil
}

const checkRate = 48000 // 试听用的采样率

// Check 检查对齐：开头、中间、结尾各取几秒，左耳原声、右耳录音；返回播放它的命令。
//
// track 是要听的机位，为空就用要导出的；only 是只听某个文件，nil 为全部。
func Check(ctx context.Context, p *project.Project, folder, track string, only *project.Clip, log func(string)) ([]string, error) {
	if err := needPlayer(); err != nil {
		return nil, err
	}
	const seconds = 5.0
	tracks := p.Tracks()
	mics := slices.DeleteFunc(slices.Clone(tracks), project.IsOriginal)
	if only != nil {
		for _, t := range mics {
			if slices.Contains(p.Clips(t), only) {
				track = t
			}
		}
	}
	if !project.IsMic(track) {
		if track = p.Sound(); !project.IsMic(track) && len(mics) > 0 {
			track = mics[0]
		}
	}
	type window struct {
		start, end float64
		original   string
	}
	var spots []window
	for _, original := range tracks {
		if !project.IsOriginal(original) || !slices.Contains(mics, track) {
			continue
		}
		for _, x := range pieces(p, original, 0, p.End(), nil) {
			for _, y := range pieces(p, track, 0, p.End(), nil) {
				if x.clips != nil && y.clips != nil && min(x.end, y.end)-max(x.start, y.start) >= 1 &&
					(only == nil || only == x.clips[0] || only == y.clips[0]) {
					spots = append(spots, window{max(x.start, y.start), min(x.end, y.end), original})
				}
			}
		}
	}
	if len(spots) == 0 {
		who := lang.T("录音")
		if only != nil {
			who = only.Name()
		}
		return nil, media.Errorf("%s没有与原声重叠的部分，无法试听对齐", who)
	}
	slices.SortFunc(spots, func(a, b window) int {
		return cmp.Or(cmp.Compare(a.start, b.start), cmp.Compare(a.end, b.end), cmp.Compare(a.original, b.original))
	})
	total := 0.0
	for _, s := range spots {
		total += s.end - s.start
	}
	var windows []window
	for _, share := range []float64{0.03, 0.5, 0.97} {
		at := share * total
		for _, s := range spots {
			if at < s.end-s.start {
				begin := max(s.start, min(s.start+at, s.end-seconds))
				if n := len(windows); n == 0 || begin >= windows[n-1].end { // 太短时不重复听
					windows = append(windows, window{begin, min(s.end, begin+seconds), s.original})
				}
				break
			}
			at -= s.end - s.start
		}
	}

	g := &graph{job: &job{ctx: ctx, p: p}}
	all := ""
	var times []string
	for n, w := range windows {
		for _, side := range [][2]string{{"left", w.original}, {"right", track}} {
			label := fmt.Sprintf("%s%d", side[0], n)
			g.track(side[1], w.start, w.end, checkRate, false, label, true)
			g.filter("[%s]pan=mono|c0=0.5*c0+0.5*c1,aformat=sample_fmts=fltp:channel_layouts=mono[%sear%d]", label, side[0], n)
		}
		g.filter("[leftear%d][rightear%d]join=inputs=2:channel_layout=stereo[both%d]", n, n, n)
		all += fmt.Sprintf("[both%d]", n)
		times = append(times, Clock(w.start))
	}
	g.filter("%sconcat=n=%d:v=0:a=1[out]", all, len(windows))
	raw, err := media.Output(ctx, lang.T("无法准备要听的声音"), "ffmpeg", slices.Concat([]string{"-v", "error"}, g.inputs,
		[]string{"-filter_complex", strings.Join(g.filters, ";"), "-map", "[out]", "-f", "f32le", "-"})...)
	if err != nil {
		return nil, err
	}
	sound := make([][2]float32, len(raw)/8)
	binary.Read(bytes.NewReader(raw), binary.LittleEndian, sound)
	var out [][2]float32
	for i, w := range windows {
		part := sound[:min(len(sound), number.Int((w.end-w.start)*checkRate))]
		sound = sound[len(part):]
		if i > 0 {
			out = append(out, make([][2]float32, checkRate*2/5)...)
		}
		out = append(out, evened(part)...)
	}
	path := filepath.Join(folder, "check.wav")
	if err := writeFloatWAV(path, out); err != nil {
		return nil, err
	}
	log(lang.F("试听    L 原声，R %s：%s", title(track), strings.Join(times, lang.T("、"))))
	return player(lang.T("handy_bootleg 对齐试听：L 原声，R 录音"), path, "-showmode", "waves"), nil
}

// evened 让两耳一样响，又不超过满刻度。
func evened(part [][2]float32) [][2]float32 {
	for ch := range 2 {
		power, peak := 0.0, 0.0
		for _, x := range part {
			v := float64(x[ch])
			power, peak = power+v*v, max(peak, math.Abs(v))
		}
		gain := float32(min(0.1/(math.Sqrt(power/float64(len(part)))+1e-9), 0.9/(peak+1e-9)))
		for i := range part {
			part[i][ch] *= gain
		}
	}
	return part
}

func writeFloatWAV(path string, samples [][2]float32) error {
	size := uint32(len(samples) * 8)
	var out bytes.Buffer
	out.WriteString("RIFF")
	binary.Write(&out, binary.LittleEndian, 36+size)
	out.WriteString("WAVEfmt ")
	binary.Write(&out, binary.LittleEndian, struct {
		Size             uint32
		Format, Channels uint16
		Rate, Bytes      uint32
		Block, Bits      uint16
	}{16, 3, 2, checkRate, checkRate * 8, 8, 32})
	out.WriteString("data")
	binary.Write(&out, binary.LittleEndian, size)
	binary.Write(&out, binary.LittleEndian, samples)
	return os.WriteFile(path, out.Bytes(), 0o644)
}
