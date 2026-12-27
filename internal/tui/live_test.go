package tui

import (
	"bufio"
	"encoding/json"
	"net"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

// mpv 是测试用的另一条管道：直接问真的播放窗口在做什么，也替用户在窗口里按键。画面和声音不送到屏幕和扬声器。
type mpv struct {
	*user
	socket string
}

func withWindow(t *testing.T, more ...string) *mpv {
	for _, folder := range filepath.SplitList(os.Getenv("PATH")) {
		if _, err := os.Stat(filepath.Join(folder, "mpv")); err == nil {
			d, _ := os.MkdirTemp("/tmp", "mpv-") // 管道的路径不能太长
			w, saved := &mpv{socket: filepath.Join(d, "s")}, render.WindowOptions
			render.HasWindow = func() bool { return true }
			render.WindowOptions = slices.Concat(saved, []string{"--vo=null", "--ao=null", "--force-window=no", "--input-ipc-server=" + w.socket}, more)
			t.Cleanup(func() {
				render.HasWindow, render.WindowOptions = func() bool { return false }, saved
				os.RemoveAll(d)
			})
			return w
		}
	}
	t.Skip("没有安装 mpv")
	return nil
}

func (w *mpv) call(command ...any) any {
	w.Helper()
	c, err := net.Dial("unix", w.socket)
	if err != nil {
		return nil
	}
	defer c.Close()
	line, _ := json.Marshal(map[string]any{"command": command, "request_id": 7})
	c.Write(append(line, '\n'))
	for lines := bufio.NewReader(c); ; {
		line, err := lines.ReadBytes('\n') // 播放列表可能有几百 KB
		if err != nil {
			return nil
		}
		var r struct {
			Data any
			ID   int `json:"request_id"`
		}
		if json.Unmarshal(line, &r) == nil && r.ID == 7 {
			return r.Data
		}
	}
}

func (w *mpv) time() float64 {
	x, _ := w.call("get_property", "time-pos").(float64)
	return x
}

func (w *mpv) get(name string) string {
	x, _ := w.call("get_property", name).(string)
	return x
}

// hears 是正在放的音轨；混音时是滤镜里用到的几条。
func (w *mpv) hears() string {
	tracks, _ := w.call("get_property", "track-list").([]any)
	var out []string
	for _, x := range tracks {
		t := x.(map[string]any)
		if title, ok := t["title"].(string); ok && t["type"] == "audio" && t["selected"] == true {
			out = append(out, title)
		}
	}
	return strings.Join(out, " ")
}

// until 让界面运行，直到 test 成立。
func (w *mpv) until(what string, test func() bool) {
	w.Helper()
	late := time.After(15 * time.Second)
	for !test() {
		select {
		case msg := <-w.msgs:
			w.receive(msg)
		case <-time.After(20 * time.Millisecond):
		case <-late:
			w.Fatalf("没有等到：%s（光标 %.3f，窗口 %.3f）", what, w.cursor, w.time())
		}
	}
}

// rest 让界面运行一会儿。
func (w *mpv) rest(ms int) {
	stop := time.Now().Add(time.Duration(ms) * time.Millisecond)
	w.until("", func() bool { return time.Now().After(stop) })
}

func TestCursorAndWindowFollowEachOther(t *testing.T) {
	w := withWindow(t)
	d := files(t)
	w.user = sit(t, 110, 32)
	w.align(d, "A.mp4", "B.mp4", "C.mp4", "1a.wav", "2.wav")
	w.goTo(timePage)
	w.setCursor(20)
	w.press("space")
	w.wait()
	window, folder := w.live.window, w.folder
	w.until("光标跟着播放", func() bool { return w.cursor > 20.5 })
	w.press("space")
	w.rest(400)
	stopped := w.cursor
	w.check(w.call("get_property", "pause") == true && abs(stopped-w.time()) < 0.01 && stopped < 24, "停在 %.3f，窗口在 %.3f", stopped, w.time())
	w.rest(300)
	w.check(w.cursor == stopped, "暂停后光标还在动")
	for _, at := range []float64{30, 41, 52.013, 55} { // 连续移动，只去最后一处
		w.setCursor(at)
	}
	w.until("窗口跳过去", func() bool { return abs(w.time()-55) < 0.1 })
	w.rest(300)
	w.check(w.cursor == 55 && abs(w.time()-55) < 0.1, "光标不应当取整到帧：%.4f", w.cursor)
	w.call("seek", 10, "absolute+exact") // 在播放窗口里跳转
	w.until("光标跟着窗口跳", func() bool { return abs(w.cursor-10) < 0.1 })
	w.press("space")
	w.setCursor(w.p.End()) // 放到结尾停住，再按从最后一秒开始
	over := func() bool { return w.call("get_property", "eof-reached") == true }
	w.until("放到结尾", over)
	w.rest(200)
	w.press("space")
	w.until("从最后一秒再放", func() bool { return !over() && w.call("get_property", "pause") == false })
	w.press("space")

	filter := func() string { raw, _ := json.Marshal(w.call("get_property", "af")); return string(raw) }
	before := filter()
	w.goTo(levelPage)
	w.p.Levels["mic1"].Gain -= 6
	w.save()
	w.until("改电平后声音跟着变", func() bool { return filter() != before })
	w.check(w.p.Sound() == "mic1" && w.hears() == "mic1", "听的是 %s", w.hears())
	w.call("keypress", "a")
	w.until("在窗口里按 a", func() bool { return w.hears() == "mic2" })
	w.p.Export.Audio = "original" // 换了要导出的声音，就听新选的
	w.save()
	w.until("换要导出的声音", func() bool { return w.hears() == "original" })
	w.p.Export.Audio, w.p.Export.Mix = project.Mix, []project.Gain{{Track: "mic1"}, {Track: "mic2", DB: -3}}
	w.save()
	w.until("混音", func() bool { return w.hears() == "mic1/0 mic2/0" })
	w.check(w.live.window == window && window.Alive(), "窗口应当一直是同一个")

	w.call("quit")
	w.until("窗口关闭", func() bool { return w.live.window == nil })
	w.press("space")
	w.wait()
	w.check(w.live.window.Alive() && w.live.window != window, "应当打开新窗口")
	window = w.live.window
	w.close()
	_, err := os.Stat(folder)
	w.check(!window.Alive() && os.IsNotExist(err), "窗口或预览文件还在")
	w.live.window, w.clean = nil, nil
}

func TestSwitchingWhilePlaying(t *testing.T) {
	w := withWindow(t)
	d := files(t)
	w.user = sit(t, 110, 32)
	w.align(d, "P.mp4", "A.mp4", "B.mp4", "C.mp4", "2.wav")
	w.check(len(w.p.Lanes()) == 2, "应当有两路视频")
	w.goTo(timePage)
	w.setCursor(33)
	w.press("space")
	w.wait()
	before := w.get("path")
	w.until("播放", func() bool { return w.cursor > 33.3 })
	w.press("enter") // 选单打开时光标不动，画面继续
	at := w.cursor
	w.rest(500)
	w.check(len(w.dialogs) == 1 && w.cursor == at && w.time() > at+0.2, "光标 %.3f → %.3f，窗口 %.3f", at, w.cursor, w.time())
	other := pick(w.scenes()[0].Video == 1, "2", "1")
	w.press("esc", other)
	w.until("换成另一路视频", func() bool { return w.get("path") != before })
	cut := w.p.Cuts[len(w.p.Cuts)-1].Start
	w.until("继续播放", func() bool { return w.cursor > cut+0.3 })
	w.check(w.cursor < cut+5 && w.call("get_property", "pause") == false, "切换后应当从切换点附近继续放：%.3f", w.cursor)
	// 微调刚才的切换点：不管光标过没过去，都不打断播放；在播放窗口里按也一样
	for _, x := range []struct {
		key  string
		sent bool
	}{{",", false}, {".", true}, {".", true}} {
		was, shown := w.p.Cuts[len(w.p.Cuts)-1].Start, w.get("path")
		if x.sent {
			w.call("keypress", x.key)
		} else {
			w.press(x.key)
		}
		w.until("微调", func() bool { // 重新载入时 path 有一瞬间是空的
			path := w.get("path")
			_, settled := w.live.window.Moved()
			return path != "" && path != shown && settled
		})
		now := w.p.Cuts[len(w.p.Cuts)-1].Start
		w.check(abs(abs(now-was)-2) < 0.01 && w.call("get_property", "pause") == false && abs(w.cursor-now) > 0.05, "%s：%v → %v，光标 %v", x.key, was, now, w.cursor)
	}
	w.p.Cuts = nil
	w.save()
	w.until("撤销后恢复", func() bool { return w.get("path") == before })
	real := play
	defer func() { play = real }()
	play = func([]string) *player { return running("sleep", "60") }
	w.press("f7") // 试听对齐时播放窗口先停
	w.until("停下", func() bool { return w.call("get_property", "pause") == true })
	w.wait()
}

func TestWindowDoesNotOpen(t *testing.T) {
	w := withWindow(t, "--no-such-option")
	d := files(t)
	w.user = sit(t, 110, 32)
	w.align(d, "A.mp4", "1a.wav")
	w.goTo(timePage)
	w.press("space")
	w.wait()
	w.check(w.live.window == nil && strings.Contains(w.last(), "没有打开"), "应当报错：%s", w.last())
}
