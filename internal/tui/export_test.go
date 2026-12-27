package tui

import (
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	tea "charm.land/bubbletea/v2"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/render"
)

func TestExportEncoder(t *testing.T) {
	d, u := files(t), sit(t, 80, 24)
	u.align(d, "A.mp4", "1a.wav")
	encoders := compress.Encoders
	t.Cleanup(func() { compress.Encoders = encoders })
	compress.Encoders = func() []string { return []string{"hevc_videotoolbox", "h264_videotoolbox"} }
	c := u.p.Reference()
	s := c.Media.Video()
	s.Width, s.Height, s.FrameRateText, s.PixelFormat, s.BitRate = 3840, 2160, "50/1", "yuv422p10le", "200000000"
	u.goTo(exportPage)
	u.check(u.find("vrate").value == "200 Mbps", "源码率不对")
	u.press("right")
	u.check(u.find("encoder").note == "VideoToolbox · 约 1.3 倍实时" && u.find("vrate").note == "源 200 Mbps" && u.find("vrate").value == "32 Mbps", "%s", u.text())
	u.check(u.find("vdepth").value == "10-bit 4:2:2", "应保留源位深")
	u.change("vdepth", "10-bit 4:2:0")
	u.change("vheight", "1920×1080")
	u.reach("vfps")
	u.press("enter")
	u.sees("50p", "25p")
	u.pick("25p")
	u.check(u.find("vfps").note == "源 50p", "半帧率未标注源帧率")
	u.typeIn("vrate", "12.5")
	u.reach("vcodec")
	u.press("right")
	u.check(!u.find("vdepth").usable() && u.find("vdepth").value == "8-bit 4:2:0", "硬件 H.264 只能用 8-bit")
	u.change("encoder", "软件编码")
	u.check(u.find("vdepth").usable() && strings.HasPrefix(u.find("encoder").note, "x264 · "), "软件 H.264 应能选位深")
	u.typeIn("vrate", "20")
	u.reach("vcodec")
	u.press("right", "left", "left", "left", "right")
	want := compress.Video{Codec: "h265", Mbps: 12.5, Height: 1080, Depth: "420-10", Half: true}
	u.check(*u.p.Export.Video == want, "没有恢复 H.265 设置：%+v", u.p.Export.Video)
	compress.Encoders = func() []string { return nil }
	u.showExport()
	u.check(!u.find("encoder").usable() && u.find("encoder").note == "x265", "没有硬件编码时应固定使用软件")
	u.press("down")
	u.check(u.options.current().id == "vdepth", "没有跳过固定的编码器")
	compress.Encoders = func() []string { return []string{"hevc_videotoolbox"} }
	u.p.Export.Video = new(compress.DefaultVideo())
	u.p.Export.Video.Software = true
	u.showExport()
	u.sees("x265 · 约 0.13 倍实时", "约 3 分钟")
	u.check(estimateTime(4800/0.13) == "约 10.3 小时", "两小时以上应写小时")
}

func TestExportAudioAndClipping(t *testing.T) {
	d, u := files(t), sit(t, 80, 24)
	u.align(d, "A.mp4", "1a.wav")
	peak, err := u.p.PeakAfter(background, "mic1")
	if err != nil {
		t.Fatal(err)
	}
	u.p.Levels["mic1"].Gain = 1.2 - peak
	u.goTo(exportPage)
	u.check(u.find("adepth").value == "24-bit" && u.find("adepth").note == "源 16-bit", "处理过的声音应升到 24-bit")
	u.sees("音频将削波 +1.2 dBFS")
	fg, _ := u.colors("音频将削波")
	u.check(fg == "amber", "削波提示颜色是 %s", fg)
	u.change("adepth", "32-bit float")
	u.check(!strings.Contains(u.text(), "音频将削波"), "浮点不削波")
	u.change("acodec", "ALAC")
	u.check(u.find("adepth").value == "24-bit", "ALAC 不支持浮点")
	u.sees("音频将削波")
	u.change("acodec", "PCM")
	u.check(u.find("adepth").value == "32-bit float", "PCM 位深没有恢复")
	u.change("adepth", "16-bit")
	u.change("audio", "混音")
	u.reach("mix-original")
	u.press("right")
	u.sees("可用")
	u.check(!strings.Contains(u.text(), "音频将削波"), "混音会自动压低")
}

func TestExportSourceAndPath(t *testing.T) {
	d, u := files(t), sit(t, 80, 24)
	u.align(d, "A.mp4", "1a.wav")
	u.p.Reference().Media.Video().CodecName = "vp9"
	u.goTo(exportPage)
	u.check(u.find("format").value == "MKV", "VP9 应默认 MKV")
	u.change("audio", "原声")
	u.check(u.find("acodec").value == "FLAC", "MKV 应用 FLAC")
	u.change("format", "MP4")
	u.check(u.find("acodec").value == "ALAC", "MP4 应用 ALAC")
	u.change("vcodec", "不输出")
	u.check(u.p.Export.Sound == nil && u.find("adepth").value == "24-bit" && filepath.Ext(u.target()) == ".wav", "压缩源应默认导出 24-bit WAV")
	for _, name := range []string{"own.flac", "own.m4a"} {
		if err := u.setOutput(filepath.Join(d, name)); err != nil {
			t.Fatal(err)
		}
		u.check(u.find("acodec").value == pick(name == "own.flac", "FLAC", "AAC"), "扩展名没有切换音频编码")
	}
	u.press("left")
	u.check(filepath.Base(u.target()) == "own.mp4" && u.find("acodec").value == "AAC", "容器没有恢复")
	u.output = filepath.Join(d, strings.Repeat("长路径", 18), "现场录像.mov")
	u.showExport()
	u.reach("output")
	u.sees("…" + string(filepath.Separator) + "现场录像.mov")
}

func TestExportFloatSource(t *testing.T) {
	d, u := files(t), sit(t, 80, 24)
	u.align(d, "1a.wav")
	s := u.p.Clips("mic1")[0].Sound()
	s.CodecName, s.SampleFormat, s.SampleRate = "pcm_f32le", "flt", "96000"
	u.goTo(exportPage)
	u.check(u.find("adepth").value == "32-bit float" && u.find("arate").value == "96 kHz", "应保留浮点和采样率")
	u.change("acodec", "AAC")
	u.check(u.find("arate").value == "48 kHz" && u.find("arate").note == "源 96 kHz", "AAC 采样率不对")
	u.change("acodec", "PCM")
	u.check(u.find("arate").value == "96 kHz", "没有恢复源采样率")
	s.SampleRate = "44100"
	u.showExport()
	u.check(u.find("arate").value == "44.1 kHz" && !u.find("arate").usable(), "不应升采样")
}

func TestExportCodecUndo(t *testing.T) {
	d, u := files(t), sit(t, 80, 24)
	u.align(d, "A.mp4", "1a.wav")
	u.goTo(exportPage)
	u.change("format", "MKV")
	before, n := u.p.Text(), len(u.history)
	u.press("home", "right", "right", "left", "left")
	u.check(u.p.Text() == before && len(u.history) == n, "调回原值不应增加撤销记录")
	u.press("right", "right", "right")
	u.check(u.p.SoundOnly() && len(u.history) == n+1, "连续换编码应合并为一步")
	u.press("ctrl+z")
	u.wait()
	u.check(u.p.Text() == before && u.find("format").value == "MKV", "撤销没有恢复容器")
}

func TestExportOldSettings(t *testing.T) {
	d, u := files(t), sit(t, 100, 32)
	u.align(d, "A.mp4", "1a.wav")
	path := filepath.Join(d, "old.toml")
	text := u.p.Text() + "\n[export]\nformat = \"mkv\"\nfast = false\nvideo = { rate = 3.5 }\nsound = { kbps = 192, rate = 32000 }\n"
	if err := os.WriteFile(path, []byte(text), 0644); err != nil {
		t.Fatal(err)
	}
	u.open(path)
	u.wait()
	u.goTo(exportPage)
	u.check(!u.options_().Fast && u.find("fast") == nil, "旧编码速度应保留")
	for id, want := range map[string]string{"vcodec": "H.265", "vrate": "3.5 Mbps", "acodec": "AAC", "akbps": "192 kbps", "arate": "32 kHz", "format": "MKV"} {
		u.check(u.find(id).value == want, "%s 应为 %s，实际为 %s", id, want, u.find(id).value)
	}
	u.press("left", "right")
	u.check(u.find("vrate").value == "3.5 Mbps", "没有记住旧工程码率")
}

func TestEncoderLabels(t *testing.T) {
	d, u := files(t), sit(t, 110, 34)
	u.align(d, "A.mp4", "1a.wav")
	old, probe := compress.Encoders, compress.Probe
	defer func() { compress.Encoders, compress.Probe = old, probe }()
	u.p.Export.Video = &compress.Video{Codec: "h264", Rate: "mid"}
	for family, name := range map[string]string{"nvenc": "NVIDIA", "qsv": "Intel", "amf": "AMD"} {
		compress.Encoders = func() []string { return []string{"h264_" + family} }
		started, resume := make(chan struct{}), make(chan struct{})
		var once sync.Once
		compress.Probe = func(f, c, d string) bool {
			once.Do(func() { close(started); <-resume })
			return true
		}
		cmd := u.Init()
		done := make(chan tea.Msg, 1)
		go func() { done <- cmd() }()
		<-started
		u.goTo(exportPage)
		u.showExport()
		row := u.find("encoder")
		export := make(chan string, 1)
		go func() { export <- u.p.Export.Video.Hardware() }()
		select {
		case <-export:
			t.Fatal("导出没有等待探测结果")
		case <-time.After(10 * time.Millisecond):
		}
		close(resume)
		if got := <-export; got != family {
			t.Fatal(got)
		}
		u.send(<-done)
		u.check(row.value == "软件编码" && row.note == "x264" && !u.p.Export.Video.Software, "探测期间只在界面上显示软件编码")
		row = u.find("encoder")
		u.check(row.value == "硬件编码（"+name+"）" && row.note == strings.ToUpper(family), "%s %s", row.value, row.note)
		u.check(!strings.Contains(u.estimate, "秒") && !strings.Contains(u.estimate, "分钟") && !strings.Contains(u.estimate, "小时"), "%s", u.estimate)
		o, err := render.OptionsOf(u.p)
		if err != nil {
			t.Fatal(err)
		}
		rows, err := render.Summary(background, u.p, u.target(), o)
		if err != nil {
			t.Fatal(err)
		}
		for _, r := range rows {
			u.check(r.Name != "用时", "%v", rows)
		}
	}
}
