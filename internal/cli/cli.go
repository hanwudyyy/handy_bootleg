// Package cli 是命令行。
package cli

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"math"
	"os"
	"os/exec"
	"os/signal"
	"slices"
	"strings"
	"sync"
	"syscall"

	"github.com/charmbracelet/x/ansi"
	"golang.org/x/term"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
	"handy_bootleg/internal/settings"
	"handy_bootleg/internal/temp"
	"handy_bootleg/internal/tui"
)

// Main 执行一条命令，返回退出码：0 完成，1 出错，2 命令写错，130 取消。
func Main(args []string) int {
	lang.Use(cmp.Or(os.Getenv("BOOTLEG_LANG"), settings.Language()))
	a := &app{live: term.IsTerminal(int(os.Stderr.Fd()))}
	commands := a.commands()
	if len(args) == 0 && term.IsTerminal(int(os.Stdin.Fd())) && term.IsTerminal(int(os.Stdout.Fd())) {
		return screen()
	}
	if len(args) == 0 || args[0] == "-h" || args[0] == "--help" {
		fmt.Print(overview(commands))
		if len(args) == 0 {
			return 2
		}
		return 0
	}
	i := slices.IndexFunc(commands, func(c *command) bool { return c.name == args[0] })
	if i < 0 {
		fmt.Fprintf(os.Stderr, lang.T("错误：没有 %s 这条命令，bootleg -h 查看全部命令\n"), args[0])
		return 2
	}
	c := commands[i]
	if err := c.parse(slices.Clone(args[1:])); err == errHelp {
		fmt.Print(c.usage())
		return 0
	} else if err != nil {
		return wrong(c, err)
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	context.AfterFunc(ctx, stop) // 再按一次 Ctrl+C 就直接退出
	err := media.CheckTools()
	if err == nil {
		err = c.run(ctx)
	}
	a.progress(1, "")
	switch bad := (usageError{}); {
	case err == nil:
		return 0
	case ctx.Err() != nil:
		fmt.Fprintln(os.Stderr, lang.T("\n已取消"))
		return 130
	case errors.As(err, &bad):
		return wrong(c, err)
	}
	fmt.Fprintf(os.Stderr, lang.T("错误：%v\n"), err)
	return 1
}

// screen 打开全屏界面，退出后列出导出的文件。
func screen() int {
	err := media.CheckTools()
	if err == nil {
		var outputs []string
		outputs, err = tui.Run()
		for _, path := range outputs {
			fmt.Println(lang.T("输出    ") + path)
		}
	}
	if err != nil {
		fmt.Fprintf(os.Stderr, lang.T("错误：%v\n"), err)
		return 1
	}
	return 0
}

func wrong(c *command, err error) int {
	fmt.Fprintf(os.Stderr, lang.T("错误：%v\nbootleg %s -h 查看用法\n"), err, c.name)
	return 2
}

func overview(commands []*command) string {
	var out strings.Builder
	out.WriteString(lang.T("用法：bootleg 命令 [参数]\n\n现场录播无重编码音视频同步与剪辑。\n\n"))
	for _, c := range commands {
		fmt.Fprintf(&out, "  %-10s%s\n", c.name, lang.T(c.help))
	}
	out.WriteString(lang.T("\nbootleg 命令 -h 查看一条命令的用法\n"))
	return out.String()
}

// app 负责往终端里写字。
type app struct {
	live  bool // 错误输出是终端，可以显示进度
	mu    sync.Mutex
	shown string // 正显示着的进度
}

func (a *app) printf(format string, args ...any) {
	a.progress(1, "")
	fmt.Println(lang.F(format, args...))
}

func (a *app) log(text string) { a.printf("%s", text) }

// progress 在同一行里更新进度，做完就擦掉。
func (a *app) progress(fraction float64, step string) {
	if !a.live {
		return
	}
	text := ""
	if fraction < 1 {
		text = fmt.Sprintf("%s %d%%", step, int(fraction*100))
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if text != a.shown {
		a.shown = text
		fmt.Fprint(os.Stderr, "\r\x1b[K"+text)
	}
}

func (a *app) report(step string) project.Report {
	return project.Report{Log: a.log, Progress: func(fraction float64) { a.progress(fraction, step) }}
}

func (a *app) request(output string, start, end *float64, overwrite, dryRun, force bool) render.Request {
	r := render.Request{Output: output, Overwrite: overwrite, DryRun: dryRun, Force: force, Log: a.log, Run: media.Execute(a.progress)}
	r.Start, r.End = or(start, 0), or(end, math.Inf(1))
	return r
}

func or[T any](value *T, other T) T {
	if value == nil {
		return other
	}
	return *value
}

// play 打开播放窗口，等它关闭。
func play(ctx context.Context, player []string) error {
	cmd := exec.CommandContext(ctx, player[0], player[1:]...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	cmd.Run() // 窗口怎么关的都不算出错
	return ctx.Err()
}

// clock 是精确到毫秒的时刻。
func clock(seconds float64) string {
	ms, sign := number.Int(seconds*1000), ""
	if ms < 0 {
		ms, sign = -ms, "-"
	}
	return fmt.Sprintf("%s%02d:%02d:%02d.%03d", sign, ms/3600000, ms/60000%60, ms/1000%60, ms%1000)
}

const timeMeta = "TIME"

// written 是写出文件的命令共有的参数。
type written struct {
	output            string
	start, end        *float64
	overwrite, dryRun bool
}

func (w *written) add(c *command, about, origin string) {
	c.option("-o --output", "FILE", about, one(&w.output, text))
	c.option("--start", timeMeta, lang.F("起始时间，以%s为准", lang.T(origin)), given(&w.start, project.ParseTime))
	c.option("--end", timeMeta, lang.F("结束时间，以%s为准", lang.T(origin)), given(&w.end, project.ParseTime))
	c.toggle("--dry-run", "只计算并打印 ffmpeg 命令", &w.dryRun)
	c.toggle("-y --overwrite", "覆盖已有输出文件", &w.overwrite)
}

func (a *app) commands() []*command {
	return []*command{a.info(), a.cut(), a.sync(), a.create(), a.addFiles(), a.clip(), a.show(), a.wave(), a.level(),
		a.switchVideo(), a.gap(), a.picture(), a.preview(), a.export()}
}

func (a *app) info() *command {
	c := &command{name: "info", help: "查看媒体轨道信息"}
	var files []string
	c.place("FILE", "视频或录音文件", all(&files)).several()
	c.run = func(ctx context.Context) error {
		for _, f := range files {
			if media.Ext(f) == ".toml" {
				if err := a.showProject(ctx, f); err != nil {
					return err
				}
				continue
			}
			m, err := media.Probe(ctx, f)
			if err != nil {
				return err
			}
			a.printInfo(m)
		}
		return nil
	}
	return c
}

func (a *app) printInfo(m *media.Media) {
	a.printf("%s\n  容器  %s\n  时长  %s", m.Path, m.Format, clock(m.Duration))
	for i := range m.Streams {
		s := &m.Streams[i]
		parts := []string{s.CodecName}
		if s.CodecName == "" {
			parts[0] = lang.T("未知编码")
		}
		switch s.CodecType {
		case "video":
			parts = append(parts, fmt.Sprintf("%dx%d", s.Width, s.Height))
			if s.PixelFormat != "" {
				parts = append(parts, s.PixelFormat)
			}
			if rate := s.FrameRate(); rate != 0 {
				parts = append(parts, fmt.Sprintf("%.3f fps", rate))
			}
			if s.Disposition["attached_pic"] != 0 {
				parts = append(parts, lang.T("封面图"))
			}
		case "audio":
			parts = append(parts, s.SampleRate+" Hz", lang.F("%d 声道", s.Channels))
			if bits := s.Depth(); bits != 0 {
				parts = append(parts, fmt.Sprintf("%d bit", bits))
			}
		}
		if s.BitRate != "" {
			parts = append(parts, fmt.Sprintf("%d kb/s", int(s.Bits())/1000))
		}
		a.printf("  #%d %-8s %s", i, s.CodecType, strings.Join(parts, ", "))
	}
}

func (a *app) cut() *command {
	c := &command{name: "cut", help: "按关键帧无损裁剪"}
	var video string
	var w written
	c.place("VIDEO", "视频文件", one(&video, text))
	w.add(c, "输出路径（.mkv / .mp4 / .mov）", "原视频")
	c.run = func(ctx context.Context) error {
		m, err := media.Probe(ctx, video)
		if err != nil {
			return err
		}
		if m.Video() != nil && w.start == nil && w.end == nil {
			return media.Errorf("请填写要保留的开始或结束时间（--start、--end）")
		}
		return render.Cut(ctx, m, a.request(w.output, w.start, w.end, w.overwrite, w.dryRun, false))
	}
	return c
}

func (a *app) sync() *command {
	c := &command{name: "sync", help: "对齐外部录音并合并，默认无损"}
	var s render.SyncRequest
	var w written
	var e encoding
	force := false
	c.place("VIDEO", "视频文件", one(&s.Video, text))
	c.place("AUDIO", "录音文件", one(&s.Audio, text))
	w.add(c, "输出路径，默认 .mov；.wav、.flac、.m4a 只要声音", "原视频")
	c.option("--offset", "MS", "手动指定偏移（毫秒）；正值 = 录音比视频晚开始", given(&s.Offset, decimal))
	c.toggle("--fix-drift", "漂移现在总会修正，保留这个参数只为兼容以前的命令", &s.FixDrift)
	c.toggle("--keep-original", "保留原声为第二音轨", &s.KeepOriginal)
	c.toggle("--force", "置信度低，或磁盘空间不够时仍然继续", &force)
	e.add(c)
	c.run = func(ctx context.Context) error {
		s.Adjust = e.apply
		return render.Sync(ctx, s, a.request(w.output, w.start, w.end, w.overwrite, w.dryRun, force))
	}
	return c
}

func (a *app) preview() *command {
	c := &command{name: "preview", help: "工程：弹窗预览合成效果"}
	var s sound
	at, check := 0.0, false
	var duration *float64
	s.add(c)
	c.option("--at", timeMeta, "从哪里开始", one(&at, project.ParseTime))
	c.option("--duration", timeMeta, "播放多长，默认到结尾；没有安装 mpv 时默认 30 秒", given(&duration, project.ParseTime))
	c.toggle("--check", "检查对齐：开头、中间、结尾各听几秒，左耳原声、右耳录音（用 --audio 选机位）", &check)
	c.run = func(ctx context.Context) error {
		p, err := open(ctx, s.path)
		if err != nil {
			return err
		}
		if !check && render.HasWindow() {
			o, err := s.options(p)
			if err != nil {
				return err
			}
			o.Start, o.End = at, at+or(duration, math.Inf(1))
			return render.Watch(ctx, p, o, a.log)
		}
		folder, done, err := temp.Space(p.Folder())
		if err != nil {
			return err
		}
		defer done()
		var player []string
		if check {
			player, err = render.Check(ctx, p, folder, or(s.audio, ""), nil, a.log)
		} else {
			r := a.request("", nil, nil, false, false, false)
			if r.Options, err = s.options(p); err == nil {
				player, err = render.Preview(ctx, p, folder, at, or(duration, 30), r)
			}
		}
		if err != nil {
			return err
		}
		return play(ctx, player)
	}
	return c
}

func (a *app) export() *command {
	c := &command{name: "export", help: "工程：导出成片", note: "没写的参数用工程里保存的设置（在界面的导出页调整）；写了的只管这一次。"}
	var s sound
	var w written
	var e encoding
	var attach []string
	var force, merge bool
	s.add(c)
	c.option("--attach", "TRACK", "附带的其他音轨，可在播放器里切换；none 为不附带", all(&attach)).several().
		only(append(slices.Clone(project.AllTracks), "none")...)
	w.add(c, "输出路径，默认在工程旁边（.mov / .mkv / .mp4；.wav、.flac、.m4a 只要声音）", "时间线")
	c.toggle("--merge", "从第一段开头到最后一段结尾导出成一个文件", &merge)
	c.toggle("--force", "磁盘空间不够时仍然继续", &force)
	e.add(c)
	c.run = func(ctx context.Context) error {
		p, err := open(ctx, s.path)
		if err != nil {
			return err
		}
		if w.output != "" {
			p.FollowOutput(w.output, nil)
		}
		if err := e.apply(p); err != nil {
			return err
		}
		o, err := s.options(p)
		if err != nil {
			return err
		}
		if attach != nil {
			o.Attach = attach
			if slices.Equal(attach, []string{"none"}) {
				o.Attach = nil
			}
		}
		o.Start, o.End = or(w.start, o.Start), or(w.end, o.End)
		if w.output == "" {
			w.output = p.DefaultOutput()
		}
		if err := p.MeasureAll(ctx, a.report(lang.T("测量"))); err != nil {
			return err
		}
		split := p.Split() && !merge && w.start == nil && w.end == nil
		summary := render.Summary
		if split {
			summary = render.PicksSummary
		}
		rows, err := summary(ctx, p, w.output, o)
		if err != nil {
			return err
		}
		width := 8
		if split {
			width = 0
			for _, row := range rows {
				width = max(width, ansi.StringWidth(row.Name)+2)
			}
		} else if lang.Now() == lang.English {
			width = 12
		}
		for _, row := range rows {
			a.printf("%s%s%s", row.Name, strings.Repeat(" ", max(0, width-ansi.StringWidth(row.Name))), row.Text)
		}
		r := a.request(w.output, nil, nil, w.overwrite, w.dryRun, force)
		r.Options = o
		if split {
			_, err := render.ExportPicks(ctx, p, r)
			return err
		}
		return render.Export(ctx, p, r)
	}
	return c
}

// open 打开工程，并确认全部文件都有位置。
func open(ctx context.Context, path string) (*project.Project, error) {
	p, err := project.Load(ctx, path)
	if err != nil {
		return nil, err
	}
	return p, p.Check()
}
