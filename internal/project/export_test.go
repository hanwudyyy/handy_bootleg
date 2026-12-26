package project

import (
	"path/filepath"
	"strings"
	"testing"

	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/media"
)

func TestDefaultOutput(t *testing.T) {
	p := New(filepath.Join(t.TempDir(), "p.toml"))
	c := &Clip{File: "camera.mp4", Placed: true, Media: &media.Media{Streams: []media.Stream{{CodecType: "video", CodecName: "h264"}}}}
	p.Videos[0] = []*Clip{c}
	check := func(want string) {
		t.Helper()
		if got := filepath.Base(p.DefaultOutput()); got != want {
			t.Errorf("%s，得到 %s", want, got)
		}
	}
	check("camera_cut.mov")
	c.Media.Video().CodecName = "vp9"
	check("camera_cut.mkv")
	p.Export.Video = new(compress.DefaultVideo())
	check("camera_synced.mov")
	p.Export.Format, p.Export.Video, p.Export.Sound = "mp4", nil, new(compress.DefaultSound())
	check("camera_synced.mp4")
	if !p.CutOnly() {
		t.Error("单片可以复制原声")
	}
	p.Levels["original"].Gain = 1
	if p.CutOnly() {
		t.Error("已调过电平")
	}
	p.Export = defaultExport()
	p.Videos[1] = []*Clip{{File: "other.mp4"}}
	if p.Extension() != "mkv" {
		t.Error(p.Extension())
	}
	p.Videos = [Lanes][]*Clip{}
	p.Mics[0] = []*Clip{{File: "mic.wav"}}
	check("mic_synced.wav")
	for _, x := range []struct{ codec, ext string }{{"flac", "flac"}, {"alac", "m4a"}, {"aac", "m4a"}, {"pcm", "wav"}} {
		p.Export.Sound = &compress.Sound{Codec: x.codec, KBPS: 256, Rate: 44100}
		p.FollowOutput("x."+strings.ToUpper(x.ext), nil)
		check("mic_synced." + x.ext)
		if !p.SoundOnly() || p.Export.Sound.Codec != x.codec || p.Export.Sound.Rate != 44100 {
			t.Error(p.Export)
		}
	}
	p.FollowOutput("x.flac", nil)
	if !strings.Contains(p.Text(), `sound = { codec = "flac", kbps = 256, depth = 0, rate = 0 }`) {
		t.Error(p.Text())
	}
	p.FollowOutput("x.m4a", &compress.Sound{KBPS: 192})
	if p.Export.Sound.Codec != "aac" || p.Export.Sound.KBPS != 192 {
		t.Error(p.Export)
	}
	p.FollowOutput("x.wav", nil)
	if p.Export.Sound != nil {
		t.Error(p.Export)
	}
}

func TestEncodingFile(t *testing.T) {
	const header = "[[video]]\nfile = \"camera.mp4\"\n[export]\n"
	for _, bad := range []string{`video = { depth = "444-10" }`, `video = { half = 1 }`, `video = { software = "yes" }`, `sound = { codec = "alac", depth = 32 }`} {
		if _, err := parse("p.toml", header+bad); err == nil {
			t.Error(bad)
		}
	}
	for _, ext := range []string{"mov", "mkv", "mp4", "wav"} {
		const video = `video = { codec = "h264", rate = 6.5, height = 720 }`
		for _, sound := range []string{"sound = {  }", "sound = { kbps = 192 }"} {
			p, err := parse("p.toml", header+"format = "+quote(ext)+"\nfast = false\n"+video+"\n"+sound)
			if err != nil {
				t.Fatal(err)
			}
			if p.Format() != ext || p.Export.Fast || p.Export.Video.Mbps != 6.5 || p.Export.Video.Height != 720 || (p.Export.Sound != nil) != strings.Contains(sound, "192") {
				t.Error(p.Text())
			}
			if ext == "wav" && p.Export.Sound != nil && p.Extension() != "m4a" {
				t.Error(p.Extension())
			}
			v := p.Export.Video
			v.Half, v.Software, v.Depth = true, true, "422-10"
			p.Export.Sound = &compress.Sound{Codec: "alac", KBPS: 256, Depth: 16, Rate: 44100}
			q, err := parse(p.Path, p.Text())
			if err != nil || *q.Export.Video != *v || *q.Export.Sound != *p.Export.Sound || q.Text() != p.Text() {
				t.Error(err, p.Text())
			}
		}
	}
}
