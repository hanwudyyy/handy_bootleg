// Package render 把工程渲染成一个文件：视频原样拼接，空档插入黑场或图片，音轨按时间线合成。
package render

import (
	"context"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/mp4"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/temp"
)

// Options 是导出的内容。
type Options struct {
	Audio      string // 音轨名，或 project.Mix
	Attach     []string
	Mix        []project.Gain // 混音用的音轨，空表示全部录音
	Fill       bool           // 用原声补录音空档
	Start, End float64        // End 为 math.Inf(1) 时到结尾
	Video      *compress.Video
	Sound      *compress.Sound
	Fast       bool // 硬件编码以速度优先，重编码和转换规格时都用
}

// Request 是一次导出。
type Request struct {
	Options
	Output            string
	Overwrite, DryRun bool
	Force             bool // 空间不够时照样开始
	Log               func(string)
	Run               media.Runner
}

// OptionsOf 是工程里保存的导出设置。
func OptionsOf(p *project.Project) (Options, error) {
	saved, tracks := &p.Export, p.Tracks()
	o := Options{Audio: p.Sound(), Fill: saved.Fill, Fast: saved.Fast, End: math.Inf(1), Sound: saved.Sound}
	if o.Audio == project.Mix {
		for _, t := range tracks {
			if i := slices.IndexFunc(saved.Mix, func(g project.Gain) bool { return g.Track == t }); i >= 0 {
				o.Mix = append(o.Mix, saved.Mix[i])
			}
		}
		if len(o.Mix) < 2 {
			return o, media.Errorf("混音至少需要两条音轨，请填写它们的 dB 数")
		}
	}
	if !p.SoundOnly() {
		for _, t := range tracks {
			if t != o.Audio && slices.Contains(saved.Attach, t) {
				o.Attach = append(o.Attach, t)
			}
		}
		o.Video = saved.Video
	}
	if len(p.Picks) > 0 {
		o.Start, o.End = p.Range()
		return o, nil
	}
	var err error
	if saved.Start != "" {
		o.Start, err = project.ParseTime(saved.Start)
	}
	if saved.End != "" && err == nil {
		o.End, err = project.ParseTime(saved.End)
	}
	return o, err
}

var audioFormats = map[string][]string{".wav": {"pcm"}, ".flac": {"flac"}, ".m4a": {"aac", "alac"}}

func isSoundOnly(output string) bool { return audioFormats[media.Ext(output)] != nil }

// compression 检查重编码的设置与输出格式是否相配，返回实际用的设置。
func (o *Options) compression(p *project.Project, output string) (*compress.Video, *compress.Sound, error) {
	video, sound, ext := o.Video, o.Sound, media.Ext(output)
	if video != nil {
		if err := video.Check(); err != nil {
			return nil, nil, err
		}
	}
	if sound != nil {
		if err := sound.Check(); err != nil {
			return nil, nil, err
		}
	}
	if isSoundOnly(output) {
		if len(o.Attach) > 0 {
			return nil, nil, media.Errorf("%s 只能放一条音轨，不能附带其他音轨", ext[1:])
		}
		if len(p.Tracks()) == 0 {
			return nil, nil, media.Errorf("工程里没有音轨")
		}
		if sound != nil && !slices.Contains(audioFormats[ext], sound.Codec) {
			return nil, nil, media.Errorf("仅音频请将 PCM 保存为 .wav，FLAC 保存为 .flac，ALAC 或 AAC 保存为 .m4a")
		}
		return nil, sound, nil
	}
	if video != nil && !p.HasVideo() && video.Codec != "h264" {
		return nil, nil, media.Errorf("图片画面只能使用 H.264")
	}
	return video, sound, nil
}

// mix 检查要导出的音轨，返回混音实际用的音轨和 dB 数；不混音时为空。
func (o *Options) mix(p *project.Project) ([]project.Gain, error) {
	tracks := p.Tracks()
	if len(tracks) == 0 && o.Audio == "original" && len(o.Attach) == 0 && len(o.Mix) == 0 {
		return nil, nil
	}
	named := append([]string{o.Audio}, o.Attach...)
	for _, g := range o.Mix {
		named = append(named, g.Track)
	}
	for _, t := range named {
		if t != project.Mix && !slices.Contains(tracks, t) {
			return nil, media.Errorf("工程里没有音轨 %s（现有：%s）", t, strings.Join(tracks, lang.T("、")))
		}
	}
	for i, t := range o.Attach {
		if t == project.Mix || t == o.Audio || slices.Contains(o.Attach[:i], t) {
			return nil, media.Errorf("附带的音轨不能是 mix，也不能重复")
		}
	}
	if o.Audio != project.Mix {
		if len(o.Mix) > 0 {
			return nil, media.Errorf("--mix 需要与 --audio mix 一起使用")
		}
		return nil, nil
	}
	mix := o.Mix
	if len(mix) == 0 {
		for _, t := range tracks {
			if !project.IsOriginal(t) {
				mix = append(mix, project.Gain{Track: t})
			}
		}
	}
	if len(mix) < 2 {
		return nil, media.Errorf("混音至少需要两条音轨，例如 --mix mic1=0 original=-6")
	}
	return mix, nil
}

func outOfRange(p *project.Project) error {
	return media.Errorf("时间范围无效：起点必须早于终点，且在总长 %.3f 秒以内", p.End())
}

// job 是进行中的一次导出。
type job struct {
	Request
	ctx       context.Context
	p         *project.Project
	tmp       string
	reference *media.Media      // 成片的画面规格
	stills    map[string]string // 图片路径 → 转成 PNG 的文件
}

func (j *job) logf(format string, args ...any) { j.Log(lang.F(format, args...)) }

// run 执行一步，写出中间文件；只看命令时不执行。
func (j *job) run(cmd []string, output string, duration float64, step string) error {
	if j.DryRun {
		return nil
	}
	return j.Run(j.ctx, append(cmd, "-y", output), output, duration, step)
}

// quick 执行很快、不需要上报进度的一步。
func (j *job) quick(message string, args ...string) error {
	if j.DryRun {
		return nil
	}
	_, err := media.Output(j.ctx, message, "ffmpeg", append([]string{"-v", "error"}, args...)...)
	return err
}

func title(track string) string {
	if name, ok := project.TrackNames[track]; ok {
		return lang.T(name)
	}
	return lang.T("混音")
}

func render(ctx context.Context, p *project.Project, r Request) (err error) {
	if err := p.Check(); err != nil {
		return err
	}
	video, sound, err := r.compression(p, r.Output)
	if err != nil {
		return err
	}
	mix, err := r.mix(p)
	if err != nil {
		return err
	}
	var target *media.Media
	codec, ext, soundOnly := "", media.Ext(r.Output), isSoundOnly(r.Output)
	if !soundOnly {
		target, err = Source(ctx, p)
		if err != nil {
			return err
		}
		if video != nil {
			target = video.Media(target)
		}
		codec = target.Video().CodecName
		if err := media.CheckContainer(r.Output, codec); err != nil {
			return err
		}
	}
	var files []string
	for _, c := range p.Files() {
		files = append(files, c.File)
	}
	if err := media.CheckOutput(r.Output, files, r.Overwrite, r.DryRun); err != nil {
		return err
	}
	stop := min(r.End, p.End())
	if r.Start >= stop {
		return outOfRange(p)
	}
	folder := filepath.Dir(r.Output)
	if r.DryRun {
		folder = ""
	}
	tmp, done, err := temp.Space(folder)
	if err != nil {
		return err
	}
	defer done()

	j := &job{r, ctx, p, tmp, target, map[string]string{}}
	g := &graph{job: j, stop: stop, sound: sound}
	base, trimmed, listing := r.Start, false, ""
	var fills []mp4.Fill
	begin := base
	if !soundOnly {
		var parts []entry
		switch {
		case video != nil:
			parts, err = j.compressed(video, base, stop)
		case p.HasVideo():
			parts, fills, begin, trimmed, err = j.copied(base, stop)
		default:
			parts, err = j.pictures(base, stop)
		}
		if err != nil {
			return err
		}
		lead := ""
		if p.HasVideo() && video == nil {
			lead = project.Resolve(p.Reference().File)
		}
		listing = concatList(parts, stop, lead)
		path := filepath.Join(tmp, "list.ffconcat")
		if base = begin; trimmed { // 从关键帧前一点开始，避免取整误差跳过该关键帧
			base = begin - media.SeekMargin
		}
		origin := 0.0
		if !r.DryRun {
			if err := os.WriteFile(path, []byte(listing), 0o644); err != nil {
				return err
			}
			if origin, err = concatStart(ctx, path); err != nil {
				return err
			}
		}
		if seek := base - parts[0].zero - origin; seek > 1e-6 {
			g.inputs = append(g.inputs, "-ss", number.Fixed(seek, 6))
		} else if seek < -1e-6 {
			// 没有声音的文件以第一个关键帧为 0 秒，但相机文件开头可能还有更早显示的几帧，要移回来
			g.inputs = append(g.inputs, "-itsoffset", number.Fixed(-seek, 6))
		}
		g.inputs = append(g.inputs, "-f", "concat", "-safe", "0", "-i", path)
		g.maps = []string{"-map", "0:V:0", "-c:v", "copy"}
	}
	g.start = base
	if err := g.tracks(mix); err != nil {
		return err
	}
	cmd := append([]string{"ffmpeg", "-hide_banner", "-v", "error"}, g.inputs...)
	if len(g.filters) > 0 {
		cmd = append(cmd, "-filter_complex", strings.Join(g.filters, ";"))
	}
	cmd = append(cmd, g.maps...)
	// H.265 的空档画面与原片解码参数不同：MKV 让每个关键帧自带参数，MP4/MOV 事后补登说明
	hevcFill := codec == "hevc" && len(fills) > 0
	if hevcFill && ext == ".mkv" {
		cmd = append(cmd, "-bsf:v", "hevc_mp4toannexb")
	}
	if trimmed {
		cmd = append(cmd, "-copypriorss", "0")
	}
	if ext == ".mp4" || ext == ".mov" {
		// 不用 +faststart：写完后要把整个文件再搬一遍，几十 GB 的成片会长时间停在 100%
		switch codec {
		case "h264":
			cmd = append(cmd, "-tag:v", "avc1")
		case "hevc":
			cmd = append(cmd, "-tag:v", "hvc1")
		}
	}
	cmd = append(cmd, "-t", number.Fixed(stop-base, 6))
	if r.DryRun {
		j.Log(lang.T("命令    ") + ShellJoin(append(cmd, "-y", r.Output)))
		if listing != "" {
			j.Log(lang.T("拼接列表\n") + strings.TrimRight(listing, "\n"))
		}
		j.Log(lang.T("未生成文件（--dry-run）"))
		return nil
	}
	if err := j.run(cmd, r.Output, stop-base, lang.T("合成")); err != nil {
		return err
	}
	if hevcFill && ext != ".mkv" {
		for i := range fills {
			fills[i].Start -= begin
			fills[i].End -= begin
		}
		if err := mp4.AddDescriptions(r.Output, fills); err != nil {
			os.Remove(r.Output)
			return fmt.Errorf(lang.T("无法写入空档画面的编码说明：%w"), err)
		}
	}
	j.Log(lang.T("输出    ") + r.Output)
	return nil
}

var unsafeInShell = regexp.MustCompile(`[^\w@%+=:,./-]`)

// ShellJoin 把命令写成可以粘贴到终端里的样子。
func ShellJoin(args []string) string { return shellJoin(args, filepath.Separator == '\\') }

func shellJoin(args []string, windows bool) string {
	out := make([]string, len(args))
	for i, a := range args {
		if out[i] = a; a == "" || unsafeInShell.MatchString(a) {
			if windows {
				out[i] = windowsArg(a)
				continue
			}
			out[i] = "'" + strings.ReplaceAll(a, "'", `'"'"'`) + "'"
		}
	}
	return strings.Join(out, " ")
}

// 双引号前的反斜杠要加倍，包括收尾的引号。
func windowsArg(arg string) string {
	var out strings.Builder
	out.WriteByte('"')
	n := 0
	for _, r := range arg {
		if r == '\\' {
			n++
			continue
		}
		if r == '"' {
			n = 2*n + 1
		}
		out.WriteString(strings.Repeat(`\`, n))
		n = 0
		out.WriteRune(r)
	}
	out.WriteString(strings.Repeat(`\`, 2*n))
	out.WriteByte('"')
	return out.String()
}

func itoa(n int) string { return strconv.Itoa(n) }
