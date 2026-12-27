package compress

import (
	"slices"
	"strings"
	"testing"

	"handy_bootleg/internal/media"
)

func TestVideoSettings(t *testing.T) {
	old := Encoders
	defer func() { Encoders = old }()
	Encoders = func() []string { return []string{"hevc_videotoolbox", "h264_videotoolbox"} }
	m := &media.Media{Streams: []media.Stream{{CodecType: "video", Width: 3840, Height: 2160, FrameRateText: "50/1", ColorTransfer: "smpte2084", ColorSpace: "bt2020nc", ColorPrimaries: "bt2020"}}}
	s := m.Video()
	v := DefaultVideo()
	v.Depth = "422-10"
	for pix, want := range map[string]string{"yuv422p10le": "422-10 420-10 420-8", "yuv444p12le": "422-10 420-10 420-8", "yuv420p10le": "420-10 420-8", "p010le": "420-10 420-8", "yuv422p": "420-8", "yuv420p": "420-8"} {
		s.PixelFormat = pix
		if strings.Join(v.Depths(s), " ") != want || v.PickedDepth(s) != strings.Fields(want)[0] {
			t.Error(pix, v.Depths(s), v.PickedDepth(s))
		}
	}
	s.PixelFormat = "yuv422p10le"
	for _, x := range []struct{ depth, pix, profile, transfer string }{{"422-10", "p210le", "main42210", "smpte2084"}, {"420-10", "p010le", "main10", "smpte2084"}, {"420-8", "yuv420p", "main", "bt709"}} {
		v.Depth = x.depth
		out := v.Media(m).Video()
		args := "hevc_videotoolbox -allow_sw 1 -profile:v " + x.profile + " -bf 0 -prio_speed 1 -b:v 32000000"
		if out.PixelFormat != x.pix || out.ColorTransfer != x.transfer || strings.Join(v.Encoder(out, true), " ") != args || !slices.Equal(v.Encoder(out, false), strings.Fields(strings.Replace(args, "-prio_speed 1 ", "", 1))) {
			t.Error(out, v.Encoder(out, true))
		}
	}
	v.Codec, v.Depth = "h264", ""
	if v.PickedDepth(s) != "420-8" || !slices.Equal(v.Encoder(s, false), strings.Fields("h264_videotoolbox -allow_sw 1 -profile:v high -bf 0 -b:v 48000000")) {
		t.Fatal(v.Depths(s))
	}
	for _, soft := range []bool{true, false} {
		v.Software = soft
		if !soft {
			Encoders = func() []string { return nil }
		}
		for codec, encoder := range map[string]string{"h264": "libx264", "h265": "libx265"} {
			v.Codec = codec
			out := v.Media(m).Video()
			if !v.Soft() || out.PixelFormat != "yuv422p10le" || out.ColorTransfer != "smpte2084" || v.Encoder(out, true)[0] != encoder {
				t.Error(v, out)
			}
		}
	}
	v.Codec, v.Half = "h265", true
	for fps, want := range map[string]string{"60000/1001": "30000/1001", "50/1": "25/1", "47/1": "47/2", "469/10": "469/10"} {
		s.FrameRateText = fps
		out := v.Media(m).Video()
		if out.FrameRateText != want || fps == "50/1" && v.Bandwidth(out) != 23 {
			t.Error(fps, out)
		}
	}
}

func TestSoundFor(t *testing.T) {
	s := &media.Stream{SampleRate: "96000"}
	for _, x := range []struct {
		name    string
		touched bool
		depth   int
	}{{"pcm_f32le", true, 32}, {"pcm_s24be", false, 24}, {"pcm_s16le", false, 16}, {"pcm_s16le", true, 24}} {
		s.CodecName = x.name
		for _, ext := range []string{".mov", ".mp4", ".mkv", ".wav"} {
			if got := SoundFor(nil, s, ext, x.touched); got != (Sound{"pcm", 256, x.depth, 96000}) {
				t.Error(ext, x, got)
			}
		}
	}
	if got := SoundFor(&Sound{"pcm", 256, 0, 48000}, s, ".wav", false); got.Depth != 24 {
		t.Error(got)
	}
	for _, name := range []string{"aac", "mp3", "flac"} {
		s.CodecName, s.SampleRate = name, "32000"
		for ext, want := range map[string]string{".mov": "alac", ".mp4": "alac", ".mkv": "flac", ".flac": "flac", ".wav": "pcm", ".m4a": "aac"} {
			if got := SoundFor(nil, s, ext, false); got != (Sound{want, 256, 24, 32000}) || got.Check() != nil {
				t.Error(ext, got)
			}
		}
	}
	s.CodecName, s.SampleRate = "pcm_f32le", "96000"
	for _, codec := range []string{"flac", "alac"} {
		if (Sound{codec, 256, 32, 0}).Check() == nil {
			t.Error(codec)
		}
		for ext, target := range map[string]string{".mov": "alac", ".mp4": "alac", ".mkv": "flac"} {
			for depth, form := range map[int]string{0: "s32", 16: "s16"} {
				saved := Sound{codec, 256, depth, 44100}
				got := SoundFor(&saved, s, ext, true)
				if !strings.HasPrefix(got.Filter(96000), "aresample=44100:osf="+form) {
					t.Error(got)
				}
				if target == "alac" {
					form += "p"
				}
				if !slices.Equal(got.Encoder(2), []string{target, "-sample_fmt:a:2", form}) || saved.Codec != codec || !strings.HasPrefix(got.Describe(96000), strings.ToUpper(target)) {
					t.Error(got)
				}
			}
		}
	}
}
