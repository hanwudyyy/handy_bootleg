package project

import (
	"context"
	"sync"

	"handy_bootleg/internal/align"
	"handy_bootleg/internal/levels"
)

// Report 接收过程中的消息和进度；两个函数都可以为 nil。
type Report struct {
	Log      func(text string)
	Progress func(fraction float64)
}

func (r Report) log(text string) {
	if r.Log != nil {
		r.Log(text)
	}
}

func (r Report) progress(fraction float64) {
	if r.Progress != nil {
		r.Progress(fraction)
	}
}

const readers = 8 // 同时读几个文件

// reading 是对齐时读文件的安排：每个文件只读一遍，同时得到电平和比对用的声音。
type reading struct {
	p     *Project
	ctx   context.Context
	jobs  map[*Clip]*readJob
	slots chan struct{}
	group sync.WaitGroup
	mu    sync.Mutex // 保护 jobs 和各项的进度
	moved func()     // 有进度时调用
}

type readJob struct {
	track *align.Track
	done  float64
	ended chan struct{}
	err   error
}

func newReading(ctx context.Context, p *Project, moved func()) *reading {
	return &reading{p: p, ctx: ctx, jobs: map[*Clip]*readJob{}, slots: make(chan struct{}, readers), moved: moved}
}

// startAll 开始读还没测过电平的文件；比对多半用得上它们的声音，一并解码。
func (r *reading) startAll() {
	for _, c := range r.p.Files() {
		if c.HasSound() && !r.p.measured(c, false) {
			r.start(c, func(job *readJob, progress func(float64)) error {
				m, samples, err := levels.ScanMono(r.ctx, c.Media, align.Rate, progress)
				if err == nil {
					job.track.Set(samples)
					err = r.p.keepMeasure(c, false, m)
				}
				return err
			})
		}
	}
}

func (r *reading) start(c *Clip, read func(*readJob, func(float64)) error) *readJob {
	job := &readJob{track: align.NewTrack(), ended: make(chan struct{})}
	r.mu.Lock()
	r.jobs[c] = job
	r.mu.Unlock()
	r.group.Go(func() {
		defer close(job.ended)
		r.slots <- struct{}{}
		defer func() { <-r.slots }()
		report := func(fraction float64) {
			r.mu.Lock()
			job.done = fraction
			r.mu.Unlock()
			r.moved()
		}
		job.err = read(job, report)
		report(1)
	})
	return job
}

// track 是比对用的声音，可能还在解码；解码失败时调用 failed。
func (r *reading) track(c *Clip, failed func(error)) *align.Track {
	job := r.jobs[c]
	if job == nil { // 电平以前测过，只解码比对用的
		job = r.start(c, func(job *readJob, progress func(float64)) error {
			samples, err := c.Media.Mono(r.ctx, align.Rate)
			if err == nil {
				job.track.Set(samples)
			}
			return err
		})
	}
	go func() {
		if <-job.ended; job.err != nil {
			failed(job.err)
		}
	}()
	return job.track
}

// fraction 是全部文件读了多少，0～1。
func (r *reading) fraction() float64 {
	r.mu.Lock()
	defer r.mu.Unlock()
	if len(r.jobs) == 0 {
		return 1
	}
	sum := 0.0
	for _, job := range r.jobs {
		sum += job.done
	}
	return sum / float64(len(r.jobs))
}
