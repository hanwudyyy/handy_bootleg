package render

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"slices"
	"testing"
	"time"

	"handy_bootleg/internal/footage"
	"handy_bootleg/internal/project"
)

// quiet 用真的 mpv，画面和声音不送到屏幕和扬声器。
func quiet(t *testing.T, more ...string) {
	saved := WindowOptions
	WindowOptions = slices.Concat(saved, []string{"--vo=null", "--ao=null", "--force-window=no"}, more)
	t.Cleanup(func() { WindowOptions = saved })
}

// recorder 不按时间，放完 seconds 秒就退出，声音写到返回的文件。
func recorder(t *testing.T, seconds int) string {
	out := filepath.Join(t.TempDir(), "heard.wav")
	quiet(t, "--untimed", fmt.Sprintf("--length=%d", seconds), "--keep-open=no", "--idle=once",
		"--ao=pcm", "--ao-pcm-file="+out, "--audio-format=float", fmt.Sprintf("--audio-samplerate=%d", footage.Rate))
	return out
}

func open(t *testing.T, p *project.Project, o Options) *Window {
	t.Helper()
	w, err := OpenWindow()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(w.Close)
	if err := w.Show(t.Context(), p, t.TempDir(), o); err != nil {
		t.Fatal(err)
	}
	if err := w.Wait(t.Context()); err != nil {
		t.Fatal(err)
	}
	return w
}

func until(t *testing.T, test func() bool) {
	t.Helper()
	for late := time.Now().Add(30 * time.Second); !test(); time.Sleep(10 * time.Millisecond) {
		if time.Now().After(late) {
			t.Fatal("等太久了")
		}
	}
}

func playOut(t *testing.T, w *Window) {
	t.Helper()
	w.Play(true)
	until(t, func() bool { return !w.Alive() })
}

// samples 是文件的左右声道。
func samples(t *testing.T, path string) (sides [2][]float64) {
	raw := tool(t, "ffmpeg", "-i", path, "-ac", "2", "-ar", fmt.Sprint(footage.Rate), "-f", "f32le", "-")
	x := make([][2]float32, len(raw)/8)
	binary.Read(bytes.NewReader(raw), binary.LittleEndian, x)
	for ch := range sides {
		for _, v := range x {
			sides[ch] = append(sides[ch], float64(v[ch]))
		}
	}
	return sides
}

// low 只留低频：混音里两条音轨的声音相同，会放大高频上几个采样的误差。
func low(x []float64) []float64 {
	const width = 48
	sum, out := 0.0, make([]float64, len(x))
	for i, v := range x {
		if sum += v; i >= width {
			sum -= x[i-width]
		}
		out[i] = sum / width
	}
	return out
}

func power(x []float64) (sum float64) {
	for _, v := range x {
		sum += v * v
	}
	return sum
}

// lag 是 x 从 at 起的 size 个采样在 y 里晚了多少个采样，最多找 reach 个；alike 是相关系数，极性相反时为负。
func lag(x, y []float64, at, size, reach int) (best int, alike float64) {
	a := x[at : at+size]
	for k := -reach; k <= reach; k++ {
		if at+k < 0 || at+k+size > len(y) {
			continue
		}
		b, sum := y[at+k:at+k+size], 0.0
		for i, v := range a {
			sum += v * b[i]
		}
		if c := sum / math.Sqrt(power(a)*power(b)+1e-30); math.Abs(c) > math.Abs(alike) {
			best, alike = k, c
		}
	}
	return best, alike
}

// band 是一场有两条录音的演出，第二条极性相反。
func band(t *testing.T) *project.Project {
	a, b, _, mic := footage.Show(t, footage.H264)
	second := footage.WAV(t, filepath.Join(filepath.Dir(a), "second.wav"), footage.Sound(-4, 60), -0.4)
	p, err := project.Create(t.Context(), filepath.Join(t.TempDir(), "p.toml"), project.Sources{Auto: []string{a, b, mic, second}}, false, project.Report{})
	if err != nil {
		t.Fatal(err)
	}
	if len(p.Mics[1]) != 1 || p.Mics[0][0].Inverted == p.Mics[1][0].Inverted {
		t.Fatalf("应当有两个机位，极性相反：%+v", p.Mics)
	}
	return p
}

// TestWindowSoundsLikeExport 核对听到的与导出的是同一个声音，包括换文件和空档的地方。
func TestWindowSoundsLikeExport(t *testing.T) {
	p := band(t)
	p.Levels["mic1"].Gain, p.Levels["mic1"].Left = -4, -2
	mix := []project.Gain{{Track: "mic1", DB: 0}, {Track: "mic2", DB: -3}}
	for name, o := range map[string]Options{
		"原声":     {Audio: "original", Start: 14},
		"原声到第二段": {Audio: "original", Start: 26},
		"机位":     {Audio: "mic1", Start: 26},
		"混音":     {Audio: project.Mix, Mix: mix, Start: 26},
	} {
		t.Run(name, func(t *testing.T) {
			out := recorder(t, 10)
			playOut(t, open(t, p, o))
			o.End = o.Start + 10
			film := filepath.Join(t.TempDir(), "film.wav")
			if err := Export(t.Context(), p, Request{Options: o, Output: film, Log: silent, Run: run}); err != nil {
				t.Fatal(err)
			}
			heard, want := samples(t, out), samples(t, film)
			const size = footage.Rate / 2
			if n := len(heard[0]); math.Abs(float64(n)/footage.Rate-10) > 0.15 {
				t.Fatalf("听到了 %d 个采样", n)
			}
			if o.Audio == project.Mix {
				for ch := range heard {
					heard[ch], want[ch] = low(heard[ch]), low(want[ch])
				}
			}
			loudest := 0.0
			for at := size; at+size < 9*footage.Rate; at += size {
				loudest = max(loudest, power(want[0][at:at+size]), power(want[1][at:at+size]))
			}
			loud := size
			for power(heard[0][loud:loud+size]) < 0.3*loudest {
				loud += size
			}
			shift, _ := lag(heard[0], want[0], loud, 4800, 5000) // 从最近的一帧画面开始，空档里的画面一帧是 0.1 秒，整体可以差这么多
			for at := size; at+size < 9*footage.Rate; at += size {
				for ch := range heard {
					a, b := math.Sqrt(power(heard[ch][at:at+size])), math.Sqrt(power(want[ch][at+shift:at+shift+size]))
					if math.Abs(a-b) > 0.06*math.Sqrt(loudest) {
						t.Errorf("%.1f 秒第 %d 声道的音量是 %.2f，导出的是 %.2f", float64(at)/footage.Rate, ch+1, a, b)
					}
				}
				if power(heard[0][at:at+size]) < 0.05*loudest { // 静音
					continue
				}
				if k, alike := lag(heard[0][at:], want[0][at+shift-8:], 0, size, 16); abs(k-8) > 4 || alike < 0.95 {
					t.Errorf("%.1f 秒处错开 %d 个采样，相关 %.3f", float64(at)/footage.Rate, k-8, alike)
				}
			}
		})
	}
}

func abs(x int) int { return max(x, -x) }

// TestMixStaysTogetherAfterSeeking：mpv 混音时不看时间戳；在程序里、在播放窗口里跳转后，两条音轨都要对齐到同一刻。
func TestMixStaysTogetherAfterSeeking(t *testing.T) {
	p := band(t)
	for _, track := range []string{"mic1", "mic2"} {
		t.Run(track, func(t *testing.T) {
			out := recorder(t, 20)
			o := Options{Audio: project.Mix, Mix: []project.Gain{{Track: "mic1", DB: -80}, {Track: "mic2", DB: -80}}, Start: 10}
			o.Mix[slices.Index(p.Tracks(), track)-1].DB = 0
			w := open(t, p, o)
			w.Seek(15.3)
			if err := w.Wait(t.Context()); err != nil {
				t.Fatal(err)
			}
			w.send(0, "seek", 22.013, "absolute+exact") // 在播放窗口里跳转
			var begin float64
			until(t, func() bool {
				w.mu.Lock()
				defer w.mu.Unlock()
				begin = w.time
				return w.settled && w.aligned != nil && *w.aligned > 22
			})
			playOut(t, w)
			heard := samples(t, out)[0]
			source := footage.Sound(begin, 3)
			k, alike := lag(heard, source, footage.Rate, footage.Rate/2, 200)
			if abs(k) > 5 || alike < 0.95 {
				t.Errorf("错开 %d 个采样，相关 %.3f", k, alike)
			}
		})
	}
}

func TestWindowShowsThePicture(t *testing.T) {
	p := band(t)
	poster := filepath.Join(t.TempDir(), "poster.png")
	tool(t, "ffmpeg", "-f", "lavfi", "-i", "color=white:s=64x64", "-frames:v", "1", poster)
	visuals, err := p.Visuals(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	for picture, bright := range map[string]bool{"": false, poster: true} {
		if err := p.SetGap(t.Context(), picture, 1); err != nil {
			t.Fatal(err)
		}
		folder := t.TempDir()
		quiet(t, "--untimed", "--length=0.3", "--keep-open=no", "--idle=once", "--vo=image", "--vo-image-outdir="+folder)
		playOut(t, open(t, p, Options{Audio: "mic1", Start: visuals[0].Start + 0.5}))
		shots, _ := filepath.Glob(filepath.Join(folder, "*"))
		if len(shots) == 0 {
			t.Fatal("没有画面")
		}
		if got := slices.Max(tool(t, "ffmpeg", "-i", shots[0], "-vf", "scale=16:9,format=gray", "-f", "rawvideo", "-")); (got > 200) != bright || !bright && got > 5 {
			t.Errorf("空档图片是 %q，画面最亮处是 %d", picture, got)
		}
	}
}

func TestWindowThatCannotOpen(t *testing.T) {
	quiet(t, "--no-such-option")
	p, _, _, _ := show(t, footage.H264)
	w, err := OpenWindow()
	if err != nil {
		// Windows 要等管道连上，错误参数让 mpv 在连接前退出。
		if filepath.Separator == '\\' && err.Error() == "播放窗口没有打开，请检查 mpv 和素材文件" {
			return
		}
		t.Fatal(err)
	}
	defer w.Close()
	if err := w.Show(t.Context(), p, t.TempDir(), Options{Audio: "mic1"}); err != nil {
		t.Fatal(err)
	}
	if err := w.Wait(t.Context()); err == nil {
		t.Error("应当报错")
	}
}

func TestWatch(t *testing.T) {
	quiet(t)
	p, _, _, _ := show(t, footage.H264)
	var said string
	for _, x := range []struct{ start, end, least, most float64 }{
		{5, 6, 1, 8}, {p.End() - 1, math.Inf(1), 0.8, 8}, // 播放指定的长度；放到结尾自己结束
	} {
		begin := time.Now()
		if err := Watch(t.Context(), p, Options{Audio: "mic1", Start: x.start, End: x.end}, func(text string) { said = text }); err != nil {
			t.Fatal(err)
		}
		if took := time.Since(begin).Seconds(); took < x.least || took > x.most || said == "" {
			t.Errorf("从 %.1f 秒放到 %.1f 秒用了 %.1f 秒，说明是 %q", x.start, x.end, took, said)
		}
	}
	if err := Watch(t.Context(), p, Options{Audio: "mic1", Start: p.End() + 1, End: math.Inf(1)}, silent); err == nil {
		t.Error("超出结尾时应当报错")
	}
	if _, err := os.Stat(filepath.Join(p.Folder(), ".bootleg-tmp")); err == nil {
		t.Error("预览文件还在")
	}
}
