// Package project 是多段素材的工程：数据结构、工程文件的读写、全部文件的统一对齐。
//
// 时间线以第一段画面为 0 秒，走视频的时钟；没有视频时以最早的录音为准。文件内时间 e
// （从文件开头算）与时间线时间 T 的关系：e = (T - zero) * (1 - drift)。
package project

import (
	"cmp"
	"context"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
)

// 音轨和各路视频在工程文件里的名字。
var (
	VideoNames = []string{"video", "video2", "video3", "video4"}
	Mics       = []string{"mic1", "mic2", "mic3", "mic4"}
	Originals  = []string{"original", "original2", "original3", "original4"} // 各路视频自己的声音
	AllTracks  = slices.Concat(Originals[:1], Mics, Originals[1:])
	TrackNames = map[string]string{
		"original": "原声", "original2": "原声2", "original3": "原声3", "original4": "原声4",
		"mic1": "机位1", "mic2": "机位2", "mic3": "机位3", "mic4": "机位4",
	}
)

const (
	Lanes = 4 // 最多几路视频、几个机位
	Black = "black"
	Mix   = "mix"

	Gap      = 0.5  // 秒；短于此的画面空档直接停在上一帧，不插入画面
	overlap  = 0.05 // 秒；同一路的画面重叠超过此值视为位置有误
	Early    = 5.0  // 秒；为了从关键帧接入，前一段最多提前这么久结束，再远就等下一个关键帧
	parallel = 1.0  // 秒；两个文件重叠超过此值，说明来自不同机位
	seamless = 0.02 // 秒；两个录音首尾相距小于此值，说明是录音机自动分段，按无缝衔接处理

	negligibleDrift = 0.001 // 秒；文件全长累计漂移小于此值就不重采样
)

var (
	images      = []string{".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif", ".gif", ".jfif"}
	convertible = []string{"h264", "hevc", "prores", "mjpeg"} // 能编码成与原片相同规格的编码
	// PictureSizes 是没有视频时可选的尺寸，photo 为照片原尺寸。
	PictureSizes = []string{"1920x1080", "3840x2160", "photo"}
)

// IsMic 表示这条音轨是录音，不是原声。
func IsMic(track string) bool { return slices.Contains(Mics, track) }

// IsOriginal 表示这条音轨是视频自己的声音。
func IsOriginal(track string) bool { return slices.Contains(Originals, track) }

// IsImage 按扩展名判断是不是图片。
func IsImage(path string) bool { return slices.Contains(images, media.Ext(path)) }

// Level 是一条音轨的电平设置。
type Level struct {
	Gain, Left, Right float64
	Declip            bool
	Auto              []string // 由程序计算的项："gain"、"balance"
}

// IsDefault 表示没有任何调整。
func (l *Level) IsDefault() bool {
	return l.Gain == 0 && l.Left == 0 && l.Right == 0 && !l.Declip && len(l.Auto) == 0
}

// Picture 是没有视频时的画面：从 Start 起显示，直到下一张。
type Picture struct {
	Start float64
	Image string // Black 或图片路径
}

// Cut 是切换点：从 Start 起用第 Video 路视频，直到下一个切换点。
type Cut struct {
	Start float64
	Video int
}

// Pick 是选段：时间线上 [Start, End)，可以单独导出成一个文件。
type Pick struct {
	Start, End float64
	Name       string
}

// Gain 是混音时一条音轨的 dB 数。
type Gain struct {
	Track string
	DB    float64
}

// Export 是导出设置，由界面的导出页保存；命令行导出时没写的参数用这里的。
type Export struct {
	Audio      string // 空表示没有特意选过，用默认的
	Attach     []string
	Mix        []Gain
	Fill       bool
	Start, End string
	Format     string          // 空表示没有特意选过；wav 表示只要声音
	Fast       bool            // 画面需要编码时速度优先
	Merge      bool            // 有选段时，从第一段开头到最后一段结尾导出成一个文件；否则每段一个
	Video      *compress.Video // nil 表示原样复制
	Sound      *compress.Sound // nil 表示按原声和容器决定
}

func defaultExport() Export {
	e := Export{Fast: true}
	for _, track := range Mics {
		e.Mix = append(e.Mix, Gain{track, 0})
	}
	return e
}

func (e *Export) isDefault() bool {
	d := defaultExport()
	return e.Audio == "" && len(e.Attach) == 0 && slices.Equal(e.Mix, d.Mix) && !e.Fill && e.Start == "" &&
		e.End == "" && e.Format == "" && e.Fast && !e.Merge && e.Video == nil && e.Sound == nil
}

type Project struct {
	Path     string
	Videos   [Lanes][]*Clip
	Mics     [Lanes][]*Clip
	Levels   map[string]*Level // 每条音轨都有
	Gap      string            // 空档的画面：Black 或图片路径
	Gaps     map[int]string    // 单独指定过的空档，编号从 1 开始
	Pictures []Picture
	Cuts     []Cut
	Picks    []Pick // 选段，按时间排列、互不重叠；只有一段时不用它，用导出范围
	Size     string // 成片尺寸，auto 或 Sizes 里的一个
	Export   Export
}

// New 是一个还没有文件的工程。
func New(path string) *Project {
	p := &Project{Path: path, Levels: map[string]*Level{}, Gap: Black, Gaps: map[int]string{},
		Pictures: []Picture{{0, Black}}, Size: "auto", Export: defaultExport()}
	for _, track := range AllTracks {
		p.Levels[track] = &Level{}
	}
	return p
}

// Clone 是互不影响的副本，给后台任务用；探测和测量过的结果仍然共用。
func (p *Project) Clone() *Project {
	q := *p
	for _, group := range []*[Lanes][]*Clip{&q.Videos, &q.Mics} {
		for i, clips := range group {
			group[i] = nil
			for _, c := range clips {
				group[i] = append(group[i], new(*c))
			}
		}
	}
	q.Levels = map[string]*Level{}
	for track, l := range p.Levels {
		q.Levels[track] = &Level{l.Gain, l.Left, l.Right, l.Declip, slices.Clone(l.Auto)}
	}
	q.Gaps, q.Pictures, q.Cuts, q.Picks = maps.Clone(p.Gaps), slices.Clone(p.Pictures), slices.Clone(p.Cuts), slices.Clone(p.Picks)
	q.Export.Attach, q.Export.Mix = slices.Clone(p.Export.Attach), slices.Clone(p.Export.Mix)
	return &q
}

// Folder 是工程所在的文件夹。
func (p *Project) Folder() string { return filepath.Dir(p.Path) }

// VideoClips 是各路视频的全部文件。
func (p *Project) VideoClips() []*Clip { return slices.Concat(p.Videos[:]...) }

// MicClips 是各机位的全部录音。
func (p *Project) MicClips() []*Clip { return slices.Concat(p.Mics[:]...) }

// Files 是全部文件。
func (p *Project) Files() []*Clip { return append(p.VideoClips(), p.MicClips()...) }

// HasVideo 表示有没有视频。
func (p *Project) HasVideo() bool { return len(p.VideoClips()) > 0 }

func (p *Project) onTrack(track string) []*Clip {
	if i := slices.Index(Originals, track); i >= 0 {
		return p.Videos[i]
	}
	return p.Mics[slices.Index(Mics, track)]
}

// byTime 按时间线排序；还没有位置的排在最后。
func byTime(clips []*Clip) []*Clip {
	out := slices.Clone(clips)
	slices.SortStableFunc(out, func(a, b *Clip) int {
		if a.Placed != b.Placed {
			if a.Placed {
				return -1
			}
			return 1
		}
		return cmp.Compare(a.Position, b.Position)
	})
	return out
}

// Clips 是某条音轨的文件，按时间线排序。
func (p *Project) Clips(track string) []*Clip {
	return slices.DeleteFunc(byTime(p.onTrack(track)), func(c *Clip) bool { return !c.HasSound() })
}

// Tracks 是有声音的音轨。
func (p *Project) Tracks() []string {
	return slices.DeleteFunc(slices.Clone(AllTracks), func(t string) bool { return len(p.Clips(t)) == 0 })
}

// Lane 是一路视频：编号从 1 开始，文件按时间排列。
type Lane struct {
	Number int
	Clips  []*Clip
}

// Lanes 是有文件的各路视频。
func (p *Project) Lanes() (lanes []Lane) {
	for i, clips := range p.Videos {
		if len(clips) > 0 {
			lanes = append(lanes, Lane{i + 1, byTime(clips)})
		}
	}
	return lanes
}

// End 是时间线的总长。
func (p *Project) End() float64 {
	end := 0.0
	if p.HasVideo() {
		for i, c := range p.VideoClips() {
			if i == 0 || c.End() > end {
				end = c.End()
			}
		}
		return end
	}
	for i, c := range p.MicClips() {
		if t := c.ToTimeline(c.Media.Duration); i == 0 || t > end {
			end = t
		}
	}
	return end
}

// ---- 增减和移动文件，改完要重新 Check ----

// Add 加入一个文件，先放在第一路，对齐后由 Assign 判断归属。
func (p *Project) Add(ctx context.Context, path string) (*Clip, error) { return p.add(ctx, path, nil) }

func (p *Project) add(ctx context.Context, path string, known []*Clip) (*Clip, error) {
	c := &Clip{File: path, Auto: true}
	if IsImage(path) {
		return nil, media.Errorf("%s 是图片，请在时间线页（命令行用 gap、picture）设置", c.Name())
	}
	for _, other := range p.Files() {
		if resolve(path) == resolve(other.File) {
			return nil, media.Errorf("已经添加过：%s", c.Name())
		}
	}
	if err := openAll(ctx, []*Clip{c}, known); err != nil {
		return nil, err
	}
	switch {
	case c.IsVideo():
		p.Videos[0] = append(p.Videos[0], c)
	case c.HasSound():
		p.Mics[0] = append(p.Mics[0], c)
	default:
		return nil, media.Errorf("没有音视频内容：%s", c.Name())
	}
	return c, nil
}

// Remove 移除一个文件。
func (p *Project) Remove(c *Clip) {
	for _, group := range []*[Lanes][]*Clip{&p.Videos, &p.Mics} {
		for i, clips := range group {
			group[i] = slices.DeleteFunc(slices.Clone(clips), func(x *Clip) bool { return x == c })
		}
	}
}

// Move 手动指定属于第几路视频、第几个机位，从 0 开始；以后不再自动判断。
func (p *Project) Move(c *Clip, index int) {
	p.Remove(c)
	group := &p.Mics
	if c.IsVideo() {
		group = &p.Videos
	}
	group[index] = append(group[index], c)
	c.Auto = false
}

// Find 按文件名（可以不写扩展名）或路径找工程里的文件。
func (p *Project) Find(name string) (*Clip, error) {
	var found []*Clip
	var names []string
	for _, c := range p.Files() {
		names = append(names, c.Name())
		if name == c.Name() || name == stem(c.File) || resolve(c.File) == resolve(name) {
			found = append(found, c)
		}
	}
	switch len(found) {
	case 0:
		return nil, media.Errorf("工程里没有 %s。现有：%s", name, strings.Join(names, lang.T("、")))
	case 1:
		return found[0], nil
	}
	return nil, media.Errorf("有几个文件都叫 %s，请写完整路径", name)
}

// ---- 按保存的设置导出 ----

// Sound 是要导出的声音；没有特意选过，或选过的音轨已经移除，就用默认的。
func (p *Project) Sound() string {
	tracks, chosen := p.Tracks(), p.Export.Audio
	if slices.Contains(tracks, chosen) || chosen == Mix && len(tracks) > 1 {
		return chosen
	}
	for _, t := range slices.Concat(Mics, Originals) {
		if slices.Contains(tracks, t) {
			return t
		}
	}
	return "original"
}

// VideoFormat 默认用 MOV，原样复制时要能装下原片的视频编码。
func (p *Project) VideoFormat() string {
	clips := p.VideoClips()
	if len(clips) == 0 || p.Export.Video != nil {
		return "mov"
	}
	c := clips[0]
	if len(clips) > 1 && !slices.ContainsFunc(clips, func(c *Clip) bool { return !c.Placed }) {
		c = p.Reference()
	}
	if !media.HoldsVideo(".mov", c.Media.Video().CodecName) {
		return "mkv"
	}
	return "mov"
}

// SoundOnly 表示只导出声音。
func (p *Project) SoundOnly() bool {
	return p.Export.Format == "wav" || p.Export.Format == "" && !p.HasVideo()
}

// Format 是导出格式；wav 表示只要声音。
func (p *Project) Format() string {
	if p.SoundOnly() {
		return "wav"
	}
	if p.Export.Format != "" {
		return p.Export.Format
	}
	return p.VideoFormat()
}

// FollowOutput 按输出文件的扩展名改格式；aac 是换成 .m4a 时用的设置，nil 为默认。
func (p *Project) FollowOutput(output string, aac *compress.Sound) {
	ext := strings.TrimPrefix(media.Ext(output), ".")
	if ext != "wav" && ext != "m4a" && ext != "flac" {
		p.Export.Format = ext
		return
	}
	p.Export.Format = "wav"
	if ext == p.Extension() {
		return
	}
	if ext == "wav" {
		p.Export.Sound = nil
		return
	}
	sound := compress.DefaultSound()
	if ext == "flac" {
		sound.Codec = "flac"
	} else if aac != nil {
		sound = *aac
		sound.Codec = "aac"
	}
	p.Export.Sound = &sound
}

// CutOnly 表示只有一段视频、没有录音也没调过电平：可以原样复制声音。
func (p *Project) CutOnly() bool {
	return len(p.VideoClips()) == 1 && len(p.MicClips()) == 0 &&
		!slices.ContainsFunc(Originals, func(t string) bool { return !p.Levels[t].IsDefault() })
}

// Extension 是成片的扩展名，不带点。
func (p *Project) Extension() string {
	if p.SoundOnly() && p.Export.Sound != nil {
		switch p.Export.Sound.Codec {
		case "aac", "alac":
			return "m4a"
		case "flac":
			return "flac"
		}
	}
	return p.Format()
}

// DefaultOutput 放在工程旁边，用主视频第一段的文件名；没有视频时用文件名排第一的录音。
func (p *Project) DefaultOutput() string {
	var first *Clip
	if lanes := p.Lanes(); len(lanes) > 0 {
		first = lanes[0].Clips[0]
	} else {
		first = slices.MinFunc(p.MicClips(), func(a, b *Clip) int { return cmp.Compare(a.Name(), b.Name()) })
	}
	name := stem(resolve(first.File))
	if own := stem(p.Path); strings.HasPrefix(own, name) { // 同名的素材，工程叫“名字 2”，成片也要分开
		name = own
	}
	suffix := "_synced"
	if p.CutOnly() && !p.SoundOnly() && p.Export.Video == nil && p.Export.Sound == nil {
		suffix = "_cut"
	}
	return filepath.Join(filepath.Dir(resolve(p.Path)), name+suffix+"."+p.Extension())
}

// Check 确认工程可以用来渲染，并把时间线 0 秒对到第一段画面。
func (p *Project) Check() error {
	var missing []string
	for _, c := range p.Files() {
		if !c.Placed {
			missing = append(missing, c.Name())
		}
	}
	if len(missing) > 0 {
		return media.Errorf("这些文件还没有位置：%s。请先填写位置（命令行用 bootleg clip 工程 文件 --position 时间）",
			strings.Join(missing, lang.T("、")))
	}
	base := p.VideoClips()
	if len(base) == 0 {
		base = p.MicClips()
	}
	if shift := byTime(base)[0].Position; shift != 0 {
		for _, c := range p.Files() {
			c.Position -= shift
		}
		for i := range p.Cuts {
			p.Cuts[i].Start -= shift
		}
		for i := range p.Picks {
			p.Picks[i].Start, p.Picks[i].End = p.Picks[i].Start-shift, p.Picks[i].End-shift
		}
	}
	for _, lane := range p.Lanes() {
		for i, b := range lane.Clips[1:] {
			a := lane.Clips[i]
			if over := a.End() - b.Position; over > overlap {
				return media.Errorf("%s 与 %s 的画面重叠了 %.3f 秒，请检查 position；如果是两台相机同时拍的，请放到不同的视频轨",
					a.Name(), b.Name(), over)
			}
		}
	}
	if p.HasVideo() && len(p.Converted()) > 0 && !slices.Contains(convertible, p.Reference().Media.Video().CodecName) {
		return media.Errorf("各段视频规格不同，又都不是能转换的编码（H.264、H.265、ProRes、MJPEG）")
	}
	p.tidyPicks()
	return nil
}

// Format 是素材里的一种画面规格。
type Format struct {
	Name  string
	Clip  *Clip   // 代表片段
	Total float64 // 总时长
}

// Formats 是素材里的画面规格，在主视频里总时长最长的在前。
func (p *Project) Formats() []Format {
	segments := byTime(p.VideoClips())
	if usable := slices.DeleteFunc(slices.Clone(segments), func(c *Clip) bool {
		return !slices.Contains(convertible, c.Media.Video().CodecName)
	}); len(usable) > 0 {
		segments = usable
	}
	var looks []Look
	groups, sizes := map[Look][]*Clip{}, map[string]int{}
	for _, c := range segments {
		look := c.Look()
		if groups[look] == nil {
			looks = append(looks, look)
			sizes[look.size()]++
		}
		groups[look] = append(groups[look], c)
	}
	total := func(clips []*Clip, same func(*Clip) bool) (sum float64) {
		for _, c := range clips {
			if same(c) {
				sum += c.Last - c.First
			}
		}
		return sum
	}
	var out []Format
	for _, look := range looks {
		clips, name := groups[look], look.size()
		if sizes[name] > 1 {
			name = fmt.Sprintf("%s %s %s", name, look.Codec, look.PixelFormat)
		}
		var best *Clip
		longest := 0.0
		for _, c := range clips {
			if t := total(clips, func(x *Clip) bool { return x.format() == c.format() }); best == nil || t > longest {
				best, longest = c, t
			}
		}
		out = append(out, Format{name, best, total(clips, func(*Clip) bool { return true })})
	}
	main := p.Lanes()[0].Clips
	used := func(f Format) float64 {
		return total(main, func(c *Clip) bool { return c.Look() == f.Clip.Look() })
	}
	slices.SortStableFunc(out, func(a, b Format) int {
		return cmp.Or(cmp.Compare(used(b), used(a)), cmp.Compare(b.Total, a.Total))
	})
	return out
}

// Sizes 是成片可选的尺寸，第一个是默认的。
func (p *Project) Sizes() (sizes []string) {
	if !p.HasVideo() {
		return PictureSizes
	}
	for _, f := range p.Formats() {
		sizes = append(sizes, f.Name)
	}
	return sizes
}

// ChosenSize 在素材变了、选过的尺寸不再存在时，回到默认。
func (p *Project) ChosenSize() string {
	sizes := p.Sizes()
	if slices.Contains(sizes, p.Size) {
		return p.Size
	}
	return sizes[0]
}

// Reference 是成片的画面规格的来源：选定的规格，默认是主视频里总时长最长的。
func (p *Project) Reference() *Clip {
	formats := p.Formats()
	for _, f := range formats {
		if f.Name == p.Size {
			return f.Clip
		}
	}
	return formats[0].Clip
}

// Converted 是画面规格与 Reference 不同、导出时必须重新编码的片段。
func (p *Project) Converted() []*Clip {
	look := p.Reference().Look()
	return slices.DeleteFunc(byTime(p.VideoClips()), func(c *Clip) bool { return c.Look() == look })
}

func stem(path string) string {
	name := filepath.Base(path)
	return strings.TrimSuffix(name, filepath.Ext(name))
}

// resolve 是去掉链接的绝对路径；文件不存在时只解析它的文件夹。
func resolve(path string) string {
	path, _ = filepath.Abs(path)
	if real, err := filepath.EvalSymlinks(path); err == nil {
		return real
	}
	if real, err := filepath.EvalSymlinks(filepath.Dir(path)); err == nil {
		return filepath.Join(real, filepath.Base(path))
	}
	return path
}

// Resolve 是去掉链接的绝对路径。
func Resolve(path string) string { return resolve(path) }

func isFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}
