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
	containers  = []string{"mkv", "mp4", "mov"}
	methodNames = map[string]string{project.Copy: "无重编码", project.Encode: "重编码", project.SoundOnly: "仅音频"}
	mbps        = []float64{1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200} // ←→ 调码率时的各档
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
	p, e, method := m.p, &m.p.Export, m.p.Method()
	if e.Video != nil {
		m.video = *e.Video
	}
	if e.Sound != nil && method == project.Encode {
		m.sound = *e.Sound
	}
	if method != project.SoundOnly {
		m.containers[method] = p.Format()
	}
	m.methods = segment{p.Methods(), mapped(p.Methods(), func(x string) string { return lang.T(methodNames[x]) }), method}

	var items []row
	var err error
	if method != project.SoundOnly {
		if items, err = m.videoRows(); err != nil {
			m.fail(err)
		}
	}
	if len(p.Tracks()) > 0 {
		more, err := m.soundRows()
		if err != nil {
			m.fail(err)
		}
		items = append(items, more...)
	}
	items = append(items, row{label: lang.T("输出")})
	if method == project.SoundOnly {
		items = append(items, row{id: "format", label: lang.T("容器"), value: strings.ToUpper(p.Extension())})
	} else {
		items = append(items, choice(m, "format", lang.T("容器"), containers, mapped(containers, strings.ToUpper), p.Format(), func(f string) {
			e.Format = f
			m.changed()
		}))
	}
	start, end := 0.0, p.End()
	if e.Start != "" {
		start, _ = project.ParseTime(e.Start)
	}
	if e.End != "" {
		end, _ = project.ParseTime(e.End)
	}
	m.options.show(append(items,
		row{id: "range", label: lang.T("范围"), value: brief(start, 0) + "–" + brief(end, 0), note: pick(e.Start == "" && e.End == "", lang.T("全长"), ""),
			enter: func() {
				m.edit(lang.T("范围"), lang.T("开始 - 结束，如 3:10 - 1:45:00；留空为全长"), or(e.Start, "0:00")+" - "+or(e.End, brief(p.End(), 0)), m.setRange)
			}, typed: true},
		row{id: "output", label: lang.T("路径"), value: short(m.target()), tail: true, enter: func() {
			m.edit(lang.T("路径"), lang.T("扩展名可用 mkv、mp4、mov、wav、m4a；留空恢复默认"), m.target(), m.setOutput)
		}}))
	m.showEstimate()
}

func (m *model) videoRows() ([]row, error) {
	p, e := m.p, &m.p.Export
	items := []row{{label: lang.T("视频")}}
	add := func(r row, note string) { r.note = note; items = append(items, r) }
	source, err := render.Source(background, p)
	if err != nil {
		return items, err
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
		add(row{id: "vcodec", label: lang.T("编码"), value: "H.264"}, "25p")
		sizes := slices.DeleteFunc(slices.Clone(p.Sizes()), func(s string) bool { return s == "photo" && len(names) == 0 })
		add(choice(m, "size", lang.T("分辨率"), sizes, mapped(sizes, func(s string) string {
			return pick(s == "photo", lang.T("照片原尺寸"), strings.Replace(s, "x", "×", 1))
		}), p.ChosenSize(), setSize), "")
		return items, nil
	}
	reference, hard := p.Reference(), compress.Hardware()
	if p.Method() == project.Copy {
		add(row{id: "vcodec", label: lang.T("编码"), value: lang.T("复制")}, videoFormat(reference))
	} else {
		codec, note := "", videoFormat(reference)
		if e.Video != nil {
			codec, note = e.Video.Codec, pick(hard, lang.T("硬件编码"), lang.T("软件编码"))
		}
		add(choice(m, "vcodec", lang.T("编码"), []string{"", "h265", "h264"}, []string{lang.T("复制"), "H.265", "H.264"}, codec, func(codec string) {
			if codec == "" {
				e.Video = nil
				m.changed()
			} else {
				m.compressVideo(func(v *compress.Video) { v.Codec = codec })
			}
		}), note)
	}
	if sizes := p.Sizes(); len(sizes) > 1 {
		add(choice(m, "size", lang.T("规格"), sizes, mapped(sizes, readable), p.ChosenSize(), setSize), "")
	}
	if e.Video != nil {
		video := *e.Video
		now := video.Bandwidth(video.Media(source).Video())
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
			}, typed: true}, lang.F("源 %s", three(bitrate(reference))+" Mbps"))
		full := compress.Video{Codec: video.Codec}.Media(source).Video()
		heights := []int{0}
		for _, h := range compress.Heights {
			if h < min(full.Width, full.Height) {
				heights = append(heights, h)
			}
		}
		height := pick(slices.Contains(heights, video.Height), video.Height, 0)
		add(choice(m, "vheight", lang.T("分辨率"), heights, mapped(heights, func(h int) string {
			s := compress.Video{Codec: video.Codec, Height: h}.Media(source).Video()
			return fmt.Sprintf("%d×%d", s.Width, s.Height)
		}), height, func(h int) { m.compressVideo(func(v *compress.Video) { v.Height = h }) }), pick(height == 0, lang.T("同源"), ""))
	} else {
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
	if hard && (e.Video != nil || len(p.Converted()) > 0) {
		add(choice(m, "fast", lang.T("编码速度"), []bool{true, false}, []string{lang.T("快速"), lang.T("标准")}, e.Fast, func(fast bool) {
			e.Fast = fast
			m.changed()
		}), "")
	}
	return items, nil
}

func (m *model) soundRows() ([]row, error) {
	p, e, method, tracks, chosen := m.p, &m.p.Export, m.p.Method(), m.p.Tracks(), m.p.Sound()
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
	if main == project.Mix {
		main = tracks[0]
		if i := slices.IndexFunc(tracks, project.IsMic); i >= 0 {
			main = tracks[i]
		}
	}
	source := p.Clips(main)[0].Sound()
	form, rate := soundFormat(source), source.Rate()
	lossless := pick(p.Format() == "mkv", "FLAC", "ALAC")
	sound := e.Sound
	if sound == nil && method == project.SoundOnly {
		sound = new(plain())
	}
	note := ""
	if p.CutOnly() {
		add(row{id: "acodec", label: lang.T("编码"), value: lang.T("复制")}, strings.Join(form, " · "))
	} else if sound == nil {
		sixteen := chosen != project.Mix && render.SixteenBit(p, chosen, rate, e.Fill)
		note = pick(sixteen, "16-bit", "24-bit") + " · " + kilohertz(rate)
		if strings.HasPrefix(source.CodecName, "pcm_") && strings.HasSuffix(form[0], "float") {
			note += " · " + lang.F("源 %s", form[0])
		} else {
			note = lang.T("无损") + " · " + note
		}
		if method == project.Copy {
			add(row{id: "acodec", label: lang.T("编码"), value: lossless}, note)
		}
	}
	if method != project.Copy {
		codec, values, names := "", []string{"", "aac", "pcm"}, []string{lossless, "AAC", "PCM"}
		if sound != nil {
			codec = sound.Codec
		}
		if method == project.SoundOnly {
			values, names = []string{"pcm", "aac"}, []string{"PCM", "AAC"}
		}
		add(choice(m, "acodec", lang.T("编码"), values, names, codec, func(codec string) {
			if codec == "" {
				e.Sound = nil
				m.changed()
			} else {
				m.compressSound(func(s *compress.Sound) { s.Codec = codec })
			}
		}), note)
	}
	if sound != nil {
		if sound.Codec == "aac" {
			kbps := reversed(compress.KBPS)
			add(choice(m, "akbps", lang.T("码率"), kbps, mapped(kbps, func(k int) string { return fmt.Sprintf("%d kbps", k) }), sound.KBPS,
				func(k int) { m.compressSound(func(s *compress.Sound) { s.KBPS = k }) }), "")
		} else {
			add(choice(m, "adepth", lang.T("位深"), compress.Depths, []string{"16-bit", "24-bit", "32-bit float"}, sound.Depth,
				func(d int) { m.compressSound(func(s *compress.Sound) { s.Depth = d }) }), lang.F("源 %s", strings.Join(form[:len(form)-1], " · ")))
			add(row{id: "abits", label: lang.T("码率"), value: number.Short(float64(sound.Bits(rate))/1000) + " kbps"}, "")
		}
		top := compress.Sound{Codec: sound.Codec}.SampleRate(rate)
		rates := append(slices.DeleteFunc(reversed(compress.SampleRates), func(r int) bool { return r >= top }), top)
		now := sound.SampleRate(rate)
		add(choice(m, "arate", lang.T("采样率"), rates, mapped(rates, kilohertz), now, func(r int) {
			m.compressSound(func(s *compress.Sound) { s.Rate = pick(r == top, 0, r) })
		}), pick(now == rate, lang.T("同源"), lang.F("源 %s", kilohertz(rate))))
	}
	if others := slices.DeleteFunc(slices.Clone(tracks), func(t string) bool { return t == chosen }); method != project.SoundOnly && len(others) > 0 {
		add(m.attachRow(others, sound), "")
		items[len(items)-1].note = m.attachNote(others, sound)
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
	var peak float64
	var err error
	if chosen == project.Mix {
		if peak, err = render.MixPeak(background, p, mix); peak > 0 {
			peak = min(peak, project.TargetPeak) // 混音超过 0 dB 时会自动压低
		}
	} else {
		peak, err = p.PeakAfter(background, chosen)
	}
	clipping := peak > 0.05 && !(sound != nil && sound.Float())
	add(row{id: "peak", label: lang.T("输出峰值"), value: fullScale(peak), tone: pick(clipping, "amber", "mint"), noteTone: "amber"}, pick(clipping, lang.T("削波"), ""))
	return items, err
}

// attached 是附带的音轨。
func (m *model) attached(others []string) []string {
	return slices.DeleteFunc(slices.Clone(others), func(t string) bool { return !contains(m.p.Export.Attach, t) })
}

func (m *model) attachRow(others []string, sound *compress.Sound) row {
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

func (m *model) attachNote(others []string, sound *compress.Sound) string {
	if now := m.attached(others); len(now) == 1 {
		if c := render.Copied(m.p, now[0], m.target(), sound); c != nil {
			return lang.T("复制") + " · " + strings.Join(soundFormat(c.Sound()), " · ")
		}
	}
	return ""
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
	if _, err := render.Summary(background, p, output, o); err != nil { // 检查设置
		return "", err
	}
	size, err := render.Sizes(background, p, output, o)
	if err != nil {
		return "", err
	}
	parts := []string{lang.F("约 %s", render.ShowSize(size.Film))}
	if o.Video != nil && compress.Hardware() {
		source, err := render.Source(background, p)
		if err != nil {
			return "", err
		}
		seconds, err := render.EncodeTime(background, p, o.Start, min(o.End, p.End()), o.Video.Media(source).Video(), o.Fast)
		if err != nil {
			return "", err
		}
		parts = append(parts, pick(seconds >= 90, lang.F("约 %d 分钟", number.Int(seconds/60)), lang.F("约 %d 秒", max(1, number.Int(seconds)))))
	}
	if size.Temporary >= 1e8 {
		parts = append(parts, lang.F("临时文件 %s", render.ShowSize(size.Temporary)))
	}
	tone := "secondary"
	if free, ok := render.FreeSpace(output); ok {
		parts = append(parts, lang.F("可用 %s", render.ShowSize(free)))
		tone = pick(free < size.Film+size.Temporary, "amber", tone)
	}
	return m.theme.paint(tone, strings.Join(parts, " · ")), nil
}

// ---- 改设置 ----

func plain() compress.Sound {
	s := compress.DefaultSound()
	s.Codec = "pcm"
	return s
}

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

func (m *model) useMethod(method string) {
	e := &m.p.Export
	e.Video, e.Sound = nil, nil
	switch method {
	case project.Copy:
		e.Format = or(m.containers[project.Copy], m.p.VideoFormat())
	case project.Encode:
		e.Format = m.containers[project.Encode]
		if m.p.HasVideo() {
			e.Video = new(m.video)
		}
		if len(m.p.Tracks()) > 0 {
			e.Sound = new(m.sound)
		}
	default:
		e.Format = "wav"
	}
	m.changed()
}

func (m *model) compressVideo(change func(*compress.Video)) error {
	v := m.video
	change(&v)
	if err := v.Check(); err != nil {
		return err
	}
	m.p.Export.Video = &v
	m.changed()
	return nil
}

func (m *model) compressSound(change func(*compress.Sound)) {
	s := m.sound
	if m.p.Export.Sound != nil {
		s = *m.p.Export.Sound
	} else if m.p.Method() == project.SoundOnly {
		s = plain()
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
	if info, err := os.Stat(path); err == nil && info.IsDir() {
		path = filepath.Join(path, filepath.Base(normal))
	}
	if ext := media.Ext(path); !contains(containers, strings.TrimPrefix(ext, ".")) && ext != ".wav" && ext != ".m4a" {
		return media.Errorf("不支持的扩展名 %s，可用 mkv、mp4、mov、wav、m4a", or(ext, lang.T("（空）")))
	}
	m.p.FollowOutput(path, &m.sound)
	if m.p.Format() == "wav" {
		m.p.Export.Video = nil
	}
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
	if err == nil && p.CutOnly() && o.Start == 0 && math.IsInf(o.End, 1) {
		err = media.Errorf("未设定范围，输出与源文件相同")
	}
	if err == nil {
		_, err = render.Summary(background, p, output, o) // 先发现设置错误，免得白问一次覆盖
	}
	if err != nil {
		m.fail(err)
		return
	}
	begin := func() {
		m.start(lang.T("导出"), func(ctx context.Context, j *job) (func(), error) {
			err := render.Export(ctx, p, render.Request{Options: o, Output: output, Overwrite: true, Force: true, Log: j.log, Run: media.Execute(j.progress)})
			return func() { m.exported(output) }, err
		})
	}
	enough := func() {
		if lack, err := render.Shortage(background, p, output, o); err != nil {
			m.fail(err)
		} else if lack != "" {
			m.confirm(lang.T("磁盘空间不够"), lack, lang.T("仍然导出"), begin)
		} else {
			begin()
		}
	}
	if _, err := os.Stat(output); err == nil {
		m.confirm(lang.T("文件已存在，是否覆盖？"), short(output), lang.T("覆盖"), enough)
	} else {
		enough()
	}
}
