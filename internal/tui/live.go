package tui

import (
	"context"
	"maps"
	"slices"
	"time"

	tea "charm.land/bubbletea/v2"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

// live 是常驻的播放窗口和它跟到了哪里。
type live struct {
	window   *render.Window
	pressed  int           // 处理过几次在播放窗口里按 a
	stale    bool          // 工程改过，播放窗口还没有跟上
	updating chan struct{} // 正在后台更新，做完后关闭
	heard    [2]string     // 在播放窗口里按 a 选的：当时要导出的声音，改听的
}

// moves 是播放窗口里移动光标的键和秒数。
var moves = map[string]float64{"<": -0.2, ">": 0.2, ",": -1, ".": 1, "LEFT": -5, "RIGHT": 5, "Shift+LEFT": -30, "Shift+RIGHT": 30}

// followed 每 0.1 秒来一次，updated 是后台更新完了。
type (
	followed struct{ window *render.Window }
	updated  struct{ err error }
)

func (m *model) tick() {
	w := m.live.window
	m.run(tea.Tick(100*time.Millisecond, func(time.Time) tea.Msg { return followed{w} }))
}

// listening 是现在要听的声音：与导出相同，在播放窗口里按过 a 就用选的那个。
func (m *model) listening() (render.Options, error) {
	saved, err := render.OptionsOf(m.p)
	if err != nil {
		return saved, err
	}
	o := render.Options{Audio: saved.Audio, Fill: saved.Fill}
	tracks := m.p.Tracks()
	for _, t := range tracks {
		if i := slices.IndexFunc(m.p.Export.Mix, func(g project.Gain) bool { return g.Track == t }); i >= 0 {
			o.Mix = append(o.Mix, m.p.Export.Mix[i])
		}
	}
	if len(o.Mix) < 2 {
		o.Mix = nil
	}
	if heard := m.live.heard; heard[0] == m.p.Sound() && (contains(tracks, heard[1]) || heard[1] == project.Mix && o.Mix != nil) {
		o.Audio = heard[1]
	}
	return o, nil
}

// watch 从光标处播放、暂停；窗口一直开着。
func (m *model) watch() {
	w := m.live.window
	if w != nil && w.Alive() && !w.Paused() {
		w.Play(false)
		return
	}
	if m.busy() {
		return
	}
	if !m.ready {
		m.say(lang.T("未对齐"))
		return
	}
	o, err := m.listening()
	if err != nil {
		m.fail(err)
		return
	}
	at := m.cursor
	if c := m.clip; m.page == filesPage && c != nil && (at < c.Position || at >= c.ToTimeline(c.Media.Duration)) {
		at = c.Position
	}
	at = max(0, min(at, m.p.End()-1))
	folder, err := m.previewFolder()
	if err != nil {
		m.fail(err)
		return
	}
	if at != m.cursor {
		m.setCursor(at)
	}
	if w != nil && w.Alive() {
		w.Play(true)
		return
	}
	p := m.p.Clone()
	o.Start = at
	m.start(lang.T("预览"), func(ctx context.Context, j *job) (func(), error) {
		w, err := render.OpenWindow()
		if err != nil {
			return nil, err
		}
		if err = w.Show(ctx, p, folder, o); err == nil {
			err = w.Wait(ctx)
		}
		if err != nil {
			w.Close()
			return nil, err
		}
		j.window = w
		return func() {
			if m.live.window != nil { // 上一个窗口刚被关掉
				m.live.window.Close()
			}
			m.live.window, m.live.pressed, m.live.stale = w, 0, true
			w.Forward(append(slices.Collect(maps.Keys(moves)), "1", "2", "3", "4", "i", "o")...)
			w.Play(true)
			m.tick()
			m.say(render.WindowHelp())
		}, nil
	})
}

// follow 让光标跟上画面、让播放窗口跟上改动。
func (m *model) follow(w *render.Window) {
	if w != m.live.window {
		return
	}
	if !w.Alive() {
		w.Close()
		m.live.window = nil
		return
	}
	m.tick()
	if !m.ready { // 加了文件还没对齐
		if !w.Paused() {
			w.Play(false)
		}
		return
	}
	pressed := w.Presses()
	if (m.live.stale || pressed != m.live.pressed) && m.job == nil && m.live.updating == nil {
		m.live.stale = false
		if o, err := m.listening(); err == nil { // 混音还没设置完时先不变
			if pressed != m.live.pressed {
				m.live.pressed, o.Audio = pressed, render.NextSound(m.p, o)
				m.live.heard = [2]string{m.p.Sound(), o.Audio}
				w.Say(render.SoundName(o.Audio))
			}
			p, folder, done := m.p.Clone(), m.folder, make(chan struct{})
			m.live.updating = done
			m.run(func() tea.Msg {
				defer close(done)
				return updated{w.Show(background, p, folder, o)}
			})
		}
	}
	for len(m.dialogs) == 0 {
		k := w.Typed()
		if k == "" {
			break
		}
		m.typed(k)
	}
	// 正在选择或输入时光标不动，切换点才会落在打开选单时的位置
	if at, ok := w.Moved(); ok && len(m.dialogs) == 0 {
		m.showCursor(at)
	}
}

// typed 处理在播放窗口里按的键。
func (m *model) typed(k string) {
	switch seconds, move := moves[k]; {
	case !move && (k == "i" || k == "o"):
		m.trim(pick(k == "i", project.EdgeIn, project.EdgeOut))
	case !move:
		m.switchTo(int(k[0] - '0'))
	case abs(seconds) >= 5: // 方向键
		m.setCursor(m.cursor + seconds*m.scale())
	default:
		m.nudge(seconds)
	}
}

// closeLive 关闭播放窗口，等后台的更新做完。
func (m *model) closeLive() {
	if m.live.window != nil {
		m.live.window.Close()
	}
	if m.live.updating != nil {
		<-m.live.updating
	}
}
