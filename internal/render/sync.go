package render

import (
	"context"
	"errors"
	"math"
	"path/filepath"
	"strings"

	"handy_bootleg/internal/align"
	"handy_bootleg/internal/compress"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
	"handy_bootleg/internal/temp"
)

// SyncRequest 是一次同步：一个视频配一个录音。
type SyncRequest struct {
	Video, Audio string
	Offset       *float64 // 毫秒；nil 为自动对齐
	FixDrift     bool     // 漂移总会修正，只为兼容以前的命令
	KeepOriginal bool
	// Adjust 可以在比对之前改工程的导出设置。
	Adjust func(*project.Project) error
}

// Sync 相当于一个用完就丢的工程；r 里只用 Output、Start、End、Overwrite、DryRun、Force、Log 和 Run。
func Sync(ctx context.Context, s SyncRequest, r Request) error {
	folder := filepath.Dir(r.Output)
	if r.Output == "" {
		folder = filepath.Dir(s.Video)
	}
	if r.DryRun {
		folder = ""
	}
	tmp, done, err := temp.Space(folder)
	if err != nil {
		return err
	}
	defer done()
	p, err := project.Pair(ctx, filepath.Join(tmp, "sync.toml"), s.Video, s.Audio)
	if err != nil {
		return err
	}
	video, audio := p.VideoClips()[0], p.MicClips()[0]
	if s.KeepOriginal && !video.HasSound() {
		return media.Errorf("视频没有原声音轨，无法使用 --keep-original")
	}
	if s.FixDrift && s.Offset != nil {
		return media.Errorf("--fix-drift 需要自动对齐，不能与 --offset 同时使用")
	}
	if s.KeepOriginal {
		p.Export.Attach = []string{"original"}
	}
	if strings.HasPrefix(audio.Sound().CodecName, "pcm_f") { // 超过 0 dB 的部分也完整保留
		sound := compress.DefaultSound()
		sound.Codec, sound.Depth = "pcm", 32
		p.Export.Sound = &sound
	}
	if r.Output != "" {
		p.FollowOutput(r.Output, nil)
	}
	if s.Adjust != nil {
		if err := s.Adjust(p); err != nil {
			return err
		}
	}
	if r.Output == "" {
		r.Output = strings.TrimSuffix(s.Video, filepath.Ext(s.Video)) + "_synced." + p.Extension()
	}
	first := video.First // 时间线从第一帧画面开始，命令行的时间从文件开头算起
	r.Start, r.End = max(0, r.Start-first), max(0, r.End-first)
	if s.Offset != nil {
		audio.Place(*s.Offset/1000 - first)
		r.Log(lang.F("偏移    %+.1f ms（手动指定）", *s.Offset))
	} else if err := alignPair(ctx, p, r); err != nil {
		return err
	}
	if err := reportCoverage(audio, r.Start, min(p.End(), r.End), r.Log); err != nil {
		return err
	}
	start, end := r.Start, r.End
	if r.Options, err = OptionsOf(p); err != nil {
		return err
	}
	r.Start, r.End = start, end
	return Export(ctx, p, r)
}

func alignPair(ctx context.Context, p *project.Project, r Request) error {
	video, audio := p.VideoClips()[0], p.MicClips()[0]
	if !video.HasSound() {
		return media.Errorf("视频没有原声音轨，无法自动对齐，请手动指定偏移（--offset）")
	}
	r.Log(lang.T("分析    正在比对音频…"))
	a, err := p.AlignPair(ctx, project.Report{Log: r.Log})
	if errors.Is(err, align.ErrShort) || errors.Is(err, align.ErrSilent) {
		return media.Errorf("%v。可以手动指定偏移（--offset）", err)
	} else if err != nil {
		return err
	}
	r.Log(lang.F("置信度  %s（%d/%d 个窗口一致）", lang.T(a.Confidence()), len(a.Points), a.Windows))
	if a.Confidence() == "低" && !r.Force {
		return media.Errorf("置信度过低，已停止（计算出的偏移为 %+.1f ms，很可能不对）。"+
			"请确认两个文件是同一场演出，或用 --offset 手动指定，或加 --force 强制继续", a.Offset()*1000)
	}
	offset, side := audio.Position+video.First, lang.T("早")
	if offset > 0 {
		side = lang.T("晚")
	}
	r.Log(lang.F("偏移    %+.1f ms（录音比视频%s开始 %.3f 秒）", offset*1000, side, math.Abs(offset)))
	if audio.Drift != 0 {
		r.Log(lang.F("漂移    %+.1f ppm，全程累计 %.1f ms，已修正", audio.Drift*1e6, math.Abs(audio.Drift)*(a.End-a.Start)*1000))
	} else {
		r.Log(lang.T("漂移    可以忽略，不需要修正"))
	}
	return nil
}

func reportCoverage(audio *project.Clip, start, end float64, log func(string)) error {
	if start >= end {
		return nil // 时间范围无效，导出时会说明
	}
	head, tail := max(0, audio.Position-start), max(0, end-audio.ToTimeline(audio.Media.Duration))
	if max(head, tail) >= end-start {
		return media.Errorf("按这个偏移，录音与要导出的视频段落完全没有重叠")
	}
	if head > 0.1 {
		log(lang.F("注意    录音没有覆盖视频开头 %.1f 秒，这一段为静音", head))
	}
	if tail > 0.1 {
		log(lang.F("注意    录音没有覆盖视频结尾 %.1f 秒，这一段为静音", tail))
	}
	return nil
}
