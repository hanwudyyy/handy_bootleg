package tui

import (
	"context"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

var (
	containers = []string{"mov", "mkv", "mp4"}
	mbps       = []float64{1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200} // ←→ 调码率时的各档
)

func mapped[T any](values []T, name func(T) string) (names []string) {
	for _, v := range values {
		names = append(names, name(v))
	}
	return names
}

func reversed[T any](values []T) []T {
	out := slices.Clone(values)
	slices.Reverse(out)
	return out
}

// ---- 参数列表 ----

func (m *model) showExport() {
	p, e := m.p, &m.p.Export
	if !p.SoundOnly() {
		m.container = e.Format
	}
	if e.Video != nil {
		m.videos[e.Video.Codec] = *e.Video
	}
	if e.Sound != nil {
		m.sounds[e.Sound.Codec] = *e.Sound
	}
	items := m.videoRows()
	if len(p.Tracks()) > 0 {
		items = append(items, m.soundRows()...)
	}
	items = append(items, row{label: lang.T("容器")})
	if p.SoundOnly() {
		items = append(items, row{id: "format", label: lang.T("格式"), value: strings.ToUpper(p.Extension())})
	} else {
		items = append(items, choice(m, "format", lang.T("格式"), containers, mapped(containers, strings.ToUpper), p.Format(), func(f string) { e.Format = f; m.changed() }))
	}
	start, end := p.Range()
	span := brief(start, 0) + "–" + brief(end, 0)
	if len(p.Picks) > 0 {
		merge := choice(m, "merge", lang.T("输出"), []bool{false, true}, []string{lang.T("逐段"), lang.T("合并范围")}, e.Merge, func(merge bool) { e.Merge = merge; m.changed() })
		if merge.note = span; p.Split() {
			total := 0.0
			for _, k := range p.Picks {
				total += k.End - k.Start
			}
			merge.note = lang.F("%d 个文件 · 共 %s", len(p.Picks), brief(total, 0))
		}
		items = append(items, merge)
	} else {
		items = append(items, row{id: "range", label: lang.T("范围"), value: span, enter: func() {
			m.edit(lang.T("范围"), lang.T("开始 - 结束，如 3:10 - 1:45:00；留空为全长"), or(e.Start, "0:00")+" - "+or(e.End, brief(p.End(), 0)), m.setRange)
		}, typed: true})
	}
	where := m.target()
	if p.Split() {
		where = strings.TrimSuffix(where, filepath.Ext(where))
	}
	m.options.show(append(items, row{id: "output", label: lang.T("路径"), value: short(where) + pick(p.Split(), string(filepath.Separator), ""), tail: true, enter: func() {
		m.edit(lang.T("路径"), lang.T("扩展名可用 mov、mkv、mp4、wav、flac、m4a；留空恢复默认"), where, m.setOutput)
	}}))
	m.showEstimate()
}

func sourceNote(value, source string) string {
	if value == source {
		return lang.T("同源")
	}
	return lang.F("源 %s", source)
}

func (m *model) displayVideo(v *compress.Video) *compress.Video {
	if m.probing && v != nil {
		return v.Pending()
	}
	return v
}

func (m *model) videoRows() []row {
	p, e := m.p, m.p.Export
	e.Video = m.displayVideo(e.Video)
	items := []row{{label: lang.T("视频")}}
	add := func(r row, note string) { r.note = note; items = append(items, r) }
	values, names := []string{"h264"}, []string{"H.264"}
	codec, note := "h264", ""
	var form []string
	if p.HasVideo() {
		values = []string{"", "h265", "h264"}
		names = []string{lang.T("无重编码"), "H.265", "H.264"}
		codec = ""
		if e.Video != nil {
			codec = e.Video.Codec
		}
		form = videoFormat(p.Reference())
		note = sourceNote(names[slices.Index(values, codec)], form[0])
	}
	if len(p.Tracks()) > 0 {
		values = append(values, "off")
		names = append(names, lang.T("不输出"))
	}
	if p.SoundOnly() {
		codec, note = "off", ""
	}
	add(choice(m, "vcodec", lang.T("编码"), values, names, codec, m.setVideo), note)
	if p.SoundOnly() {
		return items
	}
	setSize := func(s string) {
		p.Size = pick(s == p.Sizes()[0], "auto", s)
		m.changed()
	}
	if !p.HasVideo() {
		visuals := m.visuals()
		var names []string
		for _, v := range visuals {
			if v.Picture != "" && !contains(names, v.Picture) {
				names = append(names, v.Picture)
			}
		}
		what := lang.T("黑场")
		if len(names) > 0 {
			what = pick(len(visuals) == 1, pictureName(names[0]), lang.F("%d 段，图片 %d 张", len(visuals), len(names)))
		}
		add(row{id: "pictures", label: lang.T("画面"), value: what, enter: func() { m.goTo(timePage) }}, "")

		sizes := slices.DeleteFunc(slices.Clone(p.Sizes()), func(s string) bool { return s == "photo" && len(names) == 0 })
		add(choice(m, "size", lang.T("分辨率"), sizes, mapped(sizes, func(s string) string {
			return pick(s == "photo", lang.T("照片原尺寸"), strings.Replace(s, "x", "×", 1))
		}), p.ChosenSize(), setSize), "")
		add(row{id: "vfps", label: lang.T("帧率"), value: "25p"}, "")
		return items
	}
	reference := p.Reference()
	source := reference.Media
	stream := source.Video()
	depth := videoDepth(stream.PixelFormat)
	if v := e.Video; v != nil {
		encoders, labels := []bool{true}, []string{lang.T("软件编码")}
		family := v.Hardware()
		encoder := pick(codec == "h265", "x265", "x264")
		if family != "" {
			label := lang.T("硬件编码")
			if family != "videotoolbox" {
				label = lang.F("硬件编码（%s）", map[string]string{"nvenc": "NVIDIA", "qsv": "Intel", "amf": "AMD"}[family])
			}
			encoders = []bool{false, true}
			labels = []string{label, lang.T("软件编码")}
			if !v.Software {
				encoder = pick(family == "videotoolbox", "VideoToolbox", strings.ToUpper(family))
			}
		}
		speed, err := render.Realtime(background, p, v, e.Fast)
		if err != nil {
			m.fail(err)
			return items
		}
		if speed > 0 {
			encoder = lang.F("%s · 约 %g 倍实时", encoder, number.Round(speed, pick(speed < 1, 2, 1)))
		}
		add(choice(m, "encoder", lang.T("编码器"), encoders, labels, v.Soft(), func(soft bool) { m.compressVideo(func(v *compress.Video) { v.Software = soft }) }), encoder)
	}
	if sizes := p.Sizes(); len(sizes) > 1 {
		add(choice(m, "size", lang.T("规格"), sizes, mapped(sizes, readable), p.ChosenSize(), setSize), "")
	}
	if e.Video != nil {
		video := *e.Video
		target := video.Media(source).Video()
		depths := video.Depths(stream)
		add(choice(m, "vdepth", lang.T("位深"), depths, mapped(depths, func(d string) string {
			v := video
			v.Depth = d
			return videoDepth(v.Media(source).Video().PixelFormat)
		}), video.PickedDepth(stream), func(d string) { m.compressVideo(func(v *compress.Video) { v.Depth = d }) }), sourceNote(videoDepth(target.PixelFormat), depth))
		shape := func(h int) string {
			v := video
			v.Height = h
			s := v.Media(source).Video()
			return fmt.Sprintf("%d×%d", s.Width, s.Height)
		}
		full := video
		full.Height = 0
		frame := full.Media(source).Video()
		heights := []int{0}
		for _, h := range compress.Heights {
			if h < min(frame.Width, frame.Height) {
				heights = append(heights, h)
			}
		}
		height := pick(slices.Contains(heights, video.Height), video.Height, 0)
		add(choice(m, "vheight", lang.T("分辨率"), heights, mapped(heights, shape), height, func(h int) { m.compressVideo(func(v *compress.Video) { v.Height = h }) }), sourceNote(shape(height), form[1]))
		halves, fps := []bool{false}, []string{form[2]}
		if rate := stream.FrameRate(); rate >= 47 {
			halves = append(halves, true)
			fps = append(fps, number.Short(number.Round(rate/2, 2))+"p")
		}
		half := video.Half && len(halves) > 1
		add(choice(m, "vfps", lang.T("帧率"), halves, fps, half, func(h bool) { m.compressVideo(func(v *compress.Video) { v.Half = h }) }), sourceNote(fps[slices.Index(halves, half)], form[2]))
		now := video.Bandwidth(target)
		add(row{id: "vrate", label: lang.T("码率"), value: number.Short(now) + " Mbps", first: now <= mbps[0], last: now >= mbps[len(mbps)-1],
			change: func(step int) {
				near := 0.0
				for _, x := range mbps {
					if (x-now)*float64(step) > 0 && (near == 0 || abs(x-now) < abs(near-now)) {
						near = x
					}
				}
				if near > 0 {
					m.compressVideo(func(v *compress.Video) { v.Rate, v.Mbps = "", near })
				}
			},
			enter: func() {
				m.edit(lang.T("码率"), lang.T("单位 Mbps"), number.Short(now), func(text string) error {
					rate, err := readNumber(text, "Mbps")
					if err != nil {
						return err
					}
					return m.compressVideo(func(v *compress.Video) { v.Rate, v.Mbps = "", rate })
				})
			}, typed: true}, sourceNote(number.Short(now)+" Mbps", form[3]))
	} else {
		add(row{id: "vdepth", label: lang.T("位深"), value: depth}, "")
		add(row{id: "vheight", label: lang.T("分辨率"), value: form[1]}, "")
		add(row{id: "vfps", label: lang.T("帧率"), value: form[2]}, "")
		add(row{id: "vrate", label: lang.T("码率"), value: form[3]}, "")
		used := map[*project.Clip]float64{}
		for _, s := range m.scenes() {
			used[s.Clip] += s.End - s.Start
		}
		converted := slices.DeleteFunc(p.Converted(), func(c *project.Clip) bool { _, ok := used[c]; return !ok })
		for i, c := range converted {
			if i == 3 {
				add(row{id: "convert3", value: lang.F("另 %d 个文件", len(converted)-3), tone: "amber"}, "")
				break
			}
			add(row{id: fmt.Sprintf("convert%d", i), label: pick(i == 0, lang.T("转码"), ""), value: c.Name(), tone: "amber"},
				readable(render.Difference(c, reference))+" · "+brief(used[c], 0))
		}
	}
	return items
}

func (m *model) soundRows() []row {
	p, e, tracks, chosen := m.p, &m.p.Export, m.p.Tracks(), m.p.Sound()
	items := []row{{label: lang.T("音频"), tone: "glacier"}}
	add := func(r row, note string) { r.note = note; items = append(items, r) }
	choices := slices.Clone(tracks)
	if len(tracks) > 1 {
		choices = append(choices, project.Mix)
	}
	add(choice(m, "audio", lang.T("音轨"), choices, mapped(choices, title), chosen, func(t string) {
		e.Audio = t
		m.changed()
	}), "")
	var mix []project.Gain // 混音里实际有的
	if chosen == project.Mix {
		for _, t := range tracks {
			gain := math.NaN()
			if i := slices.IndexFunc(e.Mix, func(g project.Gain) bool { return g.Track == t }); i >= 0 {
				gain = e.Mix[i].DB
				mix = append(mix, e.Mix[i])
			}
			out := math.IsNaN(gain)
			add(row{id: "mix-" + t, label: "  " + title(t), value: pick(out, lang.T("不加入"), decibels(gain)), check: pick(out, "off", "on"),
				change: func(step int) { m.setMix(t, pick(out, 0, gain+float64(step)*notch)) },
				enter: func() {
					m.edit(title(t), lang.T("混音中的增益，单位 dB；留空为不加入"), pick(out, "", fmt.Sprintf("%.1f", gain)), func(text string) error {
						value, err := math.NaN(), error(nil)
						if text != "" {
							value, err = readNumber(text, "dB")
						}
						if err == nil {
							m.setMix(t, value)
						}
						return err
					})
				}, typed: true}, "")
		}
	}

	main := chosen
	if chosen == project.Mix {
		main = tracks[0]
		if len(mix) > 0 {
			main = mix[0].Track
		}
	}
	source := p.Clips(main)[0].Sound()
	sound := render.SoundFor(p, chosen, m.target(), e.Sound, []project.Gain{{Track: main}}, e.Fill)
	form, rate := soundFormat(source), source.Rate()
	codecs := []string{"pcm", pick(p.Format() == "mkv", "flac", "alac"), "aac"}
	if p.SoundOnly() {
		codecs = []string{"pcm", "flac", "alac", "aac"}
	}
	codec, note := sound.Codec, ""
	if p.CutOnly() && !p.SoundOnly() {
		codecs = append([]string{""}, codecs...)
		if e.Sound == nil {
			codec, note = "", strings.Join(form, " · ")
		}
	}
	add(choice(m, "acodec", lang.T("编码"), codecs, mapped(codecs, func(c string) string { return or(strings.ToUpper(c), lang.T("无重编码")) }), codec, m.setSound), note)
	if codec != "" {
		if codec == "aac" {
			kbps := reversed(compress.KBPS)
			add(choice(m, "akbps", lang.T("码率"), kbps, mapped(kbps, func(k int) string { return fmt.Sprintf("%d kbps", k) }), sound.KBPS, func(k int) { m.compressSound(codec, func(s *compress.Sound) { s.KBPS = k }) }), "")
		} else {
			depths := reversed(compress.Depths)
			if codec != "pcm" {
				depths = slices.DeleteFunc(depths, func(d int) bool { return d == 32 })
			}
			depthName := func(d int) string { return fmt.Sprintf("%d-bit", d) + pick(d == 32, " float", "") }
			add(choice(m, "adepth", lang.T("位深"), depths, mapped(depths, depthName), sound.Depth, func(d int) { m.compressSound(codec, func(s *compress.Sound) { s.Depth = d }) }), sourceNote(depthName(sound.Depth), form[len(form)-2]))
		}
		top := compress.Sound{Codec: codec}.SampleRate(rate)
		rates := []int{top, sound.Rate}
		for _, r := range compress.SampleRates {
			if r < top {
				rates = append(rates, r)
			}
		}
		slices.Sort(rates)
		rates = reversed(slices.Compact(rates))
		add(choice(m, "arate", lang.T("采样率"), rates, mapped(rates, kilohertz), sound.Rate, func(r int) { m.compressSound(codec, func(s *compress.Sound) { s.Rate = pick(r == top, 0, r) }) }), sourceNote(kilohertz(sound.Rate), kilohertz(rate)))
	}
	if others := slices.DeleteFunc(slices.Clone(tracks), func(t string) bool { return t == chosen }); !p.SoundOnly() && len(others) > 0 {
		add(m.attachRow(others), "")
	}

	if chosen != project.Mix {
		mix = []project.Gain{{Track: chosen}}
	}
	silent := 0.0
	for _, g := range mix {
		if _, missing := render.Pieces(p, g.Track); project.IsMic(g.Track) {
			for _, s := range missing {
				silent += s.End - s.Start
			}
		}
	}
	if silent >= 0.5 && len(m.originals()) > 0 {
		add(choice(m, "fill", lang.T("无录音段"), []bool{false, true}, []string{lang.T("静音"), lang.T("原声")}, e.Fill, func(fill bool) {
			e.Fill = fill
			m.changed()
		}), lang.F("共 %s", brief(silent, 0)))
	}
	return items
}

// attached 是附带的音轨。
func (m *model) attached(others []string) []string {
	return slices.DeleteFunc(slices.Clone(others), func(t string) bool { return !contains(m.p.Export.Attach, t) })
}

func (m *model) attachRow(others []string) row {
	now := m.attached(others)
	cycle := [][]string{nil}
	for _, t := range others {
		cycle = append(cycle, []string{t})
	}
	if len(others) > 1 {
		cycle = append(cycle, others)
	}
	at := slices.IndexFunc(cycle, func(c []string) bool { return slices.Equal(c, now) })
	set := func(tracks []string) {
		m.p.Export.Attach = tracks
		m.changed()
	}
	return row{id: "attach", label: lang.T("附带音轨"), value: or(strings.Join(mapped(now, title), lang.T("、")), lang.T("无")), check: pick(len(now) > 0, "on", "off"),
		first: at == 0, last: at == len(cycle)-1,
		change: func(step int) {
			if to := pick(at < 0, 0, at+step); to >= 0 && to < len(cycle) {
				set(cycle[to])
			}
		},
		enter: func() { m.chooseSeveral(lang.T("附带音轨"), others, mapped(others, title), now, set) }}
}

func (m *model) clipping() (string, error) {
	p := m.p
	if len(p.Tracks()) == 0 || p.Sound() == project.Mix || p.CutOnly() && !p.SoundOnly() && p.Export.Sound == nil {
		return "", nil
	}
	sound := render.SoundFor(p, p.Sound(), m.target(), p.Export.Sound, nil, p.Export.Fill)
	if sound.Float() {
		return "", nil
	}
	peak, err := p.PeakAfter(background, p.Sound())
	if peak > 0.05 {
		return m.theme.paint("amber", lang.F("音频将削波 %+.1f dBFS", peak)+" · "), nil
	}
	return "", err
}

func estimateTime(seconds float64) string {
	if seconds >= 7200 {
		return lang.F("约 %.1f 小时", seconds/3600)
	}
	if seconds >= 90 {
		return lang.F("约 %d 分钟", number.Int(seconds/60))
	}
	return lang.F("约 %d 秒", max(1, number.Int(seconds)))
}

func (m *model) showEstimate() {
	text, err := m.estimated()
	if err != nil {
		text = m.theme.paint("coral", err.Error())
	}
	m.estimate = text
}

func (m *model) estimated() (string, error) {
	p, output := m.p, m.target()
	o, err := render.OptionsOf(p)
	if err != nil {
		return "", err
	}
	o.Video = m.displayVideo(o.Video)
	check, sizes, ranges := render.Summary, render.Sizes, []project.Pick{{Start: o.Start, End: min(o.End, p.End())}}
	if p.Split() {
		check, sizes, ranges = render.PicksSummary, render.PicksSizes, p.Picks
	}
	if _, err := check(background, p, output, o); err != nil { // 检查设置
		return "", err
	}
	size, err := sizes(background, p, output, o)
	if err != nil {
		return "", err
	}
	parts := []string{lang.F("约 %s", render.ShowSize(size.Film))}
	if o.Video != nil && p.HasVideo() && o.Video.Hardware() == "videotoolbox" {
		seconds := 0.0
		for _, k := range ranges {
			more, err := render.EncodeTime(background, p, k.Start, k.End, o.Video, o.Fast)
			if err != nil {
				return "", err
			}
			seconds += more
		}
		parts = append(parts, estimateTime(seconds))
	}
	if size.Temporary >= 1e8 {
		parts = append(parts, lang.F("临时文件 %s", render.ShowSize(size.Temporary)))
	}
	tone := "secondary"
	if free, ok := render.FreeSpace(output); ok {
		parts = append(parts, lang.F("可用 %s", render.ShowSize(free)))
		tone = pick(free < size.Film+size.Temporary, "amber", tone)
	}
	warning, err := m.clipping()
	return warning + m.theme.paint(tone, strings.Join(parts, " · ")), err
}

// ---- 改设置 ----

func (m *model) target() string { return or(m.output, m.p.DefaultOutput()) }

// changed 在导出设置改完后保存，更新文件名和显示。
func (m *model) changed() {
	m.save()
	m.renameOutput()
	m.showExport()
}

// renameOutput 给用户自己起的名字换扩展名；默认的名字随设置变。
func (m *model) renameOutput() {
	if m.output != "" {
		m.output = strings.TrimSuffix(m.output, filepath.Ext(m.output)) + "." + m.p.Extension()
	}
}

func (m *model) setVideo(codec string) {
	e := &m.p.Export
	if codec == "off" {
		e.Format = "wav"
		m.changed()
		return
	}
	if m.p.SoundOnly() {
		e.Format = or(m.container, pick(m.p.HasVideo(), "", "mov"))
	}
	if codec == "" || !m.p.HasVideo() {
		e.Video = nil
	} else {
		v, ok := m.videos[codec]
		if !ok {
			v = compress.DefaultVideo()
			if e.Video != nil {
				v = *e.Video
			}
		}
		v.Codec = codec
		e.Video = &v
	}
	m.changed()
}

func (m *model) compressVideo(change func(*compress.Video)) error {
	v := *m.p.Export.Video
	change(&v)
	if err := v.Check(); err != nil {
		return err
	}
	m.p.Export.Video = &v
	m.changed()
	return nil
}

func (m *model) setSound(codec string) {
	if codec == "" {
		m.p.Export.Sound = nil
		m.changed()
		return
	}
	m.compressSound(codec, func(s *compress.Sound) {
		if saved, ok := m.sounds[codec]; ok {
			*s = saved
		}
		s.Codec = codec
		if (codec == "flac" || codec == "alac") && s.Depth == 32 {
			s.Depth = 0
		}
	})
}

// 只改一项时，其余参数仍然可以跟随源音轨。
func (m *model) compressSound(codec string, change func(*compress.Sound)) {
	s := compress.DefaultSound()
	s.Codec = codec
	if m.p.Export.Sound != nil {
		s = *m.p.Export.Sound
	}
	change(&s)
	m.p.Export.Sound = &s
	m.changed()
}

// setMix 改一条音轨在混音里的 dB 数；NaN 为不加入。
func (m *model) setMix(track string, gain float64) {
	var mix []project.Gain
	for _, t := range project.AllTracks {
		if t == track {
			if !math.IsNaN(gain) {
				mix = append(mix, project.Gain{Track: t, DB: gain})
			}
		} else if i := slices.IndexFunc(m.p.Export.Mix, func(g project.Gain) bool { return g.Track == t }); i >= 0 {
			mix = append(mix, m.p.Export.Mix[i])
		}
	}
	m.p.Export.Mix = mix
	m.changed()
}

var between = regexp.MustCompile(`\s*[-–—~]\s*|\s+`)

// setRange 读开始和结束，中间用 - 或空格隔开；空着表示从头、到尾。
func (m *model) setRange(text string) error {
	parts := []string{"", ""}
	if text != "" {
		parts = between.Split(text, -1)
	}
	if len(parts) != 2 {
		return media.Errorf("无效范围 '%s'，格式如 3:10 - 1:45:00", text)
	}
	total, times := m.p.End(), [2]float64{0, m.p.End()}
	for i, part := range parts {
		if part != "" {
			var err error
			if times[i], err = project.ParseTime(part); err != nil {
				return err
			}
		}
	}
	if times[0] >= min(times[1], total) {
		return media.Errorf("无效范围：开始须早于结束，且在总长 %s 以内", brief(total, 0))
	}
	m.p.Export.Start = pick(times[0] > 0, parts[0], "")
	m.p.Export.End = pick(times[1] >= math.RoundToEven(total) || parts[1] == brief(total, 0), "", parts[1])
	m.changed()
	return nil
}

func (m *model) setOutput(text string) error {
	normal := m.p.DefaultOutput()
	path := absolute(or(text, normal))
	if ext := strings.TrimPrefix(media.Ext(path), "."); m.p.Split() && !contains(containers, ext) && !contains([]string{"wav", "flac", "m4a"}, ext) { // 填的是文件夹
		path += "." + m.p.Extension()
	}
	if info, err := os.Stat(path); err == nil && info.IsDir() {
		path = filepath.Join(path, filepath.Base(normal))
	}
	ext := media.Ext(path)
	if !contains(containers, strings.TrimPrefix(ext, ".")) {
		if ext != ".wav" && ext != ".flac" && ext != ".m4a" {
			return media.Errorf("不支持的扩展名 %s，可用 mov、mkv、mp4、wav、flac、m4a", or(ext, lang.T("（空）")))
		}
		if len(m.p.Tracks()) == 0 {
			return media.Errorf("没有音轨")
		}
	}
	var aac *compress.Sound
	if saved, ok := m.sounds["aac"]; ok {
		aac = &saved
	}
	m.p.FollowOutput(path, aac)
	m.output = pick(path == m.p.DefaultOutput(), "", path)
	m.changed()
	return nil
}

// ---- 导出 ----

func (m *model) export() {
	if m.busy() {
		return
	}
	if m.page != exportPage { // 先看参数
		m.goTo(exportPage)
		return
	}
	p, output := m.p.Clone(), m.target()
	o, err := render.OptionsOf(p)
	display := o
	display.Video = m.displayVideo(o.Video)
	if err == nil && p.CutOnly() && !p.SoundOnly() && p.Export.Video == nil && p.Export.Sound == nil && o.Start == 0 && math.IsInf(o.End, 1) {
		err = media.Errorf("未设定范围，输出与源文件相同")
	}
	if err == nil {
		check := pick(p.Split(), render.PicksSummary, render.Summary)
		_, err = check(background, p, output, display) // 先发现设置错误，免得白问一次覆盖
	}
	if err != nil {
		m.fail(err)
		return
	}
	begin := func() {
		m.start(lang.T("导出"), func(ctx context.Context, j *job) (func(), error) {
			r := render.Request{Options: o, Output: output, Overwrite: true, Force: true, Log: j.log, Run: media.Execute(j.progress)}
			if p.Split() {
				folder, err := render.ExportPicks(ctx, p, r)
				return func() { m.exported(folder) }, err
			}
			return func() { m.exported(output) }, render.Export(ctx, p, r)
		})
	}
	enough := func() {
		shortage := pick(p.Split(), render.PicksShortage, render.Shortage)
		if lack, err := shortage(background, p, output, display); err != nil {
			m.fail(err)
		} else if lack != "" {
			m.confirm(lang.T("磁盘空间不够"), lack, lang.T("仍然导出"), begin)
		} else {
			begin()
		}
	}
	var old []string
	if p.Split() {
		for _, f := range p.PickFiles(output) {
			if _, err := os.Stat(f.Path); err == nil {
				old = append(old, f.Path)
			}
		}
	}
	if len(old) > 0 {
		m.confirm(lang.F("%d 个文件已存在，是否覆盖？", len(old)), short(filepath.Dir(old[0])), lang.T("覆盖"), enough)
	} else if _, err := os.Stat(output); err == nil && !p.Split() {
		m.confirm(lang.T("文件已存在，是否覆盖？"), short(output), lang.T("覆盖"), enough)
	} else {
		enough()
	}
}
