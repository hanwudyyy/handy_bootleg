package project

import (
	"context"

	"handy_bootleg/internal/align"
	"handy_bootleg/internal/media"
)

// AlignPair 比对一段视频和一个录音，填写录音的位置和漂移，返回比对结果；算法与 Realign 相同。
func (p *Project) AlignPair(ctx context.Context, r Report) (*align.Alignment, error) {
	video, audio := p.VideoClips()[0], p.MicClips()[0]
	ctx, stop := context.WithCancelCause(ctx)
	var read *reading
	read = newReading(ctx, p, func() { r.progress(0.7 * read.fraction()) })
	defer read.group.Wait()
	defer stop(nil)
	read.startAll()
	a, err := align.Align(ctx, read.track(video, stop), read.track(audio, stop), func(fraction float64) {
		r.progress(0.7 + 0.3*fraction)
	})
	if err != nil {
		return nil, err
	}
	read.group.Wait()
	e := edge{0, 1, nil}
	for _, x := range a.Points {
		e.points = append(e.points, [2]float64{x.Time, x.Time - x.Offset})
	}
	u, v := solve([]*Clip{video, audio}, map[int]bool{0: true}, []edge{e}, nil)
	audio.Position, audio.Placed, audio.Drift = v[1]-video.First, true, 1-1/u[1]
	return a, nil
}

// Pair 是一个视频配一个录音的工程；视频从时间线 0 秒开始，录音还没有位置。
func Pair(ctx context.Context, path, video, audio string) (*Project, error) {
	p := New(path)
	p.Videos[0], p.Mics[0] = []*Clip{{File: video, Placed: true}}, []*Clip{{File: audio}}
	if err := openAll(ctx, p.Files(), nil); err != nil {
		return nil, err
	}
	if !p.Videos[0][0].IsVideo() {
		return nil, media.Errorf("%s 中没有视频轨", video)
	}
	if !p.Mics[0][0].HasSound() {
		return nil, media.Errorf("%s 中没有音轨", audio)
	}
	return p, nil
}
