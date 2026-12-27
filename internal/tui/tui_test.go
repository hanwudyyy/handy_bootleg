package tui

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
	"unicode"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"

	"handy_bootleg/internal/desktop"
	"handy_bootleg/internal/footage"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
	"handy_bootleg/internal/settings"
)

var sizes = map[string][2]int{"大": {110, 32}, "小": {80, 24}}

func eachSize(t *testing.T, test func(t *testing.T, width, height int)) {
	for name, s := range sizes {
		t.Run(name, func(t *testing.T) { test(t, s[0], s[1]) })
	}
}

func names(clips []*project.Clip) string {
	var out []string
	for _, c := range clips {
		out = append(out, c.Name())
	}
	slices.Sort(out)
	return strings.Join(out, " ")
}

func probe(t *testing.T, path string) *media.Media {
	t.Helper()
	info, err := media.Probe(background, path)
	if err != nil {
		t.Fatal(err)
	}
	return info
}

func load(t *testing.T, path string) *project.Project {
	t.Helper()
	p, err := project.Load(background, path)
	if err != nil {
		t.Fatal(err)
	}
	return p
}

func (u *user) options_() render.Options {
	u.Helper()
	o, err := render.OptionsOf(u.p)
	if err != nil {
		u.Fatal(err)
	}
	return o
}

// ---- 从头到尾 ----

func TestWholeFlow(t *testing.T) {
	eachSize(t, func(t *testing.T, width, height int) {
		d := files(t)
		u := sit(t, width, height)
		u.neat()
		u.press("tab") // 还没有素材，不能换页
		u.check(u.page == filesPage && u.last() == "未添加素材", "换了页")
		u.align(d, "C.mp4", "2.wav", "1b.wav", "A.mp4", "1a.wav", "B.mp4")
		u.check(u.ready && u.page == filesPage && u.focus == "files", "没有对齐好")
		loud := pick(names(u.p.Mics[0]) == "2.wav", "mic2", "mic1")
		u.check(names(u.p.Clips(loud)) == "1a.wav 1b.wav", "机位分错了")
		u.reach(filepath.Join(d, "B.mp4"))
		u.sees("机位 1", "机位 2", "起始 0:30.000", "H.264 · 160×120 · 25p", "A · 1:00")
		u.neat()

		u.press("tab")
		u.sees("输出峰值")
		u.neat()
		u.press("up", "up")
		u.check(u.focus == "track", "列表往上是波形，再往上是音轨")
		u.press("left", "left", "left", "right")
		if u.track != loud {
			u.press("right")
		}
		u.sees("处削波")
		u.press("down")
		u.check(u.track == loud && u.focus == "waves", "音轨没有切换")
		u.press("n")
		u.check(u.cursor > 27.9 && u.cursor < 61, "削波都在 1b，光标在 %g", u.cursor)
		u.reach("balance")
		u.press("a")
		u.reach("gain")
		u.press("a")
		u.check(u.find("gain").note == "自动" && u.find("peak").value == "-1.0 dBFS", "自动增益没有生效")

		u.press("tab")
		u.sees(" A ", "机位 2", "╌")
		u.neat()
		u.press("home", "n")
		u.check(abs(u.cursor-20) < 0.01 && u.gap() == 1, "光标在 %g", u.cursor)
		u.sees("0:20.000  空档  黑场 · 0:10", "> 2  黑场")
		u.drop(d, "poster.png")
		u.check(filepath.Base(u.visuals()[0].Picture) == "poster.png", "图片没有放进空档")
		u.sees("poster.png")
		u.neat()

		u.press("tab")
		u.check(u.focus == "options" && u.options.current().id == "vcodec", "没有停在视频编码")
		u.check(u.find("vcodec").value == "无重编码" && u.find("vheight").value == "160×120", "视频参数不对")
		u.change("audio", title(loud))
		u.change("attach", "原声")
		u.check(u.find("peak") == nil && u.find("acodec").value == "PCM", "音频参数不对")
		u.neat()
		u.press("f6")
		u.wait()
		out := filepath.Join(d, "A_synced.mov")
		u.check(slices.Equal(u.outputs, []string{out}) && u.focus == "reveal", "没有导出")
		made := probe(t, out)
		u.check(len(made.Audio()) == 2 && abs(made.Duration-60) < 0.1, "成片不对：%g 秒", made.Duration)
	})
}

func TestResultIsShownOnce(t *testing.T) {
	d := files(t)
	u := sit(t, 80, 24)
	u.drop(d, "A.mp4", "B.mp4", "1a.wav", "2.wav")
	u.check(u.focus == "align", "按键应当作用在“对齐”上")
	u.sees("4 个文件未对齐")
	u.press("enter")
	u.wait()
	u.sees("对齐结果", "4/4 已对齐", "空档 1 处，0:00:20–0:00:30")
	u.press("enter")
	for page := range pages {
		u.goTo(page)
		u.check(len(u.dialogs) == 0, "对齐结果又出现了")
	}
	u.fileMenu("2.wav", "起始位置")
	u.write("-0:03")
	u.wait()
	u.check(u.ready && len(u.dialogs) == 0 && u.p.Mics[1][0].Position == -3, "位置没有改")
	path := u.p.Path
	u = sit(t, 110, 32)
	u.open(path)
	u.wait()
	u.check(u.ready && len(u.dialogs) == 0, "重新打开时不该有对话框")
}

func TestUnmatchedFile(t *testing.T) {
	d := files(t)
	noise := footage.Sound(500, 30)
	slices.Reverse(noise)
	footage.WAV(t, filepath.Join(d, "other.wav"), noise, 0.8)
	u := sit(t, 80, 24)
	u.drop(d, "A.mp4", "1a.wav", "other.wav")
	u.press("f5")
	u.wait()
	u.sees("2/3 已对齐")
	u.press("enter")
	u.sees("未匹配", "1 个文件未匹配")
	u.check(!u.ready && u.focus == "files" && u.clip.Name() == "other.wav", "应当停在没匹配的文件上")
	u.neat()
	u.press("tab")
	u.check(u.page == filesPage && u.last() == "未对齐", "不能换页")
	u.fileMenu("other.wav", "起始位置")
	u.write("-0:03.5")
	u.wait()
	u.check(u.ready && len(u.dialogs) == 0, "指定位置之后就能继续")
	u.press("f5") // 重新对齐保留手动位置
	u.wait()
	i := slices.IndexFunc(u.p.Files(), func(c *project.Clip) bool { return c.Name() == "other.wav" })
	u.check(abs(u.p.Files()[i].Position+3.5) < 0.001, "手动的位置变了")
}

func TestCutOnly(t *testing.T) {
	for _, name := range []string{"A", "silent"} {
		t.Run(name, func(t *testing.T) {
			d := files(t)
			if out, err := exec.Command("ffmpeg", "-v", "error", "-i", filepath.Join(d, "A.mp4"), "-an", "-c", "copy",
				filepath.Join(d, "silent.mp4")).CombinedOutput(); err != nil {
				t.Fatalf("%v %s", err, out)
			}
			u := sit(t, 110, 32)
			u.align(d, name+".mp4")
			u.check(u.page == exportPage, "没有录音，应当直接到导出页")
			u.press("enter")
			u.sees("无重编码", "H.265", "H.264")
			u.check(strings.Contains(u.text(), "不输出") == (name == "A"), "无声视频不能只导出音频")
			u.press("esc")
			if name == "A" {
				u.check(u.find("acodec").value == "无重编码", "应原样复制声音")
			} else {
				u.check(u.find("acodec") == nil && u.setOutput(filepath.Join(d, "silent.wav")) != nil, "无声视频不能输出 WAV")
			}
			u.press("f6")
			u.check(u.job == nil && strings.Contains(u.last(), "未设定范围"), "没填范围只提示")
			for page := range pages {
				u.goTo(page)
				u.neat()
			}
			u.typeIn("range", "- 10")
			u.press("f6")
			u.wait()
			out := filepath.Join(d, name+"_cut.mov")
			u.check(slices.Equal(u.outputs, []string{out}) && abs(probe(t, out).Duration-10) < 0.5, "没有裁剪好：%g 秒", probe(t, out).Duration)
		})
	}
}

func TestRecordingsOnly(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "1a.wav", "1b.wav", "2.wav")
	u.check(filepath.Base(u.p.Path) == "1a.toml", "工程名是 %s", u.p.Path)
	u.press("f7")
	u.wait()
	u.check(strings.Contains(u.last(), "无法试听对齐"), "没有原声可以比")
	u.press("f6")
	u.check(u.p.SoundOnly() && u.find("vcodec").value == "不输出" && u.find("format").value == "WAV", "应当是仅音频")
	u.press("enter")
	u.sees("H.264", "不输出")
	u.check(!strings.Contains(u.text(), "无重编码"), "没有视频时没有无重编码")
	u.press("esc")
	u.press("f6")
	u.wait()
	u.check(filepath.Base(u.outputs[0]) == "1a_synced.wav", "导出了 %v", u.outputs)

	u.goTo(timePage)
	u.sees("黑场", "画面")
	u.drop(d, "poster.png")
	u.moveCursor(20)
	u.press("enter")
	u.pick("在光标处分段")
	u.check(u.gap() == 2 && len(u.p.Pictures) == 2, "没有分段")
	u.drop(d, "poster.png", "poster.png")
	u.check(strings.Contains(u.last(), "一张"), "一次只能放一张")
	u.moveCursor(40)
	u.press("enter")
	u.pick("在光标处分段")
	u.press("enter")
	u.pick("并入上一段")
	u.check(len(u.p.Pictures) == 2 && u.gap() == 2, "没有并回去")
	u.neat()

	u.goTo(exportPage)
	u.change("vcodec", "H.264")
	u.check(u.find("pictures").value == "2 段，图片 1 张" && u.p.Format() == "mov", "画面是 %s", u.find("pictures").value)
	u.check(u.find("size").value == "1920×1080", "分辨率不对")
	u.change("size", "照片原尺寸")
	u.check(u.p.Size == "photo", "没有改成照片原尺寸")
	u.typeIn("range", "0:00 - 5")
	u.neat()
	u.press("f6")
	u.wait()
	u.check(probe(t, u.outputs[1]).Video().Width == 64, "应当是照片的尺寸")
}

// ---- 设置都存进工程 ----

func TestChangesAreSavedAndReopened(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, append(videos, mics...)...)
	u.goTo(levelPage)
	u.typeIn("gain", "-4.5")
	u.check(u.find("gain").value == "-4.5 dB", "增益是 %s", u.find("gain").value)
	u.typeIn("balance", "abc") // 无效的留在输入框里，esc 放弃
	u.sees("无效数值 'abc'")
	u.press("esc")
	u.check(u.find("balance").value == "L 0.0 dB / R 0.0 dB" && u.focus == "level", "放弃之后不该有变化")
	u.typeIn("balance", "0 / -1.5")
	u.check(u.p.Levels["mic1"].Right == -1.5, "平衡没有改")
	u.reach("balance")
	u.press("right", "right", "right", "right") // 右边先回到 0，再降左边
	l := u.p.Levels["mic1"]
	u.check(l.Left == -0.5 && l.Right == 0, "平衡是 %g / %g", l.Left, l.Right)
	u.reach("gain")
	u.press("left")
	u.check(u.p.Levels["mic1"].Gain == -5, "一格是 0.5 dB")

	u = sit(t, 110, 32)
	u.drop(d, "A.toml")
	u.wait()
	u.check(u.ready && u.p.Levels["mic1"].Gain == -5, "重新打开后不一样")
}

func TestExportSettingsAreRemembered(t *testing.T) {
	d := files(t)
	path := filepath.Join(d, "A.toml")
	u := sit(t, 110, 32)
	u.align(d, append(videos, mics...)...)
	u.goTo(exportPage)
	text, _ := os.ReadFile(path)
	u.check(!strings.Contains(string(text), "[export]"), "什么都没改就不写")
	u.change("audio", "混音")
	u.change("format", "MP4")
	u.change("attach", "原声")
	u.typeIn("mix-mic2", "-3.5")
	u.typeIn("range", "0:09.5 -")
	u.check(u.find("range").value == "0:10–1:00" && u.find("range").note == "", "范围是 %s", u.find("range").value)
	for _, bad := range []string{"abc", "2:00 - 3:00", "0:20 - 0:10"} {
		u.typeIn("range", bad)
		u.check(len(u.dialogs) == 1 && strings.Contains(u.text(), "无效"), "%s 应当无效", bad)
		u.press("esc")
	}
	check := func(o render.Options) {
		t.Helper()
		if o.Audio != project.Mix || !slices.Equal(o.Attach, []string{"original"}) || o.Start != 9.5 ||
			!slices.Equal(o.Mix, []project.Gain{{Track: "mic1"}, {Track: "mic2", DB: -3.5}}) {
			t.Errorf("导出设置是 %+v", o)
		}
	}
	check(u.options_())

	u = sit(t, 110, 32)
	u.drop(d, "A.toml")
	u.wait()
	u.goTo(exportPage)
	check(u.options_())
	u.check(u.target() == filepath.Join(d, "A_synced.mp4"), "路径是 %s", u.target())
}

func TestExportParameters(t *testing.T) {
	eachSize(t, func(t *testing.T, width, height int) {
		d := files(t)
		u := sit(t, width, height)
		u.align(d, "A.mp4", "1a.wav")
		u.goTo(exportPage)
		u.sees("无重编码", "可用", "A_synced.mov")
		values := func(want string, ids ...string) {
			t.Helper()
			var got []string
			for _, id := range ids {
				got = append(got, u.find(id).value)
			}
			u.check(strings.Join(got, " ") == want, "参数是 %s", strings.Join(got, " "))
		}
		values("无重编码 8-bit 4:2:0 160×120 25p PCM 16-bit 48 kHz MOV", "vcodec", "vdepth", "vheight", "vfps", "acodec", "adepth", "arate", "format")
		u.check(u.find("vcodec").note == "源 H.264" && u.find("adepth").note == "同源" && u.find("arate").note == "同源", "来源标注不对")
		u.check(u.find("peak") == nil && u.find("fast") == nil && u.find("abits") == nil, "仍有旧参数")
		u.check(len(u.options.owner) == len(u.options.items)+pick(height >= 26, 2, 0), "组间空行不对")
		u.press("down")
		u.check(u.options.current().id == "audio", "没有跳过固定行")
		u.press("up", "right")
		values("H.265 PCM", "vcodec", "acodec")
		u.check(u.p.Export.Sound == nil && u.find("vrate").usable() && !u.find("vheight").usable() && !u.find("vfps").usable() && u.find("vfps").note == "同源", "重编码参数不对")
		u.change("format", "MKV")
		u.change("attach", "原声")
		u.change("vcodec", "不输出")
		u.check(u.find("vdepth") == nil && u.find("attach") == nil && len(u.options_().Attach) == 0 && u.options_().Video == nil, "仍然输出视频或附带音轨")
		u.check(!u.find("format").usable() && u.find("format").value == "WAV", "容器应固定为 WAV")
		for _, item := range [][2]string{{"FLAC", "flac"}, {"ALAC", "m4a"}, {"AAC", "m4a"}} {
			u.change("acodec", item[0])
			u.check(filepath.Ext(u.target()) == "."+item[1] && u.find("format").value == strings.ToUpper(item[1]), "路径是 %s", u.target())
		}
		u.change("akbps", "192 kbps")
		u.change("vcodec", "H.264")
		values("MKV 原声 AAC 192 kbps", "format", "attach", "acodec", "akbps")
		u.check(u.find("vcodec").note == "同源", "H.264 应同源")
		u.change("acodec", "FLAC")
		u.change("format", "MOV")
		values("ALAC", "acodec")
		u.change("acodec", "AAC")
		values("192 kbps", "akbps")
		u.neat()
	})
}

func TestBitrate(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "A.mp4", "1a.wav")
	u.goTo(exportPage)
	u.change("vcodec", "H.264")
	u.typeIn("vrate", "7.5")
	for _, bad := range []string{"abc", "0"} {
		u.typeIn("vrate", bad)
		u.check(len(u.dialogs) == 1 && strings.Contains(u.text(), "✗"), "%s 应当无效", bad)
		u.press("esc")
		u.check(u.find("vrate").value == "7.5 Mbps", "无效的不生效")
	}
	u.reach("vrate")
	u.press("right")
	steps := len(u.history)
	u.press("right", "right", "right")
	u.check(u.find("vrate").value == "16 Mbps" && len(u.history) == steps, "%s，连续调整算一步", u.find("vrate").value)
	u.press("ctrl+z")
	u.wait()
	u.check(u.find("vrate").value == "7.5 Mbps", "撤销后是 %s", u.find("vrate").value)
}

func TestOutputPath(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "A.mp4", "1a.wav")
	u.goTo(exportPage)
	u.typeIn("output", filepath.Join(d, "own.mov"))
	u.check(u.p.Format() == "mov" && u.target() == filepath.Join(d, "own.mov"), "路径是 %s", u.target())
	u.change("format", "MKV")
	u.check(u.target() == filepath.Join(d, "own.mkv"), "扩展名应当跟着换")
	other := filepath.Join(d, "other place")
	os.Mkdir(other, 0o755)
	u.reach("output")
	u.press("enter")
	u.drop(d, "other place") // 从访达拖入文件夹
	u.press("enter")
	u.check(u.target() == filepath.Join(other, "A_synced.mkv"), "路径是 %s", u.target())
	u.typeIn("output", filepath.Join(d, "own.avi"))
	u.sees("不支持的扩展名")
	u.press("esc")
	u.typeIn("output", "")
	u.check(u.output == "" && u.target() == filepath.Join(d, "A_synced.mkv"), "留空恢复默认")
}

func TestRepair(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "B.mp4", "1b.wav", "2.wav")
	u.goTo(levelPage)
	u.reach("declip")
	u.press("enter")
	u.wait()
	u.check(u.p.Levels["mic1"].Declip && u.find("declip").value == "开" && strings.Contains(u.last(), "削波修复完成"), "没有修复")
	u.press("left")
	u.check(!u.p.Levels["mic1"].Declip, "没有关掉")
}

func TestMix(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "A.mp4", "1a.wav", "2.wav")
	u.goTo(exportPage)
	u.change("audio", "混音")
	u.typeIn("mix-mic2", "")
	u.check(u.find("mix-mic2").value == "不加入", "没有去掉")
	u.sees("至少需要两条")
	u.reach("mix-mic2")
	u.press("right", "left", "left")
	u.check(slices.Equal(u.options_().Mix, []project.Gain{{Track: "mic1"}, {Track: "mic2", DB: -1}}), "混音是 %v", u.options_().Mix)
	u.neat()
}

// ---- 文件和工程 ----

func TestChangeMicAndRemove(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, append(videos, mics...)...)
	u.fileMenu("1b.wav", "机位 2")
	u.wait()
	u.check(names(u.p.Mics[1]) == "1b.wav 2.wav", "机位 2 是 %s", names(u.p.Mics[1]))
	u.press("f5") // 重新对齐也不会改回去
	u.wait()
	u.press("enter")
	u.check(strings.Contains(names(u.p.Mics[1]), "1b.wav"), "机位 2 是 %s", names(u.p.Mics[1]))
	u.fileMenu("C.mp4", "移出工程")
	u.wait()
	_, err := os.Stat(filepath.Join(d, "C.mp4"))
	u.check(u.ready && abs(u.p.End()-50) < 0.1 && err == nil, "长度是 %g", u.p.End())
	u.press("home", "delete")
	u.wait()
	u.check(len(u.p.VideoClips()) == 1 && u.focus == "files", "delete 移出选中的文件")
}

func TestAddingRecordingLater(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "A.mp4")
	u.check(u.p.Sound() == "original", "只有原声")
	u.align(d, "2.wav")
	u.check(u.p.Sound() == "mic1", "有录音之后默认用录音")
}

func TestPicker(t *testing.T) {
	d := files(t)
	t.Chdir(d)
	u := sit(t, 80, 24)
	u.press("a", "down", "space", "space", "up", "space")
	u.sees("✓ 1b.wav")
	u.check(!strings.Contains(u.text(), "✓ 2.wav"), "再按一次取消勾选")
	fg, _ := u.colors("✓ 1b")
	u.check(fg == "mint", "勾选的颜色是 %s", fg)
	u.press("enter")
	u.check(names(u.p.Files()) == "1b.wav", "添加了 %s", names(u.p.Files()))
	u.press("a", "/")
	u.write("nowhere")
	u.sees("路径不存在：nowhere")
	u.write(filepath.Join(d, "B.mp4"))
	u.check(names(u.p.Files()) == "1b.wav B.mp4" && len(u.dialogs) == 0, "添加了 %s", names(u.p.Files()))
	u.press("a", "/")
	u.write(filepath.Dir(d)) // 文件夹则打开
	u.sees("my show")
	u.press("enter", "down", "down", "down", "enter")
	u.check(names(u.p.Files()) == "1b.wav A.mp4 B.mp4", "添加了 %s", names(u.p.Files()))
	u.press("a")
	u.drop(d, "2.wav") // 拖进对话框也可以
	u.check(len(u.p.Files()) == 4 && len(u.dialogs) == 0, "没有添加")
	u.press("a", "backspace")
	u.sees("my show")
	u.press("esc", "l")
	u.sees("日志", "已添加 1 个文件")
	u.press("esc")
	u.check(len(u.dialogs) == 0, "没有关掉")
}

func TestOverwriteAsksFirst(t *testing.T) {
	d := files(t)
	out, path := filepath.Join(d, "A_synced.mov"), filepath.Join(d, "A.toml")
	os.WriteFile(out, []byte("keep"), 0o644)
	os.WriteFile(path, []byte("keep"), 0o644)
	kept := func(path string) bool { text, _ := os.ReadFile(path); return string(text) == "keep" }
	u := sit(t, 80, 24)
	u.drop(d, "A.mp4", "1a.wav")
	u.press("f5")
	u.sees("是否覆盖")
	u.press("esc")
	u.check(u.job == nil && kept(path), "取消就不对齐")
	u.press("f5", "enter")
	u.check(u.job == nil && kept(path), "默认是取消")
	u.press("f5", "left", "enter")
	u.wait()
	u.press("enter", "f6")
	u.check(u.ready && u.page == exportPage && u.job == nil, "先到导出页看参数")
	u.press("f6")
	u.sees("是否覆盖", "覆盖", "取消")
	u.check(kept(out), "问之前就覆盖了")
	u.press("left", "enter")
	u.wait()
	u.check(slices.Equal(u.outputs, []string{out}) && !kept(out), "没有导出")
}

func TestPlaceIsAskedOnce(t *testing.T) {
	eachSize(t, func(t *testing.T, width, height int) {
		d := files(t)
		settings.SetFolder(nil)
		home := filepath.Join(t.TempDir(), "我的工程")
		before, _ := os.ReadDir(d)
		u := sit(t, width, height)
		u.drop(d, "A.mp4", "1a.wav")
		u.press("f5")
		u.sees("工程目录", settings.Suggested(filepath.Join(d, "A.mp4")), "素材所在目录")
		u.press("esc") // 取消就不对齐，下次还会问
		u.check(u.p.Path == "" && u.job == nil && settings.Folder() == nil, "取消之后不该有变化")
		u.press("f5")
		u.pick("其他目录")
		u.write(home)
		u.wait()
		u.press("enter")
		u.check(u.p.Path == filepath.Join(home, "A.toml") && u.ready, "工程在 %s", u.p.Path)
		u.goTo(exportPage)
		u.typeIn("range", "- 0:05")
		u.press("f6")
		u.wait()
		u.check(slices.Equal(u.outputs, []string{filepath.Join(home, "A_synced.mov")}), "导出到 %v", u.outputs)
		after, _ := os.ReadDir(d)
		u.check(len(after) == len(before), "素材文件夹里多了东西")
	})
}

func TestStartPage(t *testing.T) {
	d := files(t)
	for _, name := range []string{"one", "two"} { // 集中放时，不同演出的同名素材不能互相覆盖
		home := filepath.Join(d, "home")
		settings.SetFolder(&home)
		if err := os.MkdirAll(filepath.Join(d, name), 0o755); err != nil {
			t.Fatal(err)
		}
		for _, file := range []string{"A.mp4", "1a.wav"} {
			os.Link(filepath.Join(d, file), filepath.Join(d, name, file))
		}
		u := sit(t, 110, 32)
		u.align(filepath.Join(d, name), "A.mp4", "1a.wav")
		u.check(filepath.Base(u.p.Path) == pick(name == "one", "A.toml", "A 2.toml"), "工程是 %s", u.p.Path)
	}
	u := sit(t, 110, 32)
	text := u.text()
	u.check(strings.Contains(text, "最近工程") && strings.Index(text, "A 2") < strings.Index(text, " A  "), "最近的在前")
	u.check(u.files.current().label == "A 2", "直接回车就能接着做")
	u.neat()
	u.press("down", "enter")
	u.wait()
	u.check(filepath.Base(u.p.Path) == "A.toml" && u.ready, "没有打开")

	u = sit(t, 80, 24)
	u.reach("folder")
	u.press("enter")
	u.pick("素材所在目录")
	u.check(*settings.Folder() == "" && u.find("folder").value == "素材所在目录", "工程目录没有改")
	u.change("appearance", "浅色")
	u.check(u.theme.name == "light" && settings.Appearance() == "light", "外观没有改")

	bad := filepath.Join(d, "A.mp4", "x")
	settings.SetFolder(&bad)
	u.drop(d, "A.mp4", "1a.wav")
	u.press("f5")
	u.check(strings.Contains(u.last(), "不可用") && u.p.Path == "" && settings.Folder() == nil, "目录不能用时要说明")
}

func TestLeftovers(t *testing.T) {
	files(t)
	system := t.TempDir()
	t.Setenv("TMPDIR", system)
	t.Setenv("TMP", system) // Windows
	dead := exec.Command("ffmpeg", "-version")
	dead.Run()
	old := filepath.Join(system, "bootleg-"+strconv.Itoa(dead.Process.Pid)+"-abc")
	os.Mkdir(old, 0o755)
	os.WriteFile(filepath.Join(old, "clip.mkv"), make([]byte, 3_000_000), 0o644)
	u := sit(t, 80, 24)
	u.sees("残留临时文件", "3.0 MB")
	u.neat()
	u.reach("leftovers")
	u.press("enter")
	_, err := os.Stat(old)
	u.check(os.IsNotExist(err) && u.find("leftovers") == nil, "没有删掉")
}

// ---- 时间线 ----

func TestSwitchingCameras(t *testing.T) {
	eachSize(t, func(t *testing.T, width, height int) {
		d := files(t)
		u := sit(t, width, height)
		u.align(d, "P.mp4", "C.mp4", "A.mp4", "B.mp4", "2.wav")
		u.sees("视频 1", "视频 2", "机位 1")
		u.press("tab", "tab")
		u.sees("视频 1", "视频 2", " P ", "输出", "╷0:30", "0:00.000  开头")
		u.neat()
		p := 1 + slices.IndexFunc(u.p.Videos[:], func(c []*project.Clip) bool { return names(c) == "P.mp4" })
		other := 3 - p
		u.moveCursor(35.7)
		now, _ := u.scene()
		u.press(string(rune('0' + 3 - now.Video)))
		u.check(len(u.p.Cuts) == 1 && strings.Contains(u.last(), "对齐到关键帧，偏移"), "没有切换：%s", u.last())
		u.sees("切换点 0:3")
		u.press("enter")
		u.pick(laneName(true, now.Video))
		u.check(len(u.p.Cuts) == 0 || len(load(t, u.p.Path).Cuts) == len(u.p.Cuts), "没有存下来")
		u.moveCursor(45)
		u.press(string(rune('0' + 3 - now.Video)))
		cuts := len(u.p.Cuts)
		u.check(cuts > 0, "没有切换")
		u.press("enter")
		u.pick("删除切换点")
		u.check(len(u.p.Cuts) == cuts-1 && u.focus == "timeline", "没有删掉")
		u.moveCursor(5) // 只有 A 有画面
		u.press("enter")
		u.pick(laneName(true, p))
		u.check(strings.Contains(u.last(), "没有画面"), "切过去了：%s", u.last())
		u.press(string(rune('0'+other)), "4")
		u.check(u.last() == "没有视频 4", "说的是 %s", u.last())
		u.moveCursor(0)
		u.press("delete")
		u.neat()
	})
}

func TestMainCameraAndSingleCamera(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "P.mp4", "B.mp4", "2.wav")
	u.fileMenu("P.mp4", "视频 3")
	u.wait()
	u.fileMenu("B.mp4", "视频 1")
	u.wait()
	u.check(names(u.p.Videos[0]) == "B.mp4" && names(u.p.Videos[2]) == "P.mp4", "没有移动")
	u.sees("视频 3")
	u.check(filepath.Base(u.p.DefaultOutput()) == "B_synced.mov", "名字跟着视频 1")

	u = sit(t, 110, 32)
	u.align(d, "A.mp4", "2.wav")
	if len(u.dialogs) > 0 {
		u.press("left", "enter")
		u.wait()
		u.press("enter")
	}
	u.goTo(timePage)
	u.press("2")
	u.check(u.last() == "没有视频 2" && !strings.Contains(u.text(), "输出"), "只有一路")
	u.press("enter")
	u.check(len(u.dialogs) == 0 && strings.Contains(u.last(), "没有可编辑"), "没有可以编辑的")
}

func TestEverythingAtOnce(t *testing.T) {
	eachSize(t, func(t *testing.T, width, height int) {
		d := files(t)
		all := []string{"A.mp4", "P.mp4", "2.wav"}
		for _, x := range [][2]string{{"P.mp4", "Q.mp4"}, {"P.mp4", "R.mp4"}, {"2.wav", "3.wav"}, {"2.wav", "4.wav"}, {"2.wav", "5.wav"}} {
			if err := os.Link(filepath.Join(d, x[0]), filepath.Join(d, x[1])); err != nil {
				t.Fatal(err)
			}
			all = append(all, x[1])
		}
		u := sit(t, width, height)
		u.align(d, all...)
		u.check(len(u.p.Lanes()) == 4 && len(u.p.Tracks()) == 8, "%d 路视频，%d 条音轨", len(u.p.Lanes()), len(u.p.Tracks()))
		u.goTo(timePage)
		u.sees("视频 4", "输出", "机位 4", "╷0:30", "0:00.000  开头")
		u.neat()
		u.goTo(levelPage)
		u.sees(u.tracks.names...)
		u.neat()
		u.goTo(exportPage)
		u.reach("audio")
		u.press("enter")
		u.sees("原声 4", "机位 4", "混音")
		u.press("esc")
		u.reach("attach")
		u.press("enter", "space", "down", "space", "down", "space", "enter")
		u.check(len(u.p.Export.Attach) == 3, "附带了 %v", u.p.Export.Attach)
		u.change("audio", "混音")
		u.check(u.find("mix-mic4").value == "0.0 dB" && u.find("mix-original4").value == "不加入", "混音不对")
	})
}

func TestNarrowGaps(t *testing.T) {
	// 空档占不满一格时，点它那一格也要选中，同一张图才能放进每一个空档
	d := files(t)
	p := project.New(filepath.Join(d, "gaps.toml"))
	for i, start := range []float64{0, 21, 42.5, 1000, 1020.7, 2000} {
		path := filepath.Join(d, string(rune('t'+i))+".mp4")
		os.Link(filepath.Join(d, "A.mp4"), path)
		c, err := p.Add(background, path)
		if err != nil {
			t.Fatal(err)
		}
		c.Place(start)
		p.Move(c, 0)
	}
	if err := p.Save(); err != nil {
		t.Fatal(err)
	}
	u := sit(t, 110, 32)
	u.drop(d, "gaps.toml")
	u.wait()
	u.goTo(timePage)
	gaps := u.visuals()
	u.check(len(gaps) == 5, "空档有 %d 个", len(gaps))
	seen := map[int]bool{}
	for i, g := range gaps {
		x := u.column(g.Start, u.columns(lineMargin))
		if seen[x] {
			continue // 与前一个空档在同一格，只能放大或按 n
		}
		seen[x] = true
		u.send(tea.MouseClickMsg{X: margin + lineMargin + x, Y: 3, Button: tea.MouseLeft})
		u.check(u.gap() == i+1, "第 %d 个空档没有选中，光标在 %g", i+1, u.cursor)
	}
	u.press("home")
	for i := range gaps {
		u.press("n")
		u.check(u.gap() == i+1, "n 应当到第 %d 个", i+1)
		u.drop(d, "poster.png")
	}
	for i, v := range u.visuals() {
		u.check(filepath.Base(v.Picture) == "poster.png", "第 %d 个空档没有图片", i+1)
	}
}

func TestZoomAndCursor(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, append(videos, "2.wav")...)
	u.goTo(timePage)
	u.press("-")
	u.check(u.view == [2]float64{0, u.p.End()}, "已经是全长")
	u.moveCursor(40)
	u.press("+", "+", "+", "+", "+", "+")
	u.check(abs(u.view[1]-u.view[0]-narrowest) < 1e-6 && u.view[0] <= 40 && 40 <= u.view[1], "范围是 %v", u.view)
	u.press("end")
	u.check(abs(u.view[1]-u.p.End()) < 1e-6, "应当到结尾")
	u.press("home", "left")
	u.check(u.view[0] == 0 && u.cursor == 0, "应当在开头")
	u.press("shift+right", "shift+tab")
	u.check(u.page == levelPage && u.cursor > 0, "两页共用光标")
	u.neat()
}

func TestGapPicture(t *testing.T) {
	d := files(t)
	u := sit(t, 80, 24)
	u.align(d, "A.mp4", "B.mp4", "2.wav")
	u.goTo(timePage)
	u.press("n", "enter")
	u.pick("图片…")
	u.sees("选择图片", "poster.png")
	u.press("end", "enter")
	u.check(u.visuals()[0].Picture != "", "没有放图片")
	u.press("enter")
	u.pick("黑场")
	u.check(u.visuals()[0].Picture == "", "没有改回黑场")
	u.goTo(filesPage)
	u.drop(d, "poster.png")
	u.check(strings.Contains(u.last(), "图片只能放在"), "说的是 %s", u.last())
}

func TestMixedSizes(t *testing.T) {
	d := files(t)
	if out, err := exec.Command("ffmpeg", "-v", "error", "-i", filepath.Join(d, "A.mp4"), "-vf", "scale=80:60", "-c:v", "libx264",
		"-preset", "ultrafast", "-g", "50", "-c:a", "copy", filepath.Join(d, "A2.mp4")).CombinedOutput(); err != nil {
		t.Fatalf("%v %s", err, out)
	}
	u := sit(t, 110, 32)
	u.align(d, "A2.mp4", "B.mp4", "C.mp4", "2.wav")
	u.goTo(exportPage)
	u.check(u.find("size").value == "160×120" && u.find("convert0").value == "A2.mp4" &&
		strings.HasSuffix(u.find("convert0").note, "80×60 → 160×120 · 0:20"), "转码：%+v", u.find("convert0").note)
	u.neat()
	u.change("size", "80×60")
	u.check(load(t, u.p.Path).Size == "80x60" && u.find("convert1").value == "C.mp4", "规格没有改")
	u.change("size", "160×120")
	u.check(u.p.Size == "auto", "默认的规格不用记")
}

// ---- 撤销 ----

func TestUndo(t *testing.T) {
	eachSize(t, func(t *testing.T, width, height int) {
		d := files(t)
		u := sit(t, width, height)
		undo := func() { u.press("ctrl+z"); u.wait() }
		saved := func() string { text, _ := os.ReadFile(u.p.Path); return string(text) }
		undo()
		u.check(strings.Contains(u.last(), "没有可撤销"), "说的是 %s", u.last())
		u.align(d, "A.mp4", "B.mp4", "1a.wav", "2.wav")
		states := []string{saved()}
		changed := func() {
			t.Helper()
			u.check(saved() != states[len(states)-1], "没有变化")
			states = append(states, saved())
		}
		u.goTo(levelPage)
		u.typeIn("gain", "-7")
		changed()
		u.press("left", "left", "left") // 连续调整算一步
		changed()
		u.goTo(timePage)
		u.press("n")
		u.drop(d, "poster.png")
		changed()
		u.goTo(exportPage)
		u.change("vcodec", "H.264")
		changed()
		u.typeIn("range", "- 0:30")
		changed()
		u.change("attach", "原声")
		changed()
		u.fileMenu("2.wav", "移出工程")
		u.wait()
		changed()
		u.fileMenu("1a.wav", "起始位置")
		u.write("0:05")
		u.wait()
		changed()
		for i := len(states) - 2; i >= 0; i-- { // 在哪一页都能撤销，而且留在那一页
			u.goTo(i % 4)
			undo()
			u.check(saved() == states[i] && u.p.Text() == states[i] && u.page == i%4 && u.ready, "第 %d 步没有撤销好", i)
			u.neat()
		}
		undo()
		u.check(strings.Contains(u.last(), "没有可撤销") && saved() == states[0], "多撤销了")
		u.goTo(exportPage)
		u.check(u.find("range").value == "0:00–"+brief(u.p.End(), 0) && u.find("attach").value == "无" && u.p.Export.Video == nil, "导出页没有跟着回去")
	})
}

func TestUndoWhileTypingAndAcrossProjects(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "A.mp4", "1a.wav")
	u.goTo(exportPage)
	u.typeIn("output", filepath.Join(d, "名字.mkv"))
	text := u.p.Text()
	u.reach("range")
	u.press("enter", "9", "ctrl+z") // 还没生效的文字：只取消编辑
	u.check(len(u.dialogs) == 0 && u.p.Text() == text, "撤销了别的")
	u.change("vcodec", "H.264")
	u.change("format", "MOV")
	u.press("ctrl+z")
	u.wait()
	u.check(filepath.Base(u.target()) == "名字.mkv" && u.p.Export.Video != nil, "路径是 %s", u.target())
	u.drop(d, "2.wav") // 加进来还没对齐的文件也能撤销
	u.check(len(u.p.Files()) == 3 && !u.ready, "没有加进来")
	u.press("ctrl+z")
	u.wait()
	u.check(len(u.p.Files()) == 2 && u.ready, "没有撤销")
	u.open(u.p.Path)
	u.wait()
	u.job = &job{}
	u.press("ctrl+z")
	u.check(u.last() == "正在处理", "处理时不能撤销")
	u.job = nil
	u.press("ctrl+z")
	u.check(strings.Contains(u.last(), "没有可撤销"), "不能撤销到别的工程")
}

// ---- 后台任务 ----

func TestCancelAndQuit(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.drop(d, "A.mp4", "2.wav")
	endless := func(ctx context.Context, j *job) (func(), error) {
		for ctx.Err() == nil {
			j.progress(0.5, "")
			time.Sleep(time.Millisecond)
		}
		return nil, ctx.Err()
	}
	u.start("对齐", endless)
	u.send(nil)
	for range 5 {
		u.receive(<-u.msgs)
	}
	u.sees("取消任务", "对齐", "%")
	u.neat()
	u.drop(d, "B.mp4") // 处理期间不能加文件
	u.check(len(u.p.Files()) == 2 && u.last() == "正在处理", "加进来了")
	u.press("esc")
	u.wait()
	u.check(u.last() == "已取消" && !strings.Contains(u.text(), "取消任务"), "没有取消")
	u.start("坏了", func(context.Context, *job) (func(), error) { panic("糟糕") })
	u.wait()
	u.check(u.last() == "意外错误：糟糕" && u.tone == "coral", "说的是 %s", u.last())
	u.press("f5", "ctrl+q")
	u.wait()
	_, err := os.Stat(filepath.Join(d, "A.toml"))
	u.check(u.quit && os.IsNotExist(err), "没有退出")
}

func TestFailedAndFinishedExport(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("用文件夹权限制造失败，Windows 上不起作用")
	}
	d := files(t)
	var calls [][]string
	desktop.Open = func(name string, args ...string) { calls = append(calls, append([]string{name}, args...)) }
	defer func() { desktop.Open = func(string, ...string) {} }()
	u := sit(t, 110, 32)
	u.align(d, "A.mp4", "2.wav")
	u.goTo(exportPage)
	os.Chmod(d, 0o555) // 不能写
	u.press("f6")
	u.wait()
	u.check(len(calls) > 0, "没有通知：%s", u.last())
	last := func() string { return strings.Join(calls[len(calls)-1], " ") }
	u.check(strings.Contains(last(), "没有完成") && u.tone == "coral" && len(u.outputs) == 0, "通知是 %v", calls)
	os.Chmod(d, 0o755)
	u.press("f6")
	u.wait()
	u.sees("在访达中显示", "导出完成")
	u.check(strings.Contains(last(), "导出完成：A_synced.mov") && u.focus == "reveal", "通知是 %v", calls)
	u.press("enter")
	u.check(last() == "open -R "+u.outputs[0], "打开的是 %s", last())
	_, err := os.Stat(filepath.Join(d, ".bootleg-tmp"))
	u.check(os.IsNotExist(err), "临时文件夹还在")
}

func TestListen(t *testing.T) {
	saved := render.WindowOptions
	render.WindowOptions = slices.Concat(saved, []string{"--vo=null", "--ao=null", "--force-window=no"})
	defer func() { render.WindowOptions = saved }()
	d := files(t)
	real, played := play, []string{}
	defer func() { play = real }()
	play = func(command []string) *player {
		played = append(played, command[len(command)-1])
		return running("ffmpeg", "-v", "quiet", "-re", "-f", "lavfi", "-i", "anullsrc", "-t", "60", "-f", "null", "-")
	}
	u := sit(t, 80, 24)
	u.press("space", "f7")
	u.check(len(played) == 0 && u.last() == "未对齐", "没有东西可听")
	u.align(d, "A.mp4", "B.mp4", "2.wav")
	u.reach(filepath.Join(d, "2.wav"))
	for page := range pages { // 每一页都能用空格听；文件页选中录音时试听对齐
		u.goTo(page)
		before := u.player
		played = nil
		u.press("space")
		u.wait()
		if page == 0 {
			u.check(len(played) == 1 && strings.HasSuffix(played[0], "check.wav"), "播放了 %v", played)
		} else {
			u.check(len(played) == 0 && u.live.window != nil && u.live.window.Alive() && !u.live.window.Paused(), "没有播放：%s", u.last())
		}
		if before != nil {
			<-before.done // 再次预览会先关掉上一个
		}
		u.press("f7")
		u.wait()
		u.check(len(played) == pick(page == 0, 2, 1) && strings.HasSuffix(played[len(played)-1], "check.wav"), "播放了 %v", played)
		u.sees("L 原声")
	}
	folder, last, window := u.folder, u.player, u.live.window
	u.close()
	<-last.done
	u.check(!window.Alive(), "播放窗口还在")
	_, err := os.Stat(folder)
	u.check(os.IsNotExist(err), "预览文件还在")
}

func running(command ...string) *player {
	p := &player{exec.Command(command[0], command[1:]...), make(chan struct{})}
	p.cmd.Start()
	go func() { p.cmd.Wait(); close(p.done) }()
	return p
}

// ---- 显示和鼠标 ----

func TestEachColorHasOneMeaning(t *testing.T) {
	for _, name := range []string{"dark", "light"} {
		t.Run(name, func(t *testing.T) {
			d := files(t)
			settings.SetAppearance(name)
			u := sit(t, 110, 32)
			is := func(text, fg, bg string) {
				t.Helper()
				a, b := u.colors(text)
				if fg != "" && a != fg || bg != "" && b != bg {
					t.Errorf("%q 是 %s / %s，应当是 %s / %s\n%s", text, a, b, fg, bg, u.text())
				}
			}
			u.drop(d, "A.mp4", "2.wav")
			is("• ", "muted", "")
			is("对齐  ", "", "orchid")
			u.press("enter")
			u.wait()
			u.press("enter")
			is("视频 1", "lavender", "")
			is("机位 1", "glacier", "")
			is("✓ ", "mint", "")
			is("> ", "orchid", "")
			u.goTo(exportPage)
			is("无重编码", "mint", "")
			is("← ", "line", "")
			u.change("vcodec", "H.264")
			u.reach("vcodec")
			is("← ", "orchid", "")
			is(" →", "orchid", "")
			is("H.264", "mint", "")
			for page := range pages {
				u.goTo(page)
				u.neat()
			}
		})
	}
}

func TestAppearance(t *testing.T) {
	files(t)
	u := sit(t, 110, 32)
	u.press("t")
	u.check(u.theme.name == "light" && settings.Appearance() == "light", "应当是浅色")
	u.neat()
	u.press("t")
	u.check(settings.Appearance() == "auto" && u.theme.name == pick(desktop.Dark(), "dark", "light"), "应当跟随系统")
	u.press("?")
	u.sees("通用", "其他页：从光标处播放、暂停", "播放窗口")
	u.press("end")
	for range 60 {
		u.press("down")
	}
	u.sees("功能键", "试听对齐")
	u.press("?")
	u.check(len(u.dialogs) == 0, "再按一次关掉")
}

// TestEnglish 用英文走遍四页和各种对话框：不漏中文，名称和按键提示都放得下。
func TestEnglish(t *testing.T) {
	t.Cleanup(func() { lang.Use(lang.Chinese) })
	for _, size := range sizes {
		d := files(t)
		t.Chdir(d)
		u := sit(t, size[0], size[1])
		look := func(where string) {
			t.Helper()
			for line := range strings.Lines(strings.ReplaceAll(u.text()+strings.Join(u.messages, "\n"), "中文", "")) {
				if strings.ContainsFunc(line, func(r rune) bool { return unicode.Is(unicode.Han, r) || strings.ContainsRune("，。、：（）", r) }) {
					t.Errorf("%s漏了中文：%s", where, line)
				}
			}
			for _, r := range []*rows{&u.level, &u.options, &u.files} {
				for _, x := range r.items {
					if !r.files && lipgloss.Width(x.label) > labelWidth() || r.files && x.id == "" && lipgloss.Width(x.label) > 20 {
						t.Errorf("%s的名称太长：%s", where, x.label)
					}
				}
			}
			keys := u.available()
			if hints := ansi.Strip(u.hints(u.inner(), keys...)); !strings.HasSuffix(hints, keys[len(keys)-1]) {
				t.Errorf("%s的按键提示放不下：%s", where, hints)
			}
			if len(u.dialogs) == 0 {
				u.neat()
			}
		}
		u.change("language", "English")
		u.check(settings.Language() == lang.English && lang.Now() == lang.English, "没有换成英文")
		u.messages = nil // 换语言之前的消息
		look("首页")
		u.reach("folder")
		u.press("enter")
		look("工程目录")
		u.press("esc", "a")
		look("选择文件")
		u.press("esc")
		u.drop(d, "A.mp4", "B.mp4", "P.mp4", "1a.wav", "1b.wav", "2.wav")
		look("对齐前")
		u.press("f5")
		u.wait()
		look("对齐结果")
		u.sees("Alignment", "aligned")
		u.press("enter")
		look("对齐后")
		u.reach(u.p.VideoClips()[0].File)
		u.press("enter")
		look("文件菜单")
		u.press("esc", "tab")
		look("电平")
		u.reach("gain")
		u.press("enter")
		u.write("abc")
		look("无效增益")
		u.press("esc", "tab", "enter")
		look("时间线")
		u.press("esc", "n", "enter")
		look("空档")
		u.press("esc", "tab")
		for _, codec := range []string{"", "h265", "h264", "off"} {
			u.setVideo(codec)
			look("导出 " + codec)
		}
		u.setVideo("h264")
		u.reach("range")
		u.press("enter")
		look("范围")
		u.write("0:00 - 0:04")
		u.press("f6")
		u.wait()
		look("导出完成")
		u.press("f6")
		look("覆盖")
		u.press("esc", "?")
		look("按键")
		u.check(u.dialogs[0].(*page).body.TotalLineCount() == strings.Count(keys, "\n"), "按键说明折行了")
		for range 40 {
			u.press("down")
		}
		look("按键末尾")
		u.press("esc", "l")
		look("日志")
		u.press("esc", "ctrl+z")
		u.wait()
		look("撤销")
		lang.Use(lang.Chinese)
	}
}

func TestMouse(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	click := func(x, y int) { u.send(tea.MouseClickMsg{X: x, Y: y, Button: tea.MouseLeft}) }
	u.align(d, "A.mp4", "B.mp4", "2.wav")
	click(10, 4)
	u.check(u.clip.Name() == "A.mp4" && len(u.dialogs) == 0, "先选中")
	click(10, 4)
	u.check(len(u.dialogs) == 1, "再点一下才编辑")
	u.press("esc")
	click(40, 1)
	u.check(u.page == exportPage, "在第 %d 页", u.page)
	click(14, 4)
	u.pick("H.265")
	u.check(u.p.Export.Video.Codec == "h265" && u.focus == "options", "没有换视频编码")
	click(26, 1)
	click(50, 10)
	u.check(u.page == levelPage && u.focus == "waves" && u.cursor > 10, "光标在 %g", u.cursor)
}

// TestEveryControlIsReachable 每一页的每个控件、每一行参数都能用 ↑↓ 走到，走到时都在屏幕里。
func TestEveryControlIsReachable(t *testing.T) {
	eachSize(t, func(t *testing.T, width, height int) {
		d := files(t)
		u := sit(t, width, height)
		u.align(d, "A.mp4", "B.mp4", "P.mp4", "2.wav")
		for page := range pages {
			u.goTo(page)
			if page == exportPage {
				u.change("vcodec", "H.264")
				u.change("audio", "混音")
			}
			for range 40 {
				u.press("up")
			}
			seen := map[string]bool{}
			for range 40 {
				seen[u.focus] = true
				if r := u.list(); r != nil {
					seen[r.current().id] = true
					u.sees("> " + r.current().label)
				}
				u.press("down")
			}
			for _, id := range u.chain() {
				u.check(seen[id], "走不到 %s", id)
			}
			if r := u.now(); r != nil {
				for _, i := range r.usable() {
					u.check(seen[r.items[i].id], "走不到 %s", r.items[i].id)
				}
			}
			u.neat()
		}
	})
}

func TestTinyWindow(t *testing.T) {
	d := files(t)
	u := sit(t, 110, 32)
	u.align(d, "A.mp4", "B.mp4", "P.mp4", "1a.wav", "2.wav")
	for _, s := range [][2]int{{1, 1}, {10, 5}, {30, 10}, {40, 60}, {200, 12}} {
		u.send(tea.WindowSizeMsg{Width: s[0], Height: s[1]})
		for page := range pages {
			u.goTo(page)
			u.press("enter", "esc", "?", "esc", "a", "esc", "down", "up")
		}
	}
}

func TestWindowsPaths(t *testing.T) {
	for text, want := range map[string][]string{
		`"C:\a b\c.mp4" D:\one.wav "\\server\two files\x.wav"`: {`C:\a b\c.mp4`, `D:\one.wav`, `\\server\two files\x.wav`},
		`"C:\" C:\it's.wav`: {`C:\`, `C:\it's.wav`},
		`"C:\a b`:           nil,
	} {
		if got := splitPaths(text, true); !slices.Equal(got, want) {
			t.Errorf("%q 读成 %q", text, got)
		}
	}
}

func TestPaths(t *testing.T) {
	d := t.TempDir()
	a, b := filepath.Join(d, "a b's.wav"), filepath.Join(d, "c.wav")
	os.WriteFile(a, nil, 0o644)
	os.WriteFile(b, nil, 0o644)
	cases := map[string][]string{
		a: {a}, `"` + a + `" ` + b: {a, b}, a + "\n": {a}, "nothing": nil, b + " nothing": nil, `"` + a: nil, d: nil,
	}
	if filepath.Separator != '\\' {
		cases[`'`+b+`'`] = []string{b}
		cases[strings.NewReplacer(" ", `\ `, "'", `\'`).Replace(a)+" "+b] = []string{a, b}
	}
	for text, want := range cases {
		if got := parsePaths(text); !slices.Equal(got, want) {
			t.Errorf("%q 读成 %q", text, got)
		}
	}
}
