package render

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"math"
	"os"
	"os/exec"
	"slices"
	"strings"
	"sync"
	"syscall"
	"time"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/temp"
)

// HasWindow 表示能不能用常驻的播放窗口，即装有 mpv；测试时换掉。
var HasWindow = func() bool { _, err := exec.LookPath("mpv"); return err == nil }

// WindowOptions 是 mpv 的参数；测试时换掉。
var WindowOptions = []string{"--no-config", "--idle=yes", "--force-window=yes", "--keep-open=yes", "--pause=yes", "--hr-seek=yes",
	"--hr-seek-demuxer-offset=0.01",                     // 正好跳到关键帧时，刚载入后可能越过它停到下一个
	"--hwdec=auto-safe", "--hwdec-software-fallback=60", // 跳转后头几帧解不出是正常的，不要因此改用软件解码
	"--focus-on=never", "--ontop=yes", "--autofit=50%", "--auto-window-resize=no",
	"--osc=no", "--osd-bar=no"} // 不显示进度条，位置看时间线

// Window 是常驻的 mpv 播放窗口：把整条时间线交给它，直接读原片；播放、跳转和当前位置通过管道来往。
type Window struct {
	cmd  *exec.Cmd
	pipe *os.File
	out  chan []byte   // 要发给 mpv 的
	done chan struct{} // 窗口已经关闭

	mu       sync.Mutex
	time     float64
	paused   bool
	ended    bool
	failed   bool
	settled  bool     // 载入或跳转已经完成；完成之前 time 是要去的地方
	next     *float64 // 上一次跳转还没完成时，接下来要去的地方
	target   *float64 // 跳转以后还没有播放过：要去的地方，画面停在离它最近的一帧
	pressed  int      // 在播放窗口里按了几次 a
	typed    []string // 在播放窗口里按的、要由界面处理的键
	list     string
	tracks   map[string]int // 音轨名 → mpv 的编号；载入完成之前为空
	sound    []Heard
	lower    float64
	aligned  *float64 // 混音里的各条音轨是从哪一刻对齐的
	asked    int      // 最近一次载入或跳转的编号
	answered int      // mpv 答复到了哪一次
}

// OpenWindow 打开一个空的播放窗口。
func OpenWindow() (*Window, error) {
	syscall.ForkLock.RLock() // 两端都不能让别的子进程继承，否则程序退出后 mpv 不知道
	ends, err := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_STREAM, 0)
	if err == nil {
		syscall.CloseOnExec(ends[0])
		syscall.CloseOnExec(ends[1])
	}
	syscall.ForkLock.RUnlock()
	if err != nil {
		return nil, err
	}
	syscall.SetNonblock(ends[0], true)
	ours, theirs := os.NewFile(uintptr(ends[0]), "mpv"), os.NewFile(uintptr(ends[1]), "mpv")
	defer theirs.Close()
	w := &Window{pipe: ours, out: make(chan []byte, 1000), done: make(chan struct{}), paused: true, asked: 1, answered: 1}
	w.cmd = exec.Command("mpv", append(slices.Clone(WindowOptions), "--title="+lang.T("handy_bootleg 预览"), "--input-ipc-client=fd://3")...)
	w.cmd.ExtraFiles = []*os.File{theirs}
	if err := w.cmd.Start(); err != nil {
		ours.Close()
		return nil, err
	}
	go func() {
		w.cmd.Wait()
		close(w.done)
	}()
	go w.write()
	go w.read()
	w.send(0, "observe_property", 1, "time-pos")
	w.send(0, "observe_property", 2, "pause")
	w.send(0, "observe_property", 3, "eof-reached")
	w.send(0, "keybind", "a", "script-message next-track")
	return w, nil
}

// Alive 表示窗口还开着。
func (w *Window) Alive() bool {
	select {
	case <-w.done:
		return false
	default:
		return true
	}
}

func (w *Window) send(id int, command ...any) {
	line, _ := json.Marshal(map[string]any{"command": command, "request_id": id})
	select {
	case w.out <- append(line, '\n'):
	case <-w.done:
	}
}

func (w *Window) write() {
	for {
		select {
		case line := <-w.out:
			w.pipe.Write(line) // 窗口刚被关掉时写不进去，不要紧
		case <-w.done:
			return
		}
	}
}

type reply struct {
	Event, Name, Reason string
	Args                []string
	Data                json.RawMessage
	ID                  int `json:"request_id"`
}

func (w *Window) read() {
	for lines := bufio.NewReader(w.pipe); ; {
		line, err := lines.ReadBytes('\n')
		if err != nil {
			return
		}
		var r reply
		if json.Unmarshal(line, &r) == nil {
			w.mu.Lock()
			w.receive(r)
			w.mu.Unlock()
		}
	}
}

func (w *Window) receive(r reply) {
	var number *float64 // 没有内容时为空
	switch {
	case r.Name == "time-pos":
		if json.Unmarshal(r.Data, &number); number != nil && w.settled {
			w.time = *number
		}
	case r.Name == "pause":
		if json.Unmarshal(r.Data, &w.paused); !w.paused {
			w.target = nil
		}
	case r.Name == "eof-reached":
		w.ended = string(r.Data) == "true"
	case r.Event == "playback-restart":
		if w.answered != w.asked { // 更早一次的消息刚刚才到
			return
		}
		if w.settled && w.aligned != nil { // 在播放窗口里跳转了，混音要重新对齐
			w.send(-1, "get_property", "time-pos")
		}
		w.settled = true
		if w.next != nil {
			w.seek(*w.next)
		}
	case r.Event == "client-message":
		if slices.Equal(r.Args, []string{"next-track"}) {
			w.pressed++
		} else if len(r.Args) == 2 && r.Args[0] == "key" {
			w.typed = append(w.typed, r.Args[1])
		}
	case r.Event == "end-file":
		w.failed = w.failed || r.Reason == "error"
	case r.Event == "file-loaded":
		w.send(1, "get_property", "track-list")
	case r.Event != "":
	case r.ID == -1:
		slack := 0.5
		if w.paused {
			slack = 0.05
		}
		if json.Unmarshal(r.Data, &number); number != nil && w.aligned != nil && w.settled && math.Abs(*number-*w.aligned) > slack {
			w.seek(*number)
		}
	case r.ID > 1:
		w.answered = r.ID
	case r.ID == 1 && len(r.Data) > 0:
		var tracks []struct {
			ID          int
			Type, Title string
		}
		json.Unmarshal(r.Data, &tracks)
		w.tracks = map[string]int{}
		for _, t := range slices.Backward(tracks) { // 素材自己的音轨排在后面，重名时用前面的
			if t.Type == "audio" && t.Title != "" {
				w.tracks[t.Title] = t.ID
			}
		}
		w.listen()
	}
}

// Show 显示这个工程；画面和素材没变时只换声音，不打断播放。o 里只用 Audio、Mix 和 Fill，
// Start 是第一次显示时的位置。
func (w *Window) Show(ctx context.Context, p *project.Project, folder string, o Options) error {
	sound, lower, err := Listening(ctx, p, o)
	if err != nil {
		return err
	}
	if o.Audio != project.Mix {
		o.Mix = nil
	}
	list, err := Playlist(ctx, p, folder, o.Fill, o.Mix)
	if err != nil {
		return err
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	same := slices.Equal(sound, w.sound) && lower == w.lower
	w.sound, w.lower = sound, lower
	if list == w.list {
		if w.tracks != nil && !same {
			w.listen()
		}
		return nil
	}
	at := o.Start
	if w.list != "" { // 素材或切换点变了，从现在的位置接着放
		at = max(0, min(w.time, p.End()-0.1))
	}
	w.list, w.tracks, w.next, w.aligned = list, nil, nil, nil
	w.leave(at)
	w.asked++
	w.send(w.asked, "loadfile", list, "replace", -1, map[string]string{"start": fmt.Sprintf("%.6f", at), "aid": "no", "lavfi-complex": ""})
	return nil
}

// Wait 等画面出来。
func (w *Window) Wait(ctx context.Context) error {
	for {
		w.mu.Lock()
		settled, failed := w.settled, w.failed
		w.mu.Unlock()
		if settled {
			return nil
		}
		if failed || !w.Alive() {
			return media.Errorf("播放窗口没有打开，请检查 mpv 和素材文件")
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(20 * time.Millisecond):
		}
	}
}

// listen 按 w.sound 选音轨、设滤镜。
func (w *Window) listen() {
	if len(w.sound) < 2 {
		w.aligned = nil
		w.send(0, "set_property", "lavfi-complex", "")
		for _, h := range w.sound {
			w.send(0, "set_property", "af", "lavfi=["+h.Filter+"]")
			w.send(0, "set_property", "aid", w.tracks[h.Name])
		}
		return
	}
	w.send(0, "set_property", "af", "")
	w.send(0, "set_property", "aid", "no")
	at := w.time
	if w.next != nil {
		at = *w.next
	}
	if w.settled {
		w.seek(at)
	} else {
		w.next = &at
	}
}

// mix 设混音的滤镜。amix 不看时间，跳转后各条音轨送来的第一块声音又有先有后，所以都从 start 裁起；
// 换文件的接缝处会多或少几个采样，由 aresample 按时间补齐或裁掉。
func (w *Window) mix(start float64) {
	var steps []string
	joined := ""
	for i, h := range w.sound {
		steps = append(steps, fmt.Sprintf("[aid%d]atrim=start=%.6f,aresample=async=1:min_hard_comp=0.0001,%s[m%d]", w.tracks[h.Name], start, h.Filter, i))
		joined += fmt.Sprintf("[m%d]", i)
	}
	steps = append(steps, fmt.Sprintf("%samix=inputs=%d:normalize=0,volume=%.4fdB:precision=double[ao]", joined, len(w.sound), w.lower))
	w.send(0, "set_property", "lavfi-complex", strings.Join(steps, ";"))
}

// Seek 跳到 to；连续移动时只去最后一处。
func (w *Window) Seek(to float64) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.settled {
		w.seek(to)
	} else {
		w.next, w.time, w.target = &to, to, &to
	}
}

func (w *Window) seek(to float64) {
	w.leave(to)
	w.next = nil
	if len(w.sound) > 1 && w.tracks != nil {
		if w.aligned == nil { // 刚接上混音的几条音轨时，mpv 第一次跳转会越过起点，停到下一个关键帧，所以再跳一次
			w.next = &to
		}
		w.aligned = &to
		w.mix(to)
	}
	w.asked++
	w.send(w.asked, "seek", to, "absolute+exact")
}

func (w *Window) leave(to float64) {
	w.settled, w.time, w.target = false, to, nil
	if w.paused {
		w.target = &to
	}
}

// Moved 是播放到或在窗口里跳到的位置；还停在上一次要去的地方时 ok 为 false。
func (w *Window) Moved() (at float64, ok bool) {
	w.mu.Lock()
	defer w.mu.Unlock()
	return w.time, w.settled && (w.target == nil || math.Abs(w.time-*w.target) >= 0.1)
}

// Paused 表示没有在播放。
func (w *Window) Paused() bool {
	w.mu.Lock()
	defer w.mu.Unlock()
	return w.paused
}

// Presses 是在播放窗口里按了几次 a。
func (w *Window) Presses() int {
	w.mu.Lock()
	defer w.mu.Unlock()
	return w.pressed
}

// Play 播放或暂停。
func (w *Window) Play(on bool) {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.paused = !on
	w.send(0, "set_property", "pause", !on)
}

// Forward 让播放窗口在前面时，这些键也交给界面；按住时连续送。
func (w *Window) Forward(keys ...string) {
	for _, k := range keys {
		w.send(0, "keybind", k, "repeatable script-message key "+k)
	}
}

// Typed 取出最早按的一个要由界面处理的键；没有时为空。
func (w *Window) Typed() (key string) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if len(w.typed) > 0 {
		key, w.typed = w.typed[0], w.typed[1:]
	}
	return key
}

// Say 在画面上显示一行字。
func (w *Window) Say(text string) { w.send(0, "show-text", text, 1500) }

// Close 关闭窗口，等它退出。
func (w *Window) Close() {
	w.send(0, "quit")
	select {
	case <-w.done:
	case <-time.After(2 * time.Second):
		w.cmd.Process.Kill()
		<-w.done
	}
	w.pipe.Close()
}

// NextSound 是按 a 以后听哪个：依次是每条音轨，设置了混音时还有混音。
func NextSound(p *project.Project, o Options) string {
	names := p.Tracks()
	if len(o.Mix) > 0 {
		names = append(slices.Clone(names), project.Mix)
	}
	if i := slices.Index(names, o.Audio); i >= 0 {
		return names[(i+1)%len(names)]
	}
	return o.Audio
}

// SoundName 是要听的声音的名字。
func SoundName(audio string) string { return title(audio) }

// WindowHelp 是打开窗口时显示的按键说明。
func WindowHelp() string {
	return lang.T("预览    空格暂停，a 切换音轨，左右方向键快进快退，q 关闭")
}

// Watch 是命令行的预览：从 o.Start 播放到 o.End 或窗口关闭。
func Watch(ctx context.Context, p *project.Project, o Options, log func(string)) (err error) {
	if o.Mix, err = o.mix(p); err != nil {
		return err
	}
	if o.Start >= p.End() {
		return outOfRange(p)
	}
	folder, done, err := temp.Space(p.Folder())
	if err != nil {
		return err
	}
	defer done()
	w, err := OpenWindow()
	if err != nil {
		return err
	}
	defer w.Close()
	if err := w.Show(ctx, p, folder, o); err != nil {
		return err
	}
	if err := w.Wait(ctx); err != nil {
		return err
	}
	w.Play(true)
	log(WindowHelp())
	for pressed := 0; ; {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-w.done:
			return nil
		case <-time.After(50 * time.Millisecond):
		}
		w.mu.Lock()
		over, presses := w.ended || w.time >= o.End, w.pressed
		w.mu.Unlock()
		if over {
			return nil
		}
		if presses != pressed {
			pressed, o.Audio = presses, NextSound(p, o)
			if err := w.Show(ctx, p, folder, o); err != nil {
				return err
			}
			w.Say(title(o.Audio))
		}
	}
}
