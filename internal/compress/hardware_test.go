package compress

import (
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"handy_bootleg/internal/media"
)

func TestFamilyOrder(t *testing.T) {
	old, probe := Encoders, Probe
	defer func() { Encoders, Probe = old, probe }()
	listed := []string{"h264_qsv", "hevc_nvenc", "hevc_qsv", "hevc_amf"}
	Encoders = func() []string { return listed }
	var calls []string
	Probe = func(f, c, d string) bool { calls = append(calls, f+" "+c+" "+d); return f == "qsv" }
	h265, h264 := DefaultVideo(), Video{Codec: "h264"}
	if h265.Hardware() != "qsv" || h264.Hardware() != "qsv" || !slices.Equal(calls, []string{"nvenc h265 420-8", "qsv h265 420-8", "qsv h264 420-8"}) {
		t.Fatal(calls)
	}
	calls = nil
	WarmUp()
	if !slices.Equal(calls, []string{"nvenc h265 420-8", "qsv h265 420-8", "qsv h265 422-10", "qsv h265 420-10", "qsv h264 420-8"}) {
		t.Fatal(calls)
	}
	calls = nil
	listed = append(listed[1:], "hevc_videotoolbox")
	WarmUp()
	if h265.Hardware() != "videotoolbox" || !h264.Soft() || len(calls) != 0 {
		t.Fatal(calls)
	}
}

func TestGPU(t *testing.T) {
	old, probe := Encoders, Probe
	defer func() { Encoders, Probe = old, probe }()
	Probe = func(f, c, d string) bool { return true }
	m := &media.Media{Streams: []media.Stream{{CodecType: "video", PixelFormat: "yuv422p10le", FrameRateText: "50/1"}}}
	for _, x := range []struct{ family, formats, fast, standard, options string }{
		{"nvenc", "p210le p010le yuv420p", "-preset p3", "-preset p5", "-rc vbr -forced-idr 1"},
		{"qsv", "y210le p010le nv12", "-preset veryfast", "-preset medium", "-idr_interval 0 -forced_idr 1"},
		{"amf", "p010le nv12", "-quality speed", "-quality balanced", "-rc vbr_peak -forced_idr 1"},
	} {
		Encoders = func() []string { return []string{"hevc_" + x.family, "h264_" + x.family} }
		for _, codec := range []string{"h265", "h264"} {
			v := Video{Codec: codec, Mbps: 2}
			formats := strings.Fields(x.formats)
			if codec == "h264" {
				formats = formats[len(formats)-1:]
			}
			depths := v.Depths(m.Video())
			if !slices.Equal(depths, VideoDepths[3-len(formats):]) {
				t.Fatal(x.family, codec, depths)
			}
			for i, d := range depths {
				v.Depth = d
				s := v.Media(m).Video()
				if s.PixelFormat != map[string]string{"422-10": "p210le", "420-10": "p010le", "420-8": "yuv420p"}[d] {
					t.Fatal(d, s)
				}
				profile := map[string]string{"422-10": "rext", "420-10": "main10", "420-8": "main"}[d]
				options := x.options
				if codec == "h264" {
					profile = "high"
				} else if x.family == "amf" {
					options += " -gops_per_idr 1 -header_insertion_mode idr"
				}
				for fast, preset := range map[bool]string{true: x.fast, false: x.standard} {
					want := names[codec] + "_" + x.family + " -pix_fmt " + formats[i] + " -profile:v " + profile + " -bf 0 -flags:v +cgop-global_header " + preset + " " + options + " -b:v 2000000 -maxrate 3000000 -bufsize 3000000"
					if args := v.Encoder(s, fast); !slices.Equal(args, strings.Fields(want)) {
						t.Errorf("%v，期望 %s", args, want)
					}
				}
			}
		}
	}
}

func TestProbe(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("用 sh 代替 ffmpeg")
	}
	old := results
	defer func() { results = old }()
	for _, test := range []struct {
		name, script string
		ok           bool
	}{{"success", "exit 0", true}, {"failure", "exit 1", false}, {"missing", "", false}, {"timeout", "exec /bin/sleep 30", false}} {
		t.Run(test.name, func(t *testing.T) {
			results = map[[3]string]bool{}
			dir := t.TempDir()
			t.Setenv("PATH", dir)
			log := filepath.Join(dir, "args")
			t.Setenv("PROBE_LOG", log)
			if test.script != "" {
				if err := os.WriteFile(filepath.Join(dir, "ffmpeg"), []byte("#!/bin/sh\necho \"$*\" >> \"$PROBE_LOG\"\n"+test.script+"\n"), 0755); err != nil {
					t.Fatal(err)
				}
			}
			start := time.Now()
			var wg sync.WaitGroup
			for range 8 {
				wg.Go(func() {
					if Supports("qsv", "h265", "422-10") != test.ok {
						t.Error("探测结果不对")
					}
				})
			}
			wg.Wait()
			if test.script == "" {
				return
			}
			got, err := os.ReadFile(log)
			want := "-noauto_conversion_filters -f lavfi -i color=s=640x360:r=25,format=y210le -frames:v 3 -c:v " + strings.Join(gpuArgs("qsv", "h265", "422-10", 1000000, true), " ") + " -g 50 -f null -\n"
			if err != nil || string(got) != want || time.Since(start) > 10*time.Second {
				t.Fatal(string(got), err, time.Since(start))
			}
		})
	}
}
