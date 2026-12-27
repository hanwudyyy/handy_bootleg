package cli

import (
	"cmp"
	"context"
	"math"
	"os"
	"slices"
	"strconv"
	"strings"

	"golang.org/x/term"

	"handy_bootleg/internal/findings"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/settings"
	"handy_bootleg/internal/wave"
)

// projectPath 是工程命令的第一个参数。
func (c *command) projectPath() *string {
	path := new(string)
	c.place("PROJECT", "工程文件", one(path, text))
	return path
}

func (a *app) create() *command {
	c := &command{name: "new", help: "对齐全部文件并建立工程"}
	var sources project.Sources
	overwrite := false
	path := c.projectPath()
	c.place("FILE", "全部视频和录音，自动判断是第几路视频、第几个机位", all(&sources.Auto)).several().maybe()
	c.option("--video", "FILE", "不用自动判断时，直接指定各段视频", all(&sources.Videos[0])).several()
	c.option("--mic1", "FILE", "直接指定机位1 的录音文件", all(&sources.Mics[0])).several()
	c.option("--mic2", "FILE", "机位2 的录音文件；还有 --mic3、--mic4", all(&sources.Mics[1])).several()
	c.option("--video2", "FILE", "另一台相机同时拍的视频；还有 --video3、--video4", all(&sources.Videos[1])).several()
	for i := 2; i < project.Lanes; i++ {
		c.option("--mic"+strconv.Itoa(i+1), "FILE", "", all(&sources.Mics[i])).several()
		c.option("--video"+strconv.Itoa(i+1), "FILE", "", all(&sources.Videos[i])).several()
	}
	c.toggle("-y --overwrite", "覆盖已有工程", &overwrite)
	c.run = func(ctx context.Context) error {
		p, err := project.Create(ctx, *path, sources, overwrite, a.report(lang.T("对齐")))
		if err != nil {
			return err
		}
		if err := a.printResult(ctx, p); err != nil {
			return err
		}
		settings.Remember(*path)
		return nil
	}
	return c
}

func (a *app) addFiles() *command {
	c := &command{name: "add", help: "工程：添加文件并重新对齐"}
	path := c.projectPath()
	var files []string
	c.place("FILE", "视频或录音文件", all(&files)).several()
	c.run = func(ctx context.Context) error {
		p, err := project.Load(ctx, *path)
		if err != nil {
			return err
		}
		for _, f := range files {
			if _, err := p.Add(ctx, f); err != nil {
				return err
			}
		}
		if err := p.Realign(ctx, a.report(lang.T("对齐"))); err != nil {
			return err
		}
		return a.keep(ctx, p)
	}
	return c
}

// keep 保存工程，再列出内容。
func (a *app) keep(ctx context.Context, p *project.Project) error {
	if err := p.Save(); err != nil {
		return err
	}
	return a.printResult(ctx, p)
}

func (a *app) clip() *command {
	c := &command{name: "clip", help: "工程：改一个文件的归属、位置，或移出工程"}
	path := c.projectPath()
	var file string
	var track *string
	var at *float64
	remove := false
	c.place("FILE", "文件名，可以不写扩展名", one(&file, text))
	c.option("--track", "TRACK", "属于第几路视频、第几个机位", given(&track, text)).
		only(slices.Concat([]string{"video1"}, project.VideoNames[1:], project.Mics)...)
	c.option("--position", timeMeta, "在时间线上的位置；早于开头的写成 --position=-0:05", given(&at, position))
	c.toggle("--remove", "移出工程，不删除文件", &remove)
	c.run = func(ctx context.Context) error {
		p, err := project.Load(ctx, *path)
		if err != nil {
			return err
		}
		x, err := p.Find(file)
		if err != nil {
			return err
		}
		if remove == (track != nil || at != nil) {
			return media.Errorf("请指定 --track、--position，或单独用 --remove")
		}
		if remove {
			if len(p.Files()) == 1 {
				return media.Errorf("这是工程里最后一个文件，不能移除")
			}
			p.Remove(x)
		}
		if track != nil {
			if strings.HasPrefix(*track, "video") != x.IsVideo() {
				kind := lang.T("录音")
				if x.IsVideo() {
					kind = lang.T("视频")
				}
				return media.Errorf("%s 是%s，不能放到 %s", x.Name(), kind, *track)
			}
			p.Move(x, int((*track)[len(*track)-1]-'1'))
		}
		if at != nil {
			x.Place(*at)
		}
		return a.keep(ctx, p)
	}
	return c
}

func (a *app) show() *command {
	c := &command{name: "show", help: "工程：查看时间线、空档、电平和爆音"}
	path := c.projectPath()
	c.run = func(ctx context.Context) error { return a.showProject(ctx, *path) }
	return c
}

func (a *app) showProject(ctx context.Context, path string) error {
	p, err := project.Load(ctx, path)
	if err != nil {
		return err
	}
	return a.printProject(ctx, p)
}

func (a *app) wave() *command {
	c := &command{name: "wave", help: "工程：在终端里看波形"}
	path := c.projectPath()
	var track *string
	var from, to *float64
	c.option("--track", "TRACK", "默认显示全部音轨", given(&track, text)).only(project.AllTracks...)
	c.option("--start", timeMeta, "起始时间", given(&from, project.ParseTime))
	c.option("--end", timeMeta, "结束时间", given(&to, project.ParseTime))
	c.run = func(ctx context.Context) error {
		p, err := open(ctx, *path)
		if err != nil {
			return err
		}
		start, end := or(from, 0), min(or(to, p.End()), p.End())
		if start >= end {
			return media.Errorf("时间范围无效：起点必须早于终点")
		}
		tracks := p.Tracks()
		if track != nil {
			if !slices.Contains(tracks, *track) {
				return media.Errorf("工程里没有音轨 %s", *track)
			}
			tracks = []string{*track}
		}
		if err := p.MeasureAll(ctx, a.report(lang.T("测量"))); err != nil {
			return err
		}
		for _, t := range tracks {
			lines, err := wave.Draw(ctx, p, t, start, end, max(20, min(200, columns()-3)))
			if err != nil {
				return err
			}
			a.printf("%s %s\n%s", lang.T(project.TrackNames[t]), t, strings.Join(lines, "\n"))
		}
		a.printf("! 爆音   | 文件接缝")
		return nil
	}
	return c
}

// columns 是终端的宽度。
func columns() int {
	if n, _ := strconv.Atoi(os.Getenv("COLUMNS")); n > 0 {
		return n
	}
	if width, _, err := term.GetSize(int(os.Stdout.Fd())); err == nil && width > 0 {
		return width
	}
	return 80
}

func (a *app) level() *command {
	c := &command{name: "level", help: "工程：调整一条音轨的电平与左右平衡"}
	path := c.projectPath()
	var track string
	var change project.Adjustment
	c.place("TRACK", "音轨", one(&track, text)).only(project.AllTracks...)
	c.option("--gain", "DB|auto", "整轨增益；auto 把最高峰值调到 -1 dB", func(values []string) error {
		if change.AutoGain = values[0] == "auto"; change.AutoGain {
			return nil
		}
		return given(&change.Gain, decimal)(values)
	})
	c.option("--balance", "HOW", "auto 按平均响度降低较响的一侧", func(values []string) error {
		change.AutoBalance, change.NoBalance = values[0] == "auto", values[0] == "off"
		return nil
	}).only("auto", "off")
	c.option("--left", "DB", "左声道增减", given(&change.Left, decimal))
	c.option("--right", "DB", "右声道增减", given(&change.Right, decimal))
	c.option("--declip", "", "修复爆音（较慢）", func([]string) error { change.Declip = new(true); return nil })
	c.option("--no-declip", "", "取消修复爆音", func([]string) error { change.Declip = new(false); return nil })
	c.run = func(ctx context.Context) error {
		p, err := open(ctx, *path)
		if err != nil {
			return err
		}
		if change == (project.Adjustment{}) {
			return media.Errorf("请指定 --gain、--balance、--left、--right 或 --declip")
		}
		// 先把需要的测量一次做完，这样能显示进度
		if change.Declip != nil {
			p.Levels[track].Declip = *change.Declip
		}
		if err := p.MeasureAll(ctx, a.report(lang.T("测量"))); err != nil {
			return err
		}
		if err := p.Adjust(ctx, track, change); err != nil {
			return err
		}
		if err := p.Save(); err != nil {
			return err
		}
		return a.printLevel(ctx, p, track)
	}
	return c
}

func (a *app) switchVideo() *command {
	c := &command{name: "switch", help: "工程：有几路视频时，从某个时间起改用另一路画面"}
	path := c.projectPath()
	at, video, remove := 0.0, 0, false
	c.place(timeMeta, "从哪里开始，会挪到最近的关键帧", one(&at, project.ParseTime))
	c.place("VIDEO", "第几路视频", one(&video, integer)).maybe().only("1", "2", "3", "4")
	c.toggle("--remove", "取消这个时间生效的切换", &remove)
	c.run = func(ctx context.Context) error {
		if remove == (video != 0) {
			return usage("请指定第几路视频，或单独用 --remove")
		}
		p, err := open(ctx, *path)
		if err != nil {
			return err
		}
		if len(p.Lanes()) < 2 {
			return media.Errorf("这个工程只有一路视频，没有可以切换的画面")
		}
		if remove {
			i := p.CutAt(at)
			if i < 0 {
				return media.Errorf("这个时间没有切换点")
			}
			start := p.Cuts[i].Start
			p.Unswitch(at)
			a.printf("已取消 %s 的切换", clock(start))
		} else {
			start, err := p.Switch(ctx, at, video)
			if err != nil {
				return err
			}
			a.printf("%s 起用视频%d", clock(start), video)
		}
		if err := p.Save(); err != nil {
			return err
		}
		return a.printScenes(ctx, p)
	}
	return c
}

func (a *app) gap() *command {
	c := &command{name: "gap", help: "工程：设置画面空档显示什么"}
	path := c.projectPath()
	number, image, black := 0, "", false
	c.place("N", "第几个空档；省略表示全部", one(&number, func(value string) (int, error) {
		n, err := integer(value)
		if err == nil && n < 1 {
			err = lang.Error("空档从 1 开始编号")
		}
		return n, err
	})).maybe()
	c.option("--image", "FILE", "显示图片", one(&image, text))
	c.toggle("--black", "显示黑场", &black)
	c.run = func(ctx context.Context) error {
		if black == (image != "") {
			return usage("请指定 --image 或 --black 其中一个")
		}
		p, err := open(ctx, *path)
		if err != nil {
			return err
		}
		if !p.HasVideo() {
			return media.Errorf("这个工程没有视频，请用 bootleg picture 设置画面")
		}
		if err := p.SetGap(ctx, image, number); err != nil {
			return err
		}
		if err := p.Save(); err != nil {
			return err
		}
		where := lang.T("全部空档")
		if number != 0 {
			where = lang.F("第 %d 个空档", number)
		}
		a.printf("已设置%s：%s", where, cmp.Or(image, lang.T("黑场")))
		return nil
	}
	return c
}

func (a *app) picture() *command {
	c := &command{name: "picture", help: "工程：没有视频时，设置从某个时间起显示的画面"}
	path := c.projectPath()
	at, image, black, remove := 0.0, "", false, false
	c.option("--at", timeMeta, "从哪里开始显示（默认开头）", one(&at, project.ParseTime))
	c.option("--image", "FILE", "显示图片，直到下一张", one(&image, text))
	c.toggle("--black", "显示黑场", &black)
	c.toggle("--remove", "取消从这里开始的画面，上一张延续下来", &remove)
	c.run = func(ctx context.Context) error {
		if count := len(slices.DeleteFunc([]bool{image != "", black, remove}, func(b bool) bool { return !b })); count != 1 {
			return usage("请指定 --image、--black 或 --remove 其中一个")
		}
		p, err := open(ctx, *path)
		if err != nil {
			return err
		}
		if p.HasVideo() {
			return media.Errorf("这个工程有视频，请用 bootleg gap 设置画面空档")
		}
		if remove {
			i := slices.IndexFunc(p.Pictures, func(x project.Picture) bool { return math.Abs(x.Start-at) < 0.05 })
			if i < 0 || at < 0.05 {
				return media.Errorf("这个时间没有换画面，或者它是开头的画面，不能取消")
			}
			p.Pictures = slices.Delete(p.Pictures, i, i+1)
		} else if err := p.ChangePicture(at, image); err != nil {
			return err
		}
		if err := p.Save(); err != nil {
			return err
		}
		return a.printPictures(ctx, p)
	}
	return c
}

// ---- 列出工程的内容 ----

func (a *app) printResult(ctx context.Context, p *project.Project) error {
	a.printf("工程    %s", p.Path)
	var missing []string
	for _, c := range p.Files() {
		if !c.Placed {
			missing = append(missing, c.Name())
		}
	}
	if len(missing) > 0 {
		a.printf("对不上  %s\n        填写位置：bootleg clip %s 文件名 --position 1:23.5", strings.Join(missing, lang.T("、")), p.Path)
		return nil
	}
	return a.printProject(ctx, p)
}

func (a *app) printProject(ctx context.Context, p *project.Project) error {
	if err := p.Check(); err != nil {
		return err
	}
	if err := p.MeasureAll(ctx, a.report(lang.T("测量"))); err != nil { // 先测量完，免得进度文字夹在表格中间
		return err
	}
	a.printf("%s    总长 %s", p.Path, clock(p.End()))
	if p.HasVideo() {
		a.printf("画面")
		if len(p.Formats()) > 1 {
			a.printf("  成片尺寸 %s（可选 %s）", p.ChosenSize(), strings.Join(p.Sizes(), lang.T("、")))
		}
	} else {
		a.printf("画面（没有视频，导出成视频时使用）")
		if err := a.printPictures(ctx, p); err != nil {
			return err
		}
	}
	if lanes := p.Lanes(); len(lanes) > 1 {
		for _, lane := range lanes {
			for _, c := range lane.Clips {
				a.printf("  视频%d  %s → %s  %s  %s", lane.Number, clock(max(0, c.Position)), clock(c.End()), c.Name(), c.Matching())
			}
		}
		a.printf("成片")
	}
	if err := a.printScenes(ctx, p); err != nil {
		return err
	}
	if len(p.Picks) > 0 {
		a.printf("选段")
		for i, k := range p.Picks {
			a.log(strings.TrimRight("  "+p.PickNumber(i)+"  "+clock(k.Start)+" → "+clock(k.End)+"  "+k.Name, " "))
		}
	}
	for _, track := range p.Tracks() {
		a.printf("%s %s", lang.T(project.TrackNames[track]), track)
		if project.IsMic(track) {
			for _, c := range p.Clips(track) {
				polarity := ""
				if c.Inverted {
					polarity = lang.T("  极性与相机相反")
				}
				a.printf("  %s → %s  %s  %s  漂移 %+.1f ppm%s", clock(c.ToTimeline(0)), clock(c.ToTimeline(c.Media.Duration)),
					c.Name(), c.Matching(), c.Drift*1e6+0, polarity)
			}
		}
		if err := a.printLevel(ctx, p, track); err != nil {
			return err
		}
	}
	a.printf("检查结果")
	found, err := findings.Collect(ctx, p)
	for _, f := range found {
		a.printf("  %s %s", f.Mark, f.Text)
	}
	return err
}

func (a *app) printPictures(ctx context.Context, p *project.Project) error {
	visuals, err := p.Visuals(ctx)
	for _, v := range visuals {
		a.printf("  %s → %s  %s", clock(v.Start), clock(v.End), findings.PictureName(v.Picture))
	}
	return err
}

// printScenes 列出成片依次是哪些画面和空档。
func (a *app) printScenes(ctx context.Context, p *project.Project) error {
	if !p.HasVideo() {
		return nil
	}
	type row struct {
		start, end float64
		text       string
	}
	var rows []row
	scenes, err := p.Scenes(ctx)
	if err != nil {
		return err
	}
	for _, s := range scenes {
		text := s.Clip.Name() + "  " + s.Clip.Matching()
		if len(p.Lanes()) > 1 {
			text = lang.F("视频%d %s", s.Video, s.Clip.Name())
		}
		rows = append(rows, row{s.Start, s.End, text})
	}
	gaps, err := p.Visuals(ctx)
	if err != nil {
		return err
	}
	for i, g := range gaps {
		rows = append(rows, row{g.Start, g.End, lang.F("空档 %d（%.1f 秒）：%s", i+1, g.End-g.Start, findings.PictureName(g.Picture))})
	}
	slices.SortStableFunc(rows, func(x, y row) int { return cmp.Compare(x.start, y.start) })
	for _, r := range rows {
		a.printf("  %s → %s  %s", clock(max(0, r.start)), clock(r.end), r.text)
	}
	return nil
}

func (a *app) printLevel(ctx context.Context, p *project.Project, track string) error {
	level := p.Levels[track]
	s, err := p.Summary(ctx, track)
	if err != nil {
		return err
	}
	after, err := p.PeakAfter(ctx, track)
	if err != nil {
		return err
	}
	repaired := ""
	if level.Declip {
		repaired = lang.T("，已修复爆音")
	}
	a.printf("  峰值 %s dB → %s dB（增益 %s，左 %s，右 %s%s）", project.Signed(project.DB(max(s.Peaks[0], s.Peaks[1]))),
		project.Signed(after), project.Signed(level.Gain), project.Signed(level.Left), project.Signed(level.Right), repaired)
	if math.Abs(s.Difference) >= 0.1 {
		side := lang.T("右")
		if s.Difference > 0 {
			side = lang.T("左")
		}
		a.printf("  %s声道原本响 %.1f dB", side, math.Abs(s.Difference))
	}
	if spots := s.Spots(); len(spots) > 0 {
		var shown []string
		for _, t := range spots[:min(8, len(spots))] {
			shown = append(shown, clock(max(0, t)))
		}
		more := ""
		if len(spots) > 8 {
			more = " …"
		}
		a.printf("  爆音 %d 处：%s%s", len(spots), strings.Join(shown, lang.T("、")), more)
	}
	return nil
}
