package cli

import (
	"errors"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/footage"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/render"
)

func TestParse(t *testing.T) {
	var file, output string
	var rest, tracks []string
	var yes, dry bool
	var gain *float64
	parse := func(line string) error {
		file, output, rest, tracks, yes, dry, gain = "", "", nil, nil, false, false, nil
		c := &command{name: "x"}
		c.place("FILE", "", one(&file, text))
		c.place("REST", "", all(&rest)).several().maybe()
		c.option("-o --output", "FILE", "", one(&output, text))
		c.option("--tracks", "TRACK", "", all(&tracks)).several().only("a", "b")
		c.option("--gain", "DB", "", given(&gain, decimal))
		c.toggle("-y --overwrite", "", &yes)
		c.toggle("--dry-run", "", &dry)
		return c.parse(strings.Fields(line))
	}
	for _, line := range []string{
		"f r1 r2 -y -o out --tracks a b --gain -3",
		"-y --output=out f r1 r2 --tracks a b --gain=-3",
		"--tracks a b --gain -3 -yo out f r1 r2",
		"--tr a b --over -oout --ga -3 -- f r1 r2",
	} {
		if err := parse(line); err != nil {
			t.Errorf("%s：%v", line, err)
		} else if file != "f" || output != "out" || !yes || dry || *gain != -3 ||
			!slices.Equal(rest, []string{"r1", "r2"}) || !slices.Equal(tracks, []string{"a", "b"}) {
			t.Errorf("%s 读成了 %q %q %q %q %t %t %v", line, file, output, rest, tracks, yes, dry, *gain)
		}
	}
	for line, message := range map[string]string{
		"": "缺少 FILE", "f --tracks": "后面缺少", "f --tracks c": "不能是 c", "f --gain x": "不是数字", "f --gain inf": "不是数字",
		"f -z": "没有 -z", "f --nothing": "没有 --nothing", "f --": "", "f --overwrite=1": "不带数值", "f --o x": "请写完整",
	} {
		if err := parse(line); message == "" != (err == nil) || err != nil && !strings.Contains(err.Error(), message) {
			t.Errorf("%s 应当报错 %q，得到 %v", line, message, err)
		}
	}
	if err := parse("f --help"); !errors.Is(err, errHelp) {
		t.Errorf("应当显示说明：%v", err)
	}
}

func TestEncodingIsInferred(t *testing.T) {
	apply := func(wav bool, line string) (*project.Project, error) {
		var e encoding
		c := &command{}
		e.add(c)
		if err := c.parse(strings.Fields(line)); err != nil {
			t.Fatal(err)
		}
		p := project.New("p.toml")
		p.Export.Format = "mkv"
		if wav {
			p.Export.Format = "wav"
		}
		return p, e.apply(p)
	}
	p, err := apply(false, "--video-bitrate 12 --audio-bitrate 320")
	if err != nil || p.Export.Video.Codec != "h264" || p.Export.Video.Mbps != 12 || p.Export.Sound.Codec != "aac" || p.Export.Sound.KBPS != 320 {
		t.Errorf("%+v %+v %v", p.Export.Video, p.Export.Sound, err)
	}
	if p, err := apply(true, "--audio-rate 44100"); err != nil || p.Export.Sound.Codec != "pcm" || p.Export.Sound.Rate != 44100 {
		t.Errorf("%+v %v", p.Export.Sound, err)
	}
	if p, err := apply(true, "--audio-codec source"); err != nil || p.Export.Sound != nil {
		t.Errorf("%+v %v", p.Export.Sound, err)
	}
	for _, line := range []string{"--audio-rate 44100", "--audio-codec pcm --audio-bitrate 128", "--audio-codec aac --audio-depth 24",
		"--video-codec copy --video-height 720", "--audio-codec lossless --audio-bitrate 128", "--audio-codec source --audio-rate 48000"} {
		if _, err := apply(false, line); err == nil {
			t.Errorf("应当报错：%s", line)
		}
	}
}

func commandLine(t *testing.T) func(int, string) string {
	t.Helper()
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())
	t.Setenv("COLUMNS", "80")
	t.Setenv("BOOTLEG_LANG", "zh")
	encoders := compress.Encoders
	t.Cleanup(func() { compress.Encoders = encoders })
	compress.Encoders = func() []string { return nil } // 只用软件编码
	return func(want int, line string) string {
		t.Helper()
		said, err := os.Create(filepath.Join(t.TempDir(), "said"))
		if err != nil {
			t.Fatal(err)
		}
		stdout, stderr := os.Stdout, os.Stderr
		os.Stdout, os.Stderr = said, said
		code := Main(strings.Fields(line))
		os.Stdout, os.Stderr = stdout, stderr
		said.Close()
		raw, _ := os.ReadFile(said.Name())
		if code != want {
			t.Fatalf("bootleg %s 的退出码是 %d：\n%s", line, code, raw)
		}
		return string(raw)
	}
}

// TestWholeWorkflow 只用命令行走完整个流程。
func TestWholeWorkflow(t *testing.T) {
	a, _, _, _ := footage.Show(t, footage.H264)
	t.Chdir(filepath.Dir(a))
	run := commandLine(t)
	contains := func(text string, parts ...string) {
		t.Helper()
		for _, part := range parts {
			if !strings.Contains(text, part) {
				t.Errorf("没有 %q：\n%s", part, text)
			}
		}
	}

	contains(run(0, "new s.toml A.mp4 B.mp4 mic.wav"), "工程    s.toml", "总长 00:00:50.000", "空档 1（10.0 秒）：黑场", "✓ 3 个文件全部有位置")
	contains(run(1, "new s.toml A.mp4"), "已存在")
	contains(run(0, "add s.toml P.mp4"), "视频2")
	contains(run(0, "clip s.toml P --track video3"), "视频3  ")
	contains(run(1, "clip s.toml mic --track video2"), "是录音")
	contains(run(0, "clip s.toml P --remove"), "空档 1")
	options := render.WindowOptions
	render.WindowOptions = append(options, "--vo=null", "--ao=null", "--force-window=no")
	defer func() { render.WindowOptions = options }()
	contains(run(0, "preview s.toml --at 20 --duration 1"), "a 切换音轨")
	contains(run(1, "preview s.toml --at 90"), "时间范围无效")
	contains(run(0, "level s.toml mic1 --gain -6"), "增益 -6.0")
	contains(run(0, "wave s.toml --track mic1 --end 20"), "机位1 mic1", "⣿", "0:00:00")
	contains(run(1, "gap s.toml 2 --black"), "没有第 2 个空档（共 1 个）")
	contains(run(2, "gap s.toml"), "--image 或 --black")

	saved, _ := os.ReadFile("s.toml")
	contains(run(0, "export s.toml --end 8"), "总长    0:00:08", "输出    ")
	contains(run(1, "export s.toml --end 8"), "已存在")
	run(0, "export s.toml --end 8 -o x.m4a --audio-bitrate 128")
	contains(run(0, "export s.toml --dry-run --mix mic1=0 original2=-6"), "命令    ffmpeg", "未生成文件")
	if after, _ := os.ReadFile("s.toml"); string(after) != string(saved) {
		t.Error("导出的参数只管这一次，不应写进工程")
	}
	for _, name := range []string{"x.m4a", "mic.wav", "P.mp4"} {
		if _, err := os.Stat(name); err != nil {
			t.Error(err)
		}
	}
	contains(run(0, "sync A.mp4 mic.wav --end 5 -y"), "置信度  高", "偏移    -8000.0 ms", "A_synced.mov")
	contains(run(0, "cut A.mp4 --start 5"), "起点    4.000 秒", "A_cut.mp4")
	contains(run(0, "info A.mp4"), "160x120", "48000 Hz, 2 声道")
	contains(run(1, "info none.mp4"), "文件不存在")
	contains(run(2, "nothing"), "没有 nothing 这条命令")
	contains(run(0, "gap -h"), "用法：bootleg gap PROJECT [N]")
}

func TestPicks(t *testing.T) {
	t.Chdir(t.TempDir())
	run := commandLine(t)
	footage.WAV(t, "mic.wav", footage.Sound(0, 20), 0.7)
	p, err := project.Create(t.Context(), "p.toml", project.Sources{Auto: []string{"mic.wav"}}, false, project.Report{})
	if err != nil {
		t.Fatal(err)
	}
	p.Export.Format = "wav"
	p.Picks = []project.Pick{{Start: 6, End: 8.5, Name: "a/b:c"}, {Start: 12, End: 16}}
	if err := p.Save(); err != nil {
		t.Fatal(err)
	}
	for _, cmd := range []string{"info", "show"} {
		if got := run(0, cmd+" p.toml"); !strings.Contains(got, "选段\n  01  00:00:06.000 → 00:00:08.500  a/b:c\n  02  00:00:12.000 → 00:00:16.000\n") {
			t.Error(got)
		}
	}
	const args = "export p.toml -o songs.wav"
	if got := run(0, args+" --dry-run"); !strings.Contains(got, "01 a-b-c.wav  0:06.000") || !strings.Contains(got, "02.wav        0:12.000") {
		t.Error(got)
	}
	if _, err := os.Stat("songs"); !os.IsNotExist(err) {
		t.Fatal("试运行留下了文件夹")
	}
	run(0, args)
	for _, f := range p.PickFiles("songs.wav") {
		if _, err := os.Stat(f.Path); err != nil {
			t.Error(err)
		}
	}
	if _, err := os.Stat("songs.wav"); !os.IsNotExist(err) {
		t.Fatal("逐段导出不应生成合并文件")
	}
	run(0, args+" -y --force")
	for flags, want := range map[string]float64{"--merge": 10, "--start 0": 16, "--end 9": 3} {
		run(0, args+" -y --force "+flags)
		if m, err := media.Probe(t.Context(), "songs.wav"); err != nil || math.Abs(m.Duration-want) > 0.001 {
			t.Error(flags, m, err)
		}
	}
}
