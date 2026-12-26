package cli

import (
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/footage"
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

// TestWholeWorkflow 只用命令行走完整个流程。
func TestWholeWorkflow(t *testing.T) {
	a, _, _, _ := footage.Show(t, footage.H264)
	t.Chdir(filepath.Dir(a))
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())
	t.Setenv("COLUMNS", "80")
	t.Setenv("BOOTLEG_LANG", "zh")
	run := func(want int, line string) string {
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
	if render.HasWindow() {
		render.WindowOptions = append(render.WindowOptions, "--vo=null", "--ao=null", "--force-window=no")
		contains(run(0, "preview s.toml --at 20 --duration 1"), "a 切换音轨")
		contains(run(1, "preview s.toml --at 90"), "时间范围无效")
	}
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
