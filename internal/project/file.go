package project

import (
	"bytes"
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"

	"github.com/BurntSushi/toml"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
)

func quote(value string) string {
	var out bytes.Buffer
	e := json.NewEncoder(&out)
	e.SetEscapeHTML(false)
	e.Encode(value) // 字符串的写法与 TOML 相同
	return strings.TrimSpace(out.String())
}

func quoteAll(values []string) string {
	quoted := make([]string, len(values))
	for i, v := range values {
		quoted[i] = quote(v)
	}
	return "[" + strings.Join(quoted, ", ") + "]"
}

func decimal(x float64) string { return number.Float(number.Round(x, 6)) }

// join 接上文件夹，不改动原来的写法。
func join(folder, path string) string {
	if filepath.IsAbs(path) || folder == "." {
		return path
	}
	if filepath.Separator == '\\' {
		return filepath.Join(folder, path)
	}
	return strings.TrimSuffix(folder, "/") + "/" + path
}

// relative 让工程文件夹里的素材存相对路径，整个文件夹可以一起搬走。
func (p *Project) relative(path string) string {
	base, path := resolve(p.Folder()), resolve(path)
	if rest, err := filepath.Rel(base, path); err == nil && filepath.IsLocal(rest) && rest != "." {
		return rest
	}
	return path
}

// Text 是工程文件的内容。
func (p *Project) Text() string {
	var out strings.Builder
	line := func(format string, args ...any) { fmt.Fprintln(&out, lang.F(format, args...)) }
	line("# handy_bootleg 工程文件，可以手动修改；用 bootleg 命令调整后会重写，自己加的注释不会保留")
	line("# position：在时间线上的位置（秒）。视频指第一帧画面，录音指文件开头")
	if p.Size != "auto" {
		line("\nsize = %s  # 成片尺寸；删掉这行恢复默认", quote(p.Size))
	}
	for i, name := range slices.Concat(VideoNames, Mics) {
		for _, c := range slices.Concat(p.Videos[:], p.Mics[:])[i] {
			line("\n[[%s]]\nfile = %s", name, quote(p.relative(c.File)))
			if c.Placed {
				line("position = %.6f", c.Position)
			} else {
				line("# position = 0.0  # 自动对齐失败，请手动填写并去掉开头的 #")
			}
			if c.Drift != 0 {
				line("drift_ppm = %.4f", c.Drift*1e6)
			}
			if c.Match != "" {
				line("match = %s", quote(c.Match))
			}
			if c.Inverted {
				line("inverted = true  # 声音极性与相机相反")
			}
			if c.MixedPhase {
				line("mixed_phase = true  # 与相机只有部分频段反相，不适合混音")
			}
			if c.Auto {
				line("auto_mic = true")
			}
		}
	}
	if len(p.Cuts) > 0 {
		line("\n# 画面切换：从 start（秒）起用第几路视频，直到下一个切换点")
		for _, c := range p.Cuts {
			line("[[cut]]\nstart = %.6f\nvideo = %d", c.Start, c.Video)
		}
	}
	if len(p.Picks) > 0 {
		line("\n# 选段：start 到 end（秒），各自导出成一个文件")
		for _, k := range p.Picks {
			line("[[pick]]\nstart = %.6f\nend = %.6f\nname = %s", k.Start, k.End, quote(k.Name))
		}
	}
	for _, track := range AllTracks {
		if l := p.Levels[track]; !l.IsDefault() {
			line("\n[levels.%s]\ngain = %s\nleft = %s\nright = %s\ndeclip = %t\nauto = %s", track,
				decimal(l.Gain), decimal(l.Left), decimal(l.Right), l.Declip, quoteAll(l.Auto))
		}
	}
	line("\n# 画面空档：black 为黑场，也可以写图片路径；用编号单独指定某个空档\n[gaps]\ndefault = %s", quote(p.Gap))
	for _, n := range slices.Sorted(maps.Keys(p.Gaps)) {
		line("%d = %s", n, quote(p.Gaps[n]))
	}
	if !slices.Equal(p.Pictures, []Picture{{0, Black}}) {
		line("\n# 没有视频时的画面：从 start（秒）起显示，直到下一张")
		for _, x := range p.Pictures {
			line("[[picture]]\nstart = %s\nimage = %s", decimal(x.Start), quote(x.Image))
		}
	}
	if e := &p.Export; !e.isDefault() {
		var mix []string
		for _, g := range e.Mix {
			mix = append(mix, g.Track+" = "+decimal(g.DB))
		}
		video, sound := "", ""
		if v := e.Video; v != nil {
			rate := quote(v.Rate)
			if v.Rate == "" {
				rate = decimal(v.Mbps)
			}
			video = fmt.Sprintf("codec = %s, rate = %s, height = %d, depth = %s, half = %t, software = %t",
				quote(v.Codec), rate, v.Height, quote(v.Depth), v.Half, v.Software)
		}
		if s := e.Sound; s != nil {
			sound = fmt.Sprintf("codec = %s, kbps = %d, depth = %d, rate = %d", quote(s.Codec), s.KBPS, s.Depth, s.Rate)
		}
		line("\n# 界面导出页的设置\n[export]\naudio = %s\nattach = %s\nmix = { %s }\nfill = %t\nstart = %s\nend = %s\n"+
			"format = %s\nfast = %t\nmerge = %t\nvideo = { %s }\nsound = { %s }", quote(e.Audio), quoteAll(e.Attach),
			strings.Join(mix, ", "), e.Fill, quote(e.Start), quote(e.End), quote(e.Format), e.Fast, e.Merge, video, sound)
	}
	return out.String()
}

// Save 写完才换上去，中途断电也不会留下半个工程文件。
func (p *Project) Save() error {
	temp := p.Path + ".tmp"
	if err := os.WriteFile(temp, []byte(p.Text()), 0o644); err != nil {
		return media.Errorf("无法保存 %s：%v", p.Path, err)
	}
	return os.Rename(temp, p.Path)
}

// 工程文件的结构。
type (
	fileClip struct {
		File       *string
		Position   *float64
		DriftPPM   float64 `toml:"drift_ppm"`
		Match      string
		Inverted   bool
		MixedPhase bool `toml:"mixed_phase"`
		AutoMic    bool `toml:"auto_mic"`
	}
	fileExport struct {
		Audio, Start, End, Format string
		Attach                    []string
		Mix                       map[string]float64
		Fill                      bool
		Fast                      *bool
		Merge                     bool
		Video                     *struct {
			Codec          *string
			Rate           any
			Height         int
			Depth          string
			Half, Software bool
		}
		Sound *struct {
			Codec             *string
			KBPS, Depth, Rate *int
		}
	}
	fileProject struct {
		Size                   *string
		Video, Video2          []fileClip
		Video3, Video4         []fileClip
		Mic1, Mic2, Mic3, Mic4 []fileClip
		Cut                    []struct {
			Start *float64
			Video int
		}
		Pick []struct {
			Start, End *float64
			Name       string
		}
		Levels  map[string]*Level
		Gaps    map[string]string
		Picture []struct {
			Start *float64
			Image string
		}
		Export *fileExport
	}
)

// Load 打开工程，并探测里面的全部文件。
func Load(ctx context.Context, path string) (*Project, error) {
	raw, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, media.Errorf("工程文件不存在：%s", path)
	} else if err != nil {
		return nil, media.Errorf("无法读取工程文件 %s：%v", path, err)
	}
	return Parse(ctx, path, string(raw), nil)
}

// Parse 用工程文件的内容 text 打开工程；known 里已经探测过的文件不再重复探测。
func Parse(ctx context.Context, path, text string, known []*Clip) (*Project, error) {
	p, err := parse(path, text)
	if err != nil {
		return nil, media.Errorf("无法读取工程文件 %s：%v", path, err)
	}
	files := p.Files()
	if len(files) == 0 {
		return nil, media.Errorf("工程文件 %s 没有素材", path)
	}
	return p, openAll(ctx, files, known)
}

// Lists 表示工程文件里有没有这个素材；不探测，读不了时返回错误。
func Lists(path, footage string) (bool, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return false, err
	}
	p, err := parse(path, string(raw))
	if err != nil {
		return false, err
	}
	return slices.ContainsFunc(p.Files(), func(c *Clip) bool { return resolve(c.File) == resolve(footage) }), nil
}

// openAll 同时探测几个文件，返回排在最前面的错误。
func openAll(ctx context.Context, clips, known []*Clip) error {
	failed := make([]error, len(clips))
	var group sync.WaitGroup
	slots := make(chan struct{}, 8)
	for i, c := range clips {
		if k := slices.IndexFunc(known, func(x *Clip) bool { return x.File == c.File }); k >= 0 {
			c.Media, c.First, c.Last, c.keyframes = known[k].Media, known[k].First, known[k].Last, known[k].keyframes
			continue
		}
		group.Go(func() {
			slots <- struct{}{}
			defer func() { <-slots }()
			failed[i] = c.open(ctx)
		})
	}
	group.Wait()
	for _, err := range failed {
		if err != nil {
			return err
		}
	}
	return nil
}

func parse(path, text string) (*Project, error) {
	var f fileProject
	meta, err := toml.Decode(text, &f)
	if err != nil {
		return nil, err
	}
	for _, key := range meta.Undecoded() { // 设置里拼错的名字要说出来，不能当作没写
		if key[0] == "levels" || key[0] == "export" {
			return nil, fmt.Errorf(lang.T("%s 不是有效的设置"), key)
		}
	}
	for _, key := range [][]string{{"levels"}, {"gaps"}, {"export", "mix"}} { // 这几处写成别的类型时，toml 库不报错
		if kind := meta.Type(key...); kind != "" && kind != "Hash" {
			return nil, fmt.Errorf(lang.T("%s 应当是一组设置"), strings.Join(key, "."))
		}
	}
	p := New(path)
	if f.Size != nil {
		p.Size = *f.Size
	}
	for i, clips := range [][]fileClip{f.Video, f.Video2, f.Video3, f.Video4, f.Mic1, f.Mic2, f.Mic3, f.Mic4} {
		group := &p.Videos
		if i >= Lanes {
			group = &p.Mics
		}
		for _, c := range clips {
			if c.File == nil {
				return nil, lang.Error("有素材没有写 file")
			}
			clip := &Clip{File: join(p.Folder(), *c.File), Drift: c.DriftPPM / 1e6, Match: c.Match,
				Inverted: c.Inverted, MixedPhase: c.MixedPhase, Auto: c.AutoMic}
			if c.Position != nil {
				clip.Position, clip.Placed = *c.Position, true
			}
			group[i%Lanes] = append(group[i%Lanes], clip)
		}
	}
	for track, level := range f.Levels {
		if !slices.Contains(AllTracks, track) {
			return nil, fmt.Errorf(lang.T("levels 中有未知音轨 %s"), track)
		}
		p.Levels[track] = level
	}
	for name, image := range f.Gaps {
		if name == "default" {
			p.Gap = image
		} else if n, err := strconv.Atoi(name); err == nil {
			p.Gaps[n] = image
		} else {
			return nil, fmt.Errorf(lang.T("gaps 中的 %s 不是空档编号"), name)
		}
	}
	for i, x := range f.Picture {
		if x.Start == nil {
			return nil, lang.Error("[[picture]] 没有写 start")
		}
		if i == 0 {
			p.Pictures = nil
		}
		p.Pictures = append(p.Pictures, Picture{*x.Start, cmp.Or(x.Image, Black)})
	}
	for _, c := range f.Cut {
		if c.Start == nil || c.Video < 1 || c.Video > Lanes {
			return nil, lang.Error("[[cut]] 的 video 只能是 1 到 4")
		}
		p.Cuts = append(p.Cuts, Cut{*c.Start, c.Video})
	}
	slices.SortStableFunc(p.Cuts, func(a, b Cut) int { return cmp.Compare(a.Start, b.Start) })
	for _, k := range f.Pick {
		if k.Start == nil || k.End == nil {
			return nil, lang.Error("[[pick]] 的 end 须晚于 start，各段不能重叠")
		}
		p.Picks = append(p.Picks, Pick{*k.Start, *k.End, k.Name})
	}
	sortPicks(p.Picks)
	if err := checkPicks(p.Picks); err != nil {
		return nil, err
	}
	if f.Export != nil {
		return p, f.Export.apply(&p.Export, meta)
	}
	return p, nil
}

func (f *fileExport) apply(e *Export, meta toml.MetaData) error {
	e.Audio, e.Attach, e.Fill, e.Start, e.End, e.Format = f.Audio, f.Attach, f.Fill, f.Start, f.End, f.Format
	e.Merge = f.Merge
	if f.Fast != nil {
		e.Fast = *f.Fast
	}
	if meta.IsDefined("export", "mix") {
		e.Mix = nil
		for _, key := range meta.Keys() { // 按文件里的顺序；混音的采样率以第一条为准
			if len(key) == 3 && key[0] == "export" && key[1] == "mix" {
				e.Mix = append(e.Mix, Gain{key[2], f.Mix[key[2]]})
			}
		}
	}
	tracks := slices.Clone(e.Attach)
	for _, g := range e.Mix {
		tracks = append(tracks, g.Track)
	}
	if e.Audio != "" && e.Audio != Mix {
		tracks = append(tracks, e.Audio)
	}
	if !slices.Contains([]string{"", "mkv", "mp4", "mov", "wav"}, e.Format) ||
		slices.ContainsFunc(tracks, func(t string) bool { return !slices.Contains(AllTracks, t) }) {
		return lang.Error("[export] 的内容无效")
	}
	if v := f.Video; v != nil && isFilled(meta, "video") {
		video := compress.DefaultVideo()
		video.Codec, video.Height = or(v.Codec, video.Codec), v.Height
		video.Depth, video.Half, video.Software = v.Depth, v.Half, v.Software
		switch rate := v.Rate.(type) {
		case nil:
		case string:
			video.Rate = rate
		case float64:
			video.Rate, video.Mbps = "", rate
		case int64:
			video.Rate, video.Mbps = "", float64(rate)
		default:
			return lang.Error("[export] 的内容无效")
		}
		if err := video.Check(); err != nil {
			return err
		}
		e.Video = &video
	}
	if s := f.Sound; s != nil && isFilled(meta, "sound") {
		sound := compress.DefaultSound()
		sound = compress.Sound{Codec: or(s.Codec, sound.Codec), KBPS: or(s.KBPS, sound.KBPS),
			Depth: or(s.Depth, sound.Depth), Rate: or(s.Rate, sound.Rate)}
		if err := sound.Check(); err != nil {
			return err
		}
		e.Sound = &sound
	}
	return nil
}

// isFilled 表示 [export] 里的这一项写了内容；空的 {} 等于没有选。
func isFilled(meta toml.MetaData, name string) bool {
	return slices.ContainsFunc(meta.Keys(), func(k toml.Key) bool {
		return len(k) == 3 && k[0] == "export" && k[1] == name
	})
}

func or[T any](value *T, otherwise T) T {
	if value == nil {
		return otherwise
	}
	return *value
}
