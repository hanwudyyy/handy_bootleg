package tui

import (
	"context"
	"fmt"
	"os/exec"
	"sync"
	"syscall"

	"charm.land/bubbles/v2/spinner"
	tea "charm.land/bubbletea/v2"

	"handy_bootleg/internal/desktop"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
	"handy_bootleg/internal/temp"
)

// job 是一项后台任务。进度和消息先记在这里，界面每一帧来取。
type job struct {
	label    string
	cancel   context.CancelFunc
	done     chan struct{}
	mu       sync.Mutex
	step     string
	fraction float64
	logs     []string
}

type finished struct {
	then      func() // 做完后在界面里执行
	err       error
	cancelled bool // 没做完是因为用户取消
}

func (j *job) log(text string) {
	j.mu.Lock()
	defer j.mu.Unlock()
	j.logs = append(j.logs, text)
}

func (j *job) progress(fraction float64, step string) {
	j.mu.Lock()
	defer j.mu.Unlock()
	j.fraction, j.step = fraction, step
}

func (j *job) report() project.Report {
	return project.Report{Log: j.log, Progress: func(fraction float64) { j.progress(fraction, "") }}
}

func (j *job) title() string {
	j.mu.Lock()
	defer j.mu.Unlock()
	text := j.label
	if j.step != "" {
		text += "  " + j.step
	}
	if j.fraction >= 0.9995 { // 画面和声音都写完了，ffmpeg 还在整理文件
		text = lang.F("%s（收尾）", text)
	}
	return text
}

// start 在后台执行 work；它返回的函数做完后在界面里执行。work 不能碰 m 里会变的东西。
func (m *model) start(label string, work func(ctx context.Context, j *job) (func(), error)) {
	ctx, cancel := context.WithCancel(background)
	j := &job{label: label, cancel: cancel, done: make(chan struct{})}
	m.job = j
	m.newBar()
	result := make(chan tea.Msg, 1)
	go func() {
		defer close(j.done)
		var out finished
		defer func() {
			if r := recover(); r != nil { // 界面不能因为后台异常而崩溃
				out = finished{err: fmt.Errorf(lang.T("意外错误：%v"), r)}
			}
			out.cancelled = out.err != nil && ctx.Err() != nil
			cancel()
			result <- out
		}()
		out.then, out.err = work(ctx, j)
	}()
	m.run(m.spinner.Tick)
	m.run(func() tea.Msg { return <-result })
}

// advance 取来新的进度和消息。
func (m *model) advance(msg spinner.TickMsg) {
	var cmd tea.Cmd
	if m.spinner, cmd = m.spinner.Update(msg); cmd == nil { // 换外观之前的那个
		return
	}
	m.run(cmd)
	m.collect()
	m.job.mu.Lock()
	defer m.job.mu.Unlock()
	if m.job.fraction != m.bar.Percent() {
		m.run(m.bar.SetPercent(m.job.fraction))
	}
}

func (m *model) collect() {
	m.job.mu.Lock()
	defer m.job.mu.Unlock()
	for _, text := range m.job.logs {
		m.say(text)
	}
	m.job.logs = nil
}

func (m *model) finish(f finished) {
	m.collect()
	label := m.job.label
	m.job = nil
	switch {
	case m.quitting:
		m.run(tea.Quit)
	case f.cancelled:
		m.say(lang.T("已取消"))
		m.refresh()
	case f.err != nil:
		m.fail(f.err)
		if label == lang.T("导出") {
			desktop.Notify(lang.T("导出没有完成"))
		}
		m.refresh() // 没做成的设置要恢复原样
	default:
		f.then()
	}
}

// ---- 预览 ----

// player 是播放窗口。
type player struct {
	cmd  *exec.Cmd
	done chan struct{}
}

// play 打开播放窗口；测试时换掉。
var play = func(command []string) *player {
	p := &player{exec.Command(command[0], command[1:]...), make(chan struct{})}
	if p.cmd.Start() != nil {
		return nil
	}
	go func() {
		p.cmd.Wait()
		close(p.done)
	}()
	return p
}

func (m *model) stopPlayer() {
	if m.player != nil {
		m.player.cmd.Process.Signal(syscall.SIGTERM)
		<-m.player.done
		m.player = nil
	}
}

// previewFolder 关掉正在放的，返回放预览文件的文件夹。
func (m *model) previewFolder() (string, error) {
	m.stopPlayer()
	if m.clean == nil {
		folder, clean, err := temp.Space(m.p.Folder())
		if err != nil {
			return "", err
		}
		m.folder, m.clean = folder, clean
	}
	return m.folder, nil
}

// listen 是空格：文件页试听选中录音的对齐，其他情况从光标处播放、暂停。
func (m *model) listen() {
	if m.page == filesPage && len(m.p.Files()) == 0 {
		return
	}
	if m.page == filesPage && m.ready && m.clip != nil && !m.clip.IsVideo() && len(m.originals()) > 0 {
		m.check()
	} else {
		m.preview()
	}
}

func (m *model) originals() (out []string) {
	for _, t := range m.p.Tracks() {
		if project.IsOriginal(t) {
			out = append(out, t)
		}
	}
	return out
}

// preview 用常驻的播放窗口；没有 mpv 时渲染 30 秒再放。
func (m *model) preview() {
	if render.HasWindow() {
		m.watch()
		return
	}
	if m.busy() {
		return
	}
	if !m.ready {
		m.say(lang.T("未对齐"))
		return
	}
	if len(m.p.Tracks()) == 0 {
		m.fail(media.Errorf("没有音频，无法预览"))
		return
	}
	o, err := render.OptionsOf(m.p)
	if err != nil {
		m.fail(err)
		return
	}
	at := m.cursor
	if m.page == filesPage && m.clip != nil {
		at = m.clip.Position
	}
	p := m.p.Clone()
	at = max(0, min(at, p.End()-1))
	folder, err := m.previewFolder()
	if err != nil {
		m.fail(err)
		return
	}
	m.start(lang.T("预览"), func(ctx context.Context, j *job) (func(), error) {
		command, err := render.Preview(ctx, p, folder, at, 30, render.Request{
			Options: render.Options{Audio: o.Audio, Mix: o.Mix, Fill: o.Fill}, Log: j.log, Run: media.Execute(j.progress)})
		return func() { m.player = play(command) }, err
	})
}

// check 试听对齐：文件页听选中的文件，电平页听选中的机位，其他页听要导出的机位。
func (m *model) check() {
	if m.busy() {
		return
	}
	if !m.ready {
		m.say(lang.T("未对齐"))
		return
	}
	p, track := m.p.Clone(), pick(m.page == levelPage, m.track, "")
	var only *project.Clip
	for i, c := range m.p.Files() {
		if m.page == filesPage && c == m.clip {
			only = p.Files()[i]
		}
	}
	folder, err := m.previewFolder()
	if err != nil {
		m.fail(err)
		return
	}
	if m.live.window != nil {
		m.live.window.Play(false)
	}
	m.start(lang.T("试听对齐"), func(ctx context.Context, j *job) (func(), error) {
		command, err := render.Check(ctx, p, folder, track, only, j.log)
		return func() { m.player = play(command) }, err
	})
}
