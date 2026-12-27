package render

import (
	"cmp"
	"context"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/mp4"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
)

const fillSeconds = 10 // 空档画面只编码这么长，更长的空档重复使用

// fillEncoders 用来编码空档的画面。
var fillEncoders = map[string][]string{
	"h264":   {"libx264", "-preset", "veryfast", "-bf", "0"},
	"hevc":   {"libx265", "-preset", "ultrafast", "-x265-params", "bframes=0:open-gop=0:log-level=none"},
	"prores": {"prores_ks"},
	"mjpeg":  {"mjpeg", "-q:v", "3"},
}

// convertEncoders 用来转换真实画面，画质优先。
var convertEncoders = map[string][]string{
	"h264":   {"libx264", "-preset", "fast", "-crf", "16", "-bf", "0"},
	"hevc":   {"libx265", "-preset", "veryfast", "-crf", "16", "-x265-params", "bframes=0:open-gop=0:log-level=none"},
	"prores": {"prores_ks"},
	"mjpeg":  {"mjpeg", "-q:v", "2"},
}

// entry 是拼接列表里的一个文件：它的 0 秒在时间线上的位置。
type entry struct {
	zero float64
	path string
}

const errNoPicture = lang.Error("这个时间范围里没有画面")

func name(picture string) string {
	if picture == "" {
		return lang.T("黑场")
	}
	return filepath.Base(picture)
}

func exists(path string) bool { _, err := os.Stat(path); return err == nil }

func isFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular()
}

// compressed 重编码：把 [start, stop) 的每一段画面、空档都编码成成片的规格。
func (j *job) compressed(video *compress.Video, start, stop float64) (entries []entry, err error) {
	type part struct {
		start, end float64
		clip       *project.Clip
		picture    string
	}
	var parts []part
	scenes, err := j.p.Scenes(j.ctx)
	if err != nil {
		return nil, err
	}
	for _, s := range scenes {
		parts = append(parts, part{max(s.Start, start), min(s.End, stop), s.Clip, ""})
	}
	visuals, err := j.p.Visuals(j.ctx)
	if err != nil {
		return nil, err
	}
	for _, v := range visuals {
		parts = append(parts, part{max(v.Start, start), min(v.End, stop), nil, v.Picture})
	}
	parts = slices.DeleteFunc(parts, func(x part) bool { return x.end-x.start <= 0.001 })
	slices.SortStableFunc(parts, func(a, b part) int { return cmp.Compare(a.start, b.start) })
	s := j.reference.Video()
	encoder, fps := video.Encoder(s, j.Fast), s.FrameRate()
	j.logf("重编码  画面 %s %dx%d，约 %s Mbps", s.CodecName, s.Width, s.Height, number.Short(video.Bandwidth(s)))
	for i, x := range parts {
		// 在同一条时间线上取整，避免逐段舍入积累误差。
		first, last := number.Int((x.start-start)*fps), number.Int((x.end-start)*fps)
		frames := last - first
		if frames <= 0 {
			continue
		}
		zero := start + float64(first)/fps
		step, path := lang.F("压缩 %d/%d", i+1, len(parts)), filepath.Join(j.tmp, fmt.Sprintf("part%d.mp4", i+1))
		if x.clip != nil {
			err := j.convert(x.clip, x.start-x.clip.Zero(), float64(frames)/fps, path, encoder, step+" "+x.clip.Name())
			if err != nil {
				return nil, err
			}
			entries = append(entries, entry{zero, path})
			continue
		}
		if x.picture != "" && !isFile(x.picture) {
			return nil, media.Errorf("找不到空档图片：%s", x.picture)
		}
		j.logf("空档    %s 起（%.1f 秒）：%s", Clock(x.start), x.end-x.start, name(x.picture))
		size := number.Int(fillSeconds * fps)
		for offset := 0; offset < frames; offset += size {
			count := min(size, frames-offset)
			path := filepath.Join(j.tmp, fmt.Sprintf("part%d-%d.mp4", i+1, count))
			if !exists(path) {
				if err := j.fill(x.picture, count, path, lang.F("%s 空档", step), 2, encoder); err != nil {
					return nil, err
				}
			}
			entries = append(entries, entry{zero + float64(offset)/fps, path})
		}
	}
	if len(entries) == 0 {
		return nil, errNoPicture
	}
	return entries, nil
}

// copied 原样拼接：返回拼接列表、实际起点、是否从中间切入。
//
// H.265 各处解码参数可能不同，fills 列出与成片规格的来源不同的部分。
func (j *job) copied(start, stop float64) (entries []entry, fills []mp4.Fill, begin float64, trimmed bool, err error) {
	fail := func(err error) ([]entry, []mp4.Fill, float64, bool, error) { return nil, nil, 0, false, err }
	reference := j.p.Reference()
	standard := reference.Media.Video()
	suffix := filepath.Ext(reference.File)
	scenes, err := j.p.Scenes(j.ctx)
	if err != nil {
		return fail(err)
	}
	type part struct { // H.265 用：entries 里的编号、开始、结束、解码参数
		index      int
		start, end float64
		parameters string
		converted  bool
	}
	var parts []part
	begin = math.NaN() // 还没有画面
	gaps, previous, odd := 0, math.NaN(), j.p.Converted()
	for n, scene := range scenes {
		clip, first, last := scene.Clip, scene.Start, scene.End
		if first-previous >= project.Gap {
			gaps++
			a, b := max(previous, start), min(first, stop)
			if b > a && math.IsNaN(begin) && !slices.Contains([]string{"h264", "prores", "mjpeg"}, standard.CodecName) {
				j.Log(lang.T("注意    起点落在画面空档里，这种编码只能从下一段画面开始"))
			} else if b > a {
				more, description, err := j.gap(gaps, a, b)
				if err != nil {
					return fail(err)
				}
				if len(more) > 0 {
					entries = append(entries, more...)
					fills = append(fills, mp4.Fill{Start: a, End: b, Source: description})
					if math.IsNaN(begin) {
						begin = a
					}
				}
			}
		}
		previous = last
		if last <= start || first >= stop {
			continue
		}
		a, b := max(first, start), min(last, stop)
		own := filepath.Join(j.tmp, fmt.Sprintf("clip%d%s", n, suffix))
		if slices.Contains(odd, clip) {
			j.logf("转换    %s：%s（%s）", clip.Name(), Difference(clip, reference), Clock(b-a))
			err := j.convert(clip, a-clip.Zero(), b-a, own, convertEncoder(standard, j.Fast), lang.F("转换 %s", clip.Name()))
			if err != nil {
				return fail(err)
			}
			if math.IsNaN(begin) {
				begin = a
			}
			parts = append(parts, part{len(entries), a, b, "", true})
			entries = append(entries, entry{a, own})
			continue
		}
		parameters := clip.Media.Video().ExtradataHash
		if !scene.Whole() {
			// 只用到文件的一部分：先把这部分画面原样取出来，拼接时才不会带进多余的画面
			head := clip.First
			if first > clip.Position {
				head = clip.ToFile(first)
			}
			tail := head
			if math.IsNaN(begin) && start > first {
				key, err := clip.Media.KeyframeBefore(j.ctx, head+start-first)
				if err != nil {
					return fail(err)
				}
				head = max(head, key)
				j.logf("起点    %.3f 秒（指定 %.3f 秒，已退到前一个关键帧）", first+head-tail, start)
			}
			first, tail = first+head-tail, tail+b-first
			if b >= last {
				err = j.extract(clip, standard, head, tail, own)
			} else { // 成片到此为止时多取一点，由最后的合成来截断
				err = j.extract(clip, standard, head, tail+1, own)
			}
			if err != nil {
				return fail(err)
			}
			if math.IsNaN(begin) {
				begin = first
			}
			parts = append(parts, part{len(entries), first, b, parameters, false})
			entries = append(entries, entry{first, own})
			continue
		}
		if math.IsNaN(begin) {
			begin = first
			if start > first {
				key, err := clip.Media.KeyframeBefore(j.ctx, start-clip.Zero())
				if err != nil {
					return fail(err)
				}
				if key > clip.First+media.SeekMargin {
					begin, trimmed = clip.Zero()+key, true
				}
				j.logf("起点    %.3f 秒（指定 %.3f 秒，已退到前一个关键帧）", begin, start)
			}
		}
		parts = append(parts, part{len(entries), a, b, parameters, false})
		if clip.Media.Video().TimeBase == standard.TimeBase {
			entries = append(entries, entry{clip.Zero(), project.Resolve(clip.File)})
		} else {
			if err := j.rewrap(clip.File, standard, own, b-first, false); err != nil {
				return fail(err)
			}
			entries = append(entries, entry{first, own})
		}
	}
	if math.IsNaN(begin) || len(entries) == 0 {
		return fail(errNoPicture)
	}
	if standard.CodecName == "hevc" {
		// 列表开头的参数总是 reference 的；与它不同的，每个关键帧要自带参数
		others := slices.DeleteFunc(slices.Clone(parts), func(x part) bool {
			return !x.converted && x.parameters == standard.ExtradataHash
		})
		// MKV 只能存一份参数，封装时会给每个关键帧都补上；原片的画面跨关键帧引用时会因此解错，
		// 只好让所有片段都自带参数，不再补
		every := media.Ext(j.Output) == ".mkv" && slices.ContainsFunc(others, func(x part) bool { return x.parameters != "" })
		if every {
			others = parts
		}
		for _, x := range others {
			at := &entries[x.index]
			path := filepath.Join(j.tmp, fmt.Sprintf("own%d%s", x.index, suffix))
			description := filepath.Join(j.tmp, fmt.Sprintf("own%d.desc.mp4", x.index))
			if err := j.rewrap(at.path, standard, path, x.end-x.start, true); err != nil {
				return fail(err)
			}
			if err := j.quick(lang.F("无法读取 %s 的编码参数", at.path), "-i", at.path, "-map", "0:V:0", "-c", "copy",
				"-tag:v", "hvc1", "-frames:v", "1", "-y", description); err != nil {
				return fail(err)
			}
			if filepath.Dir(at.path) == j.tmp {
				os.Remove(at.path)
			}
			// 重新封装后只剩画面，文件 0 秒就是第一帧
			for _, c := range j.p.VideoClips() {
				if project.Resolve(c.File) == at.path {
					at.zero = c.Position
					break
				}
			}
			at.path = path
			fills = append(fills, mp4.Fill{Start: x.start, End: x.end, Source: description})
		}
		if every {
			fills = nil
		}
	}
	slices.SortStableFunc(fills, func(a, b mp4.Fill) int { return cmp.Compare(a.Start, b.Start) })
	return entries, fills, begin, trimmed, nil
}

// Difference 是一段视频与成片规格的差别，给人看。
func Difference(clip, reference *project.Clip) string {
	parts := func(c *project.Clip) [5]string {
		s, l := c.Media.Video(), c.Look()
		size := fmt.Sprintf("%dx%d", s.Width, s.Height)
		if l.Rotation == 90 || l.Rotation == 270 {
			size = lang.F("%dx%d 竖拍", s.Height, s.Width)
		}
		return [5]string{s.CodecName, size, s.PixelFormat, lang.F("旋转 %d°", l.Rotation), l.PixelAspect}
	}
	a, b := parts(clip), parts(reference)
	var from, to []string
	for i := range a {
		if a[i] != b[i] {
			from, to = append(from, a[i]), append(to, b[i])
		}
	}
	if i := slices.Index(from, a[3]); a[1] != b[1] && i >= 0 { // 尺寸已经说明了方向
		from, to = slices.Delete(from, i, i+1), slices.Delete(to, i, i+1)
	}
	return strings.Join(from, " ") + " → " + strings.Join(to, " ")
}

// rewrap 只取画面，原样重新封装成原片的时间基；parameters 为真时让每个关键帧自带解码参数。
func (j *job) rewrap(source string, s *media.Stream, output string, duration float64, parameters bool) error {
	cmd := []string{"ffmpeg", "-v", "error", "-i", source, "-map", "0:V:0", "-c", "copy"}
	if parameters {
		cmd = append(cmd, "-bsf:v", "hevc_mp4toannexb")
		if ext := media.Ext(output); ext == ".mp4" || ext == ".mov" {
			cmd = append(cmd, "-tag:v", "hev1")
		}
	}
	return j.run(append(cmd, timescale(s, output)...), output, duration, lang.F("重新封装 %s", filepath.Base(source)))
}

// extract 原样取出 [start, end)（文件内时间，start 是关键帧）的画面，第一帧的时间为 0。
func (j *job) extract(clip *project.Clip, s *media.Stream, start, end float64, output string) error {
	if j.DryRun {
		return nil
	}
	clean, err := clip.Media.CleanEnd(j.ctx, end)
	if err != nil {
		return err
	}
	offset := clip.Media.StartTime
	num, den, _ := strings.Cut(clip.Media.Video().TimeBase, "/")
	a, _ := strconv.ParseFloat(num, 64)
	b, _ := strconv.ParseFloat(den, 64)
	// 关键帧之后可能还有属于前一组的画面，结尾可能有还没轮到显示的画面，都不能带进来
	low, high, zero := start+offset-0.0005, clean+offset-0.0005, number.Int((start+offset)*b/a)
	lead := max(0, start-1)
	return j.run(append([]string{"ffmpeg", "-v", "error", "-copyts", "-ss", number.Fixed(lead, 6), "-t", number.Fixed(end-lead+1, 6),
		"-i", clip.File, "-map", "0:V:0", "-c", "copy",
		"-bsf:v", fmt.Sprintf("noise=drop='lt(pts*tb\\,%.6f)+gte(pts*tb\\,%.6f)',setts=pts=PTS-%d:dts=DTS-%d", low, high, zero, zero)},
		timescale(s, output)...), output, end-start, lang.F("取出 %s", clip.Name()))
}

// convert 把一段视频的 [start, start + duration)（文件内时间）转换成成片的规格。
func (j *job) convert(clip *project.Clip, start, duration float64, output string, encoder []string, step string) error {
	if j.DryRun {
		return nil
	}
	s := j.reference.Video()
	color, here, there := "", clip.Media.Video().ColorTransfer, s.ColorTransfer
	hdr := func(transfer string) bool { return transfer == "arib-std-b67" || transfer == "smpte2084" }
	if here != there && (hdr(here) || hdr(there)) { // HDR 与普通画面混用
		color = ":out_transfer=" + cmp.Or(there, "bt709") + ":out_primaries=" + cmp.Or(s.ColorPrimaries, "bt709")
	}
	// TS 等文件跳转可能落在后面的关键帧，所以从前一个关键帧之前开始解码，再裁到准确的起点
	key, err := clip.Media.KeyframeBefore(j.ctx, start)
	if err != nil {
		return err
	}
	lead := start - max(0, key-1)
	var source []string
	direct := strings.Contains(encoder[0], "videotoolbox") && samePicture(clip.Media.Video(), s)
	if strings.Contains(encoder[0], "videotoolbox") {
		source = append(source, "-hwaccel", "videotoolbox")
	} else if strings.HasSuffix(encoder[0], "_nvenc") || strings.HasSuffix(encoder[0], "_qsv") || strings.HasSuffix(encoder[0], "_amf") {
		source = append(source, "-hwaccel", "auto")
	}
	if direct {
		source = append(source, "-hwaccel_output_format", "videotoolbox_vld")
	}
	if start > lead {
		source = append(source, "-ss", number.Fixed(start-lead, 6))
	}
	chain := fmt.Sprintf("trim=start=%.6f,setpts=PTS-%.6f/TB,fps=%s:start_time=0,tpad=stop_mode=clone:stop=1,",
		max(0, lead-0.001), lead, s.FrameRateText)
	if direct {
		chain += "setsar=1/1"
	} else {
		chain = refit(s, chain+"scale=iw*sar:ih,setsar=1,"+fit(s), color, "")
	}
	cmd := encode(s, append(source, "-i", clip.File), chain, output, encoder, 2)
	if direct && s.ColorRange == "pc" { // 编码器从显存取帧时总标成普通范围，数据没变，只改标记
		cmd = append(cmd, "-bsf:v", "hevc_metadata=video_full_range_flag=1")
	}
	frames := max(1, number.Int(duration*s.FrameRate()))
	return j.run(append(cmd, "-map", "0:V:0", "-frames:v", itoa(frames)), output, duration, step)
}

// samePicture 表示 10-bit 4:2:2 的画面只需重新编码，尺寸、方向、颜色都不变：解码出的帧可以留在显存里直接交给编码器。
// 成片与经过内存处理的一样，索尼 4K 50p 快一成多，CPU 占用减半。4:2:0 的素材这样做反而更慢；
// 显卡也能缩放，但画质不如 scale 滤镜，所以都不用。
func samePicture(source, target *media.Stream) bool {
	plain := func(s *media.Stream) bool {
		sar, _ := aspect(s)
		return s.Rotation() == 0 && sar == "1:1"
	}
	return source.PixelFormat == "yuv422p10le" && target.PixelFormat == "p210le" && plain(source) && plain(target) &&
		source.Width == target.Width && source.Height == target.Height &&
		cmp.Or(source.ColorRange, "tv") == cmp.Or(target.ColorRange, "tv") && source.ColorSpace == target.ColorSpace &&
		source.ColorPrimaries == target.ColorPrimaries && source.ColorTransfer == target.ColorTransfer
}

// convertEncoder 是转换真实画面用的编码器：能用硬件就用硬件，画质相近，4K 快十倍。
func convertEncoder(s *media.Stream, fast bool) []string {
	if codec := map[string]string{"h264": "h264", "hevc": "h265"}[s.CodecName]; codec != "" {
		v := compress.Video{Codec: codec, Rate: "high"}
		family := v.Hardware()
		if family == "videotoolbox" && s.PixelFormat != "yuv420p" && s.PixelFormat != "yuv420p10le" {
			return convertEncoders[s.CodecName]
		}
		for depth, formats := range compress.Pixels {
			if family != "" && slices.Contains(formats[:], s.PixelFormat) && compress.Supports(family, codec, depth) {
				return v.Encoder(s, fast)
			}
		}
	}
	return convertEncoders[s.CodecName]
}

// Source 是成片的画面规格；没有视频时是自己生成的画面。
func Source(ctx context.Context, p *project.Project) (*media.Media, error) {
	if p.HasVideo() {
		return p.Reference().Media, nil
	}
	width, height := 1920, 1080
	if size := p.ChosenSize(); size != "photo" {
		fmt.Sscanf(size, "%dx%d", &width, &height)
	} else if visuals, err := p.Visuals(ctx); err != nil {
		return nil, err
	} else {
		most := 0
		for _, v := range visuals {
			if v.Picture != "" && isFile(v.Picture) {
				w, h, err := photoSize(ctx, v.Picture)
				if err != nil {
					return nil, err
				}
				if w*h > most {
					width, height, most = w, h, w*h
				}
			}
		}
	}
	return &media.Media{Path: lang.T("画面.mp4"), Format: "mp4", Streams: []media.Stream{{
		CodecType: "video", CodecName: "h264", Width: width / 2 * 2, Height: height / 2 * 2,
		FrameRateText: "25/1", PixelFormat: "yuv420p", TimeBase: "1/12800", ColorRange: "tv",
		ColorSpace: "bt709", ColorPrimaries: "bt709", ColorTransfer: "bt709"}}}, nil
}

// still 把图片转成 PNG：HEIC 是许多小块拼成的，GIF 等又不能循环读取，统一转一次才都能用；方向标记也一并生效。
func still(ctx context.Context, picture, output string) error {
	if exists(output) {
		return nil
	}
	_, err := media.Output(ctx, lang.F("无法读取图片 %s", picture), "ffmpeg", "-v", "error", "-i", picture, "-frames:v", "1",
		"-update", "1", "-compression_level", "1", "-y", output)
	return err
}

var photoSizes sync.Map // 图片路径和修改时间 → [2]int

func photoSize(ctx context.Context, picture string) (width, height int, err error) {
	info, err := os.Stat(picture)
	if err != nil {
		return 0, 0, err
	}
	key := fmt.Sprintf("%s|%d", picture, info.ModTime().UnixNano())
	if known, ok := photoSizes.Load(key); ok {
		return known.([2]int)[0], known.([2]int)[1], nil
	}
	folder, err := os.MkdirTemp("", "bootleg-photo-")
	if err != nil {
		return 0, 0, err
	}
	defer os.RemoveAll(folder)
	path := filepath.Join(folder, "still.png")
	if err := still(ctx, picture, path); err != nil {
		return 0, 0, err
	}
	m, err := media.Probe(ctx, path)
	if err != nil {
		return 0, 0, err
	}
	width, height = m.Video().Width, m.Video().Height
	photoSizes.Store(key, [2]int{width, height})
	return width, height, nil
}

// pictures 在没有视频时，用黑场和图片排满 [start, stop)。
func (j *job) pictures(start, stop float64) (entries []entry, err error) {
	const fps, size = 25, fillSeconds * 25
	type content struct {
		picture string
		frames  int
	}
	files := map[content]string{}
	visuals, err := j.p.Visuals(j.ctx)
	if err != nil {
		return nil, err
	}
	for i, v := range visuals {
		first := number.Int((max(v.Start, start) - start) * fps)
		last := number.Int((v.End - start) * fps)
		if v.End >= stop {
			last = int(math.Ceil((v.End - start) * fps))
		}
		last = min(last, int(math.Ceil((stop-start)*fps)))
		if last <= first {
			continue
		}
		if v.Picture != "" && !isFile(v.Picture) {
			return nil, media.Errorf("找不到图片：%s", v.Picture)
		}
		j.logf("画面    %s 起：%s", Clock(max(v.Start, start)), name(v.Picture))
		for offset := first; offset < last; offset += size {
			key := content{v.Picture, min(size, last-offset)}
			if files[key] == "" {
				files[key] = filepath.Join(j.tmp, fmt.Sprintf("picture%d.mp4", len(files)))
				err := j.fill(key.picture, key.frames, files[key], lang.F("第 %d 段画面", i+1), fillSeconds, nil)
				if err != nil {
					return nil, err
				}
			}
			entries = append(entries, entry{start + float64(offset)/fps, files[key]})
		}
	}
	return entries, nil
}

func concatFile(path string, windows bool) string {
	if windows {
		// 明写协议，避免把盘符当成协议或相对路径。
		path = strings.ReplaceAll(path, `\`, "/")
		if strings.HasPrefix(path, "//") || len(path) >= 3 && path[1:3] == ":/" {
			path = "file:" + path
		}
	}
	return "file '" + strings.ReplaceAll(path, "'", `'\''`) + "'"
}

// concatList 给每个文件都写时长（不会因此截断）；缺了任何一个，ffmpeg 就无法跳转，只能从头读起。
func concatList(entries []entry, stop float64, lead string) string {
	const windows = filepath.Separator == '\\'
	lines := []string{"ffconcat version 1.0"}
	if lead != "" && entries[0].path != lead {
		// 解码参数、旋转标记都取自第一个文件，而它可能是临时生成的；先放一个不输出任何画面的原片
		lines = append(lines, concatFile(lead, windows), "outpoint -10", "duration 0")
	}
	for i, e := range entries {
		following := stop
		if i+1 < len(entries) {
			following = entries[i+1].zero
		}
		lines = append(lines, concatFile(e.path, windows), "duration "+number.Fixed(following-e.zero, 6))
	}
	return strings.Join(lines, "\n") + "\n"
}

// concatStart 是拼接列表的起点：ffmpeg 会把输入里最早的时间戳当作 0；AAC 前导采样会让它早于第一帧，需要补偿。
func concatStart(ctx context.Context, list string) (float64, error) {
	out, err := media.Output(ctx, lang.T("无法读取拼接列表"), "ffprobe", "-v", "error", "-f", "concat", "-safe", "0",
		"-show_entries", "format=start_time", "-of", "csv=p=0", list)
	if err != nil {
		return 0, err
	}
	return strconv.ParseFloat(strings.TrimSpace(string(out)), 64)
}

// gap 生成第 n 个空档 [start, end) 的画面，description 是其中一个带编码说明的文件。
func (j *job) gap(n int, start, end float64) (entries []entry, description string, err error) {
	clip := j.p.Reference()
	s, suffix := clip.Media.Video(), filepath.Ext(clip.File)
	picture := j.p.GapPicture(n)
	if picture != "" && !isFile(picture) {
		return nil, "", media.Errorf("找不到空档图片：%s", picture)
	}
	label := lang.F("第 %d 个空档（%.1f 秒）", n, end-start)
	if fillEncoders[s.CodecName] == nil {
		j.logf("注意    %s 视频不支持插入画面，%s停在上一帧", s.CodecName, label)
		return nil, "", nil // 没有画面条目时，上一段的 duration 会自然延长到下一段
	}
	fps := s.FrameRate()
	// 末尾留 4 帧空，给下一段 B 帧的解码时间戳让位；期间停在填充画面上，看不出来
	frames := int((end-start)*fps) - 4
	if frames < 1 {
		return nil, "", nil
	}
	j.logf("空档    %s：%s", label, name(picture))
	size := max(1, number.Int(fillSeconds*fps))
	files := map[int]string{}
	for offset := 0; offset < frames; offset += size {
		count := min(size, frames-offset)
		if files[count] == "" {
			base := filepath.Join(j.tmp, fmt.Sprintf("gap%d-%d", n, count))
			files[count] = base + suffix
			description = files[count]
			if s.CodecName == "hevc" {
				description = base + ".desc.mp4"
			}
			if err := j.fill(picture, count, description, lang.F("空档 %d 的画面", n), 2, nil); err != nil {
				return nil, "", err
			}
			if description != files[count] { // 再做一份关键帧自带参数的，用来拼接
				args := []string{"-i", description, "-c", "copy", "-bsf:v", "hevc_mp4toannexb"}
				if ext := media.Ext(clip.File); ext == ".mp4" || ext == ".mov" {
					args = append(args, "-tag:v", "hev1")
				}
				args = slices.Concat(args, timescale(s, files[count]), []string{"-y", files[count]})
				if err := j.quick(lang.T("无法生成空档画面"), args...); err != nil {
					return nil, "", err
				}
			}
		}
		entries = append(entries, entry{start + float64(offset)/fps, files[count]})
	}
	return entries, description, nil
}

// fill 编码一段与成片规格相同的黑场或图片，每 keyframe 秒一个关键帧；encoder 为空时用最快的。
func (j *job) fill(picture string, frames int, output, step string, keyframe float64, encoder []string) error {
	if j.DryRun {
		return nil
	}
	s := j.reference.Video()
	source := []string{"-f", "lavfi", "-i", fmt.Sprintf("color=black:s=%dx%d:r=%s", s.Width, s.Height, s.FrameRateText)}
	chain, repeat := "", ""
	if picture != "" {
		path, ok := j.stills[picture] // 同一张图只转一次
		if !ok {
			path = filepath.Join(j.tmp, fmt.Sprintf("still-%d.png", len(j.stills)))
			if err := still(j.ctx, picture, path); err != nil {
				return err
			}
			j.stills[picture] = path
		}
		// 缩放好之后再重复，大照片只解码、缩放一次
		source, chain = []string{"-i", path}, fit(s)
		repeat = fmt.Sprintf(",loop=loop=-1:size=1,settb=AVTB,setpts=N/(%s)/TB,fps=%s", s.FrameRateText, s.FrameRateText)
	}
	if encoder == nil {
		encoder = fillEncoders[s.CodecName]
	}
	cmd := append(encode(s, source, refit(s, chain, "", repeat), output, encoder, keyframe), "-frames:v", itoa(frames))
	return j.run(cmd, output, float64(frames)/s.FrameRate(), step)
}

// aspect 是像素的宽高比，没有写明时为 1:1。
func aspect(s *media.Stream) (text string, ratio float64) {
	if ratio = media.Fraction(s.SampleAspectRatio, ":"); ratio == 0 {
		return "1:1", 1
	}
	return s.SampleAspectRatio, ratio
}

// fit 把画面完整放进 s 的画幅：先按观看时的画幅排好，再反向旋转，最后由 refit 压回存储尺寸。
func fit(s *media.Stream) string {
	_, ratio := aspect(s)
	turned, w, h := s.Rotation(), number.Int(float64(s.Width)*ratio), s.Height
	if turned == 90 || turned == 270 {
		w, h = h, w
	}
	turn := map[int]string{90: "transpose=clock,", 180: "hflip,vflip,", 270: "transpose=cclock,"}[turned]
	return fmt.Sprintf("scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:-1:-1:black,%s", w, h, w, h, turn)
}

// refit 在 chain 后面加上转成 s 规格的滤镜，after 是最后做的。
func refit(s *media.Stream, chain, color, after string) string {
	levels := "tv"
	if s.ColorRange == "pc" {
		levels = "pc"
	}
	matrix := map[string]string{"bt709": "bt709", "bt2020nc": "bt2020", "smpte170m": "smpte170m"}[s.ColorSpace]
	if matrix != "" {
		matrix = ":out_color_matrix=" + matrix
	}
	sar, _ := aspect(s)
	return chain + fmt.Sprintf("scale=%d:%d:out_range=%s%s%s,setsar=%s,format=%s%s",
		s.Width, s.Height, levels, matrix, color, strings.Replace(sar, ":", "/", 1), s.PixelFormat, after)
}

// encode 是把 source 经过 chain 编码成 s 规格的命令，不含输出文件。
func encode(s *media.Stream, source []string, chain, output string, encoder []string, keyframe float64) []string {
	cmd := slices.Concat([]string{"ffmpeg", "-v", "error"}, source, []string{"-vf", chain, "-c:v"}, encoder,
		compress.GOP(encoder[0], max(1, number.Int(s.FrameRate()*keyframe))))
	for _, x := range [][2]string{{"-color_range", s.ColorRange}, {"-color_primaries", s.ColorPrimaries},
		{"-color_trc", s.ColorTransfer}, {"-colorspace", s.ColorSpace}} {
		if x[1] != "" && x[1] != "unknown" && x[1] != "reserved" {
			cmd = append(cmd, x[0], x[1])
		}
	}
	cmd = append(cmd, timescale(s, output)...)
	if s.CodecName == "hevc" {
		cmd = append(cmd, "-tag:v", "hvc1")
	}
	return cmd
}

func timescale(s *media.Stream, output string) []string {
	if ext := media.Ext(output); ext != ".mp4" && ext != ".mov" && ext != ".m4v" {
		return nil
	}
	_, den, _ := strings.Cut(s.TimeBase, "/")
	return []string{"-video_track_timescale", den}
}
