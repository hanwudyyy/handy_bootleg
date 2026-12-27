package render

import (
	"bytes"
	"context"
	"errors"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/footage"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
)

func silent(string) {}

var run = media.Execute(func(float64, string) {})

func tool(t *testing.T, name string, args ...string) []byte {
	t.Helper()
	var problem bytes.Buffer
	cmd := exec.Command(name, append([]string{"-v", "error"}, args...)...)
	cmd.Stderr = &problem
	out, err := cmd.Output()
	if err != nil || problem.Len() > 0 { // 解码时有任何报错都算失败
		t.Fatalf("%s %v：%v\n%s", name, args, err, problem.String())
	}
	return out
}

// frames 是各帧画面的哈希，按显示顺序。
func frames(t *testing.T, path string) (hashes []string) {
	for line := range strings.Lines(string(tool(t, "ffmpeg", "-i", path, "-map", "0:V:0", "-fps_mode", "passthrough", "-f", "framemd5", "-"))) {
		if line[0] != '#' {
			fields := strings.Split(strings.TrimSpace(line), ",")
			hashes = append(hashes, strings.TrimSpace(fields[len(fields)-1]))
		}
	}
	return hashes
}

func show(t *testing.T, codec []string) (p *project.Project, a, b, mic string) {
	a, b, _, mic = footage.Show(t, codec)
	p, err := project.Create(t.Context(), filepath.Join(t.TempDir(), "p.toml"), project.Sources{Auto: []string{a, b, mic}}, false, project.Report{})
	if err != nil {
		t.Fatal(err)
	}
	return p, a, b, mic
}

func export(t *testing.T, p *project.Project, name string) string {
	t.Helper()
	o, err := OptionsOf(p)
	if err != nil {
		t.Fatal(err)
	}
	output := filepath.Join(t.TempDir(), name)
	if err := Export(t.Context(), p, Request{Options: o, Output: output, Log: silent, Run: run}); err != nil {
		t.Fatal(err)
	}
	if left, _ := filepath.Glob(filepath.Join(filepath.Dir(output), ".bootleg-tmp*")); len(left) > 0 {
		t.Errorf("中间文件没有删掉：%v", left)
	}
	return output
}

func TestExportKeepsEveryFrameAndSample(t *testing.T) {
	for name, codec := range map[string][]string{"h264.mkv": footage.H264, "h264.mp4": footage.H264,
		"hevc.mkv": footage.H265, "hevc.mov": footage.H265} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			p, a, b, mic := show(t, codec)
			out := export(t, p, name)
			got, first, second := frames(t, out), frames(t, a), frames(t, b)
			if !slices.Equal(got[:500], first) || !slices.Equal(got[len(got)-500:], second) {
				t.Error("画面与原片不同")
			}
			// 录音从时间线 -8 秒开始，16 bit、没有处理，应当逐个采样相同
			film := tool(t, "ffmpeg", "-i", out, "-map", "0:a:0", "-f", "s16le", "-")
			source := tool(t, "ffmpeg", "-i", mic, "-f", "s16le", "-")
			start := int(math.Round(-p.MicClips()[0].Position*footage.Rate)) * 4
			if len(film) < 49*footage.Rate*4 || !bytes.Equal(film, source[start:start+len(film)]) {
				t.Error("声音与录音不同")
			}
		})
	}
}

func TestExportPart(t *testing.T) {
	p, a, _, _ := show(t, footage.H264)
	p.Export.Start, p.Export.End, p.Export.Attach = "5", "12", []string{"original"}
	got, source := frames(t, export(t, p, "part.mkv")), frames(t, a)
	// 退到 4 秒的关键帧；末尾按解码顺序切断，可能多带一帧靠后的画面
	if len(got) < 200 || len(got) > 202 || !slices.Equal(got[:200], source[100:300]) {
		t.Errorf("应是第 100～300 帧，得到 %d 帧，从第 %d 帧开始", len(got), slices.Index(source, got[0]))
	}
}

func TestCancelledExportLeavesNothing(t *testing.T) {
	p, _, _, _ := show(t, footage.H264)
	o, _ := OptionsOf(p)
	output := filepath.Join(t.TempDir(), "film.mkv")
	ctx, stop := context.WithCancel(t.Context())
	err := Export(ctx, p, Request{Options: o, Output: output, Log: silent, Run: media.Execute(func(_ float64, step string) {
		if step == "合成" {
			stop()
		}
	})})
	if !errors.Is(err, context.Canceled) {
		t.Errorf("应返回已取消，得到 %v", err)
	}
	if left, _ := os.ReadDir(filepath.Dir(output)); len(left) > 0 {
		t.Errorf("取消后不应留下文件：%v", left)
	}
}

func TestSourceIsNeverOverwritten(t *testing.T) {
	p, a, _, _ := show(t, footage.H264)
	o, _ := OptionsOf(p)
	for _, output := range []string{a, filepath.Join(filepath.Dir(a), "a.MP4")} { // 不分大小写的磁盘上是同一个文件
		err := Export(t.Context(), p, Request{Options: o, Output: output, Overwrite: true, Log: silent, Run: run})
		if _, missing := os.Stat(output); missing == nil && (err == nil || !strings.Contains(err.Error(), "素材")) {
			t.Errorf("不应允许写到 %s：%v", output, err)
		}
	}
}

func TestShellJoin(t *testing.T) {
	if got := shellJoin([]string{"ffmpeg", "-i", "it's 演出.mp4", "", "a=b"}, false); got != `ffmpeg -i 'it'"'"'s 演出.mp4' '' a=b` {
		t.Error(got)
	}
}

func TestConcatFile(t *testing.T) {
	for path, want := range map[string]string{
		`D:\a b\it's.mp4`:      `file 'file:D:/a b/it'\''s.mp4'`,
		`\\server\share\a.mp4`: `file 'file://server/share/a.mp4'`,
		`clips\a.mp4`:          `file 'clips/a.mp4'`,
	} {
		if got := concatFile(path, true); got != want {
			t.Errorf("%q 写成了 %q", path, got)
		}
	}
	if got := concatFile(`/a\b/c'd`, false); got != `file '/a\b/c'\''d'` {
		t.Error(got)
	}
}

func TestWindowsShellJoin(t *testing.T) {
	args := []string{"ffmpeg", "-i", `C:\a b\it's 演出.mp4`, "", `a=b`, `a&b`, `C:\a b\`, `a\"b`}
	if got := shellJoin(args, true); got != `ffmpeg -i "C:\a b\it's 演出.mp4" "" a=b "a&b" "C:\a b\\" "a\\\"b"` {
		t.Error(got)
	}
}

func TestSamePicture(t *testing.T) {
	old := compress.Encoders
	defer func() { compress.Encoders = old }()
	compress.Encoders = func() []string { return []string{"hevc_videotoolbox", "h264_videotoolbox"} }
	turn := func(degrees float64) func(*media.Stream) {
		return func(s *media.Stream) {
			s.SideData = append(s.SideData, struct {
				Rotation *float64 `json:"rotation"`
			}{&degrees})
		}
	}
	h265, h264 := compress.DefaultVideo(), compress.DefaultVideo()
	h265.Codec, h264.Codec = "h265", "h264"
	half, small, depth := h265, h265, h265
	half.Half, small.Height, depth.Depth = true, 1080, "420-10"
	pixels := func(x string) func(*media.Stream) { return func(s *media.Stream) { s.PixelFormat = x } }
	for i, x := range []struct {
		video  compress.Video
		change func(*media.Stream)
		want   bool
	}{
		{h265, pixels("yuv422p10le"), true}, {h265, pixels("yuv420p10le"), false}, {half, pixels("yuv422p10le"), true},
		{h264, pixels("yuv420p"), false}, {h264, pixels("yuv422p10le"), false}, {small, pixels("yuv422p10le"), false},
		{depth, pixels("yuv422p10le"), false}, {h265, pixels("yuv444p10le"), false},
		{h265, func(s *media.Stream) { s.SampleAspectRatio = "4:3" }, false},
		{h265, func(s *media.Stream) { s.ColorRange = "pc" }, true}, {h265, turn(-90), false}, {h265, turn(180), false},
	} {
		m := &media.Media{Streams: []media.Stream{{CodecType: "video", CodecName: "hevc", Width: 3840, Height: 2160,
			FrameRateText: "50/1", PixelFormat: "yuv422p10le", SampleAspectRatio: "1:1", ColorRange: "tv", ColorSpace: "bt709"}}}
		x.change(m.Video())
		x.video.Software = false
		if samePicture(m.Video(), x.video.Media(m).Video()) != x.want {
			t.Error(i, x.video, m.Video())
		}
	}
}

func TestConvertEncoder(t *testing.T) {
	old, probe := compress.Encoders, compress.Probe
	defer func() { compress.Encoders, compress.Probe = old, probe }()
	compress.Encoders = func() []string { return []string{"hevc_videotoolbox", "h264_videotoolbox"} }
	s := &media.Stream{Width: 1920, Height: 1080, FrameRateText: "25/1"}
	for _, x := range []struct{ codec, pix, encoder string }{
		{"hevc", "yuv420p", "hevc_videotoolbox"}, {"hevc", "yuv420p10le", "hevc_videotoolbox"}, {"hevc", "p010le", "libx265"}, {"hevc", "yuv422p10le", "libx265"},
		{"h264", "yuv420p", "h264_videotoolbox"}, {"h264", "yuv420p10le", "libx264"}, {"h264", "yuv422p10le", "libx264"}, {"prores", "yuv422p10le", "prores_ks"},
	} {
		s.CodecName, s.PixelFormat = x.codec, x.pix
		for _, fast := range []bool{true, false} {
			args := convertEncoder(s, fast)
			if args[0] != x.encoder || slices.Contains(args, "-prio_speed") != (fast && strings.HasSuffix(x.encoder, "_videotoolbox")) {
				t.Error(x, args)
			}
		}
	}
	compress.Encoders = func() []string { return []string{"hevc_nvenc", "hevc_qsv"} }
	for _, ten := range []bool{true, false} {
		compress.Probe = func(f, c, d string) bool { return f == "qsv" || d == "420-8" || ten && d == "420-10" }
		s.CodecName, s.PixelFormat = "hevc", "yuv422p10le"
		want := []string{"420-8"}
		encoder := "libx265"
		if ten {
			want = []string{"420-10", "420-8"}
			encoder = "hevc_nvenc"
		}
		if got := compress.DefaultVideo().Depths(s); !slices.Equal(got, want) || convertEncoder(s, true)[0] != "libx265" {
			t.Fatal(got, convertEncoder(s, true))
		}
		s.PixelFormat = "yuv420p10le"
		if got := convertEncoder(s, true)[0]; got != encoder {
			t.Error(got)
		}
		s.CodecName, s.PixelFormat = "h264", "yuv420p"
		if got := convertEncoder(s, true)[0]; got != "libx264" {
			t.Error(got)
		}
	}
}

func TestConvertCommand(t *testing.T) {
	old, probe := compress.Encoders, compress.Probe
	defer func() { compress.Encoders, compress.Probe = old, probe }()
	compress.Probe = func(f, c, d string) bool { return true }
	path := footage.Video(t, filepath.Join(t.TempDir(), "x.mp4"), 0, 1, footage.H264)
	source := &media.Media{Path: path, Streams: []media.Stream{{CodecType: "video", CodecName: "hevc", Width: 3840, Height: 2160, FrameRateText: "50/1", PixelFormat: "yuv422p10le", ColorPrimaries: "bt2020", ColorTransfer: "smpte2084", ColorSpace: "bt2020nc"}}}
	clip := &project.Clip{Media: source, File: "x"}
	for _, family := range []string{"videotoolbox", "nvenc", "qsv", "amf"} {
		compress.Encoders = func() []string { return []string{"hevc_" + family, "h264_" + family} }
		for _, codec := range []string{"h265", "h264"} {
			v := compress.Video{Codec: codec, Rate: "mid"}
			j := job{ctx: t.Context(), reference: v.Media(source)}
			var cmd []string
			j.Run = func(_ context.Context, args []string, _ string, _ float64, _ string) error { cmd = args; return nil }
			if err := j.convert(clip, 0, 1, "o.mov", v.Encoder(j.reference.Video(), true), ""); err != nil {
				t.Fatal(err)
			}
			if family == "videotoolbox" {
				want := strings.Fields("ffmpeg -v error -hwaccel videotoolbox -hwaccel_output_format videotoolbox_vld -i x -vf trim=start=0.000000,setpts=PTS-0.000000/TB,fps=50/1:start_time=0,tpad=stop_mode=clone:stop=1,setsar=1/1 -c:v hevc_videotoolbox -allow_sw 1 -profile:v main42210 -bf 0 -prio_speed 1 -b:v 32000000 -g 100 -color_range tv -color_primaries bt2020 -color_trc smpte2084 -colorspace bt2020nc -video_track_timescale 10000 -tag:v hvc1 -map 0:V:0 -frames:v 50 -y o.mov")
				if codec == "h265" && !slices.Equal(cmd, want) {
					t.Error(cmd)
				}
				continue
			}
			if !slices.Equal(cmd[3:5], []string{"-hwaccel", "auto"}) || slices.Contains(cmd, "-hwaccel_output_format") || cmd[slices.Index(cmd, "-g")+1] != "100" {
				t.Error(cmd)
			}
			if i := slices.Index(cmd, "-header_spacing"); (i >= 0) != (family == "amf" && codec == "h264") || i >= 0 && cmd[i+1] != "100" {
				t.Error(cmd)
			}
		}
	}
}
