package render

import (
	"context"
	"math"
	"path/filepath"
	"slices"
	"strings"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/number"
	"handy_bootleg/internal/project"
)

func (o Options) copyAll(p *project.Project, output string) bool {
	return p.CutOnly() && !isSoundOnly(output) && o.Video == nil && o.Sound == nil
}

func (r Request) checkSpace(ctx context.Context, p *project.Project, split bool) error {
	if r.DryRun || r.Force {
		return nil
	}
	short, err := shortage(ctx, p, r.Output, r.Options, split)
	if short != "" {
		return media.Errorf("%s。确定要继续请加 --force", short)
	}
	return err
}

// Export 导出工程。单段视频且声画都原样复制时走裁剪流程。
func Export(ctx context.Context, p *project.Project, r Request) error {
	if err := r.checkSpace(ctx, p, false); err != nil {
		return err
	}
	if !r.copyAll(p, r.Output) {
		return render(ctx, p, r)
	}
	if r.Start == 0 && math.IsInf(r.End, 1) {
		return media.Errorf("请填写要保留的开始或结束时间（--start、--end）")
	}
	return Cut(ctx, p.VideoClips()[0].Media, r)
}

// Cut 裁剪一段视频，声音画面都原样复制；Output 为空时放在原片旁边。
func Cut(ctx context.Context, m *media.Media, r Request) error {
	video := m.Video()
	if video == nil {
		return media.Errorf("%s 中没有视频轨", m.Path)
	}
	if r.Output == "" {
		ext := media.Ext(m.Path)
		if !media.IsVideoContainer(ext) {
			ext = ".mkv"
		}
		r.Output = strings.TrimSuffix(m.Path, filepath.Ext(m.Path)) + "_cut" + ext
	}
	var codecs []string
	for _, s := range m.Audio() {
		codecs = append(codecs, s.CodecName)
	}
	if err := media.CheckContainer(r.Output, video.CodecName, codecs...); err != nil {
		return err
	}
	j := &job{Request: r, ctx: ctx}
	stop := min(r.End, m.Duration)
	if r.Start >= stop {
		return media.Errorf("时间范围无效：起点必须早于终点，且在视频时长 %.3f 秒以内", m.Duration)
	}
	base := m.VideoStart() // 从第一帧画面开始，原声可能早几十毫秒
	if r.Start > 0 {
		key, err := m.KeyframeBefore(ctx, r.Start)
		if err != nil {
			return err
		}
		j.logf("起点    %.3f 秒（指定 %.3f 秒，已退到前一个关键帧）", key, r.Start)
		base = max(0, key-media.SeekMargin)
	}
	cmd := []string{"ffmpeg", "-hide_banner", "-v", "error"}
	if base != 0 {
		cmd = append(cmd, "-ss", number.Fixed(base, 6))
	}
	cmd = append(cmd, "-i", m.Path, "-map", "0:V:0", "-map", "0:a?", "-c", "copy")
	if r.Start > 0 {
		cmd = append(cmd, "-copypriorss", "0") // 丢弃关键帧之前的包
	}
	if ext := media.Ext(r.Output); ext == ".mp4" || ext == ".mov" {
		cmd = append(cmd, "-movflags", "+faststart")
		if video.CodecName == "hevc" {
			cmd = append(cmd, "-tag:v", "hvc1") // 否则 QuickTime 无法播放
		}
	}
	cmd = append(cmd, "-t", number.Fixed(stop-base, 6))
	if err := media.CheckOutput(r.Output, []string{m.Path}, r.Overwrite, r.DryRun); err != nil {
		return err
	}
	if r.DryRun {
		j.Log(lang.T("命令    ") + ShellJoin(append(cmd, "-y", r.Output)))
		j.Log(lang.T("未生成文件（--dry-run）"))
		return nil
	}
	if err := j.run(cmd, r.Output, stop-base, lang.T("裁剪")); err != nil {
		return err
	}
	j.Log(lang.T("输出    ") + r.Output)
	return nil
}

// player 是播放 path 的命令。
func player(window string, path string, extra ...string) []string {
	return slices.Concat([]string{"ffplay", "-v", "error", "-nostats", "-autoexit"}, extra, []string{"-window_title", window, path})
}
