package render

import (
	"context"
	"fmt"
	"os"
	"path/filepath"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
	"handy_bootleg/internal/project"
)

// ExportPicks 每个选段导出成一个文件，先检查完全部再开始。返回放成片的文件夹。
func ExportPicks(ctx context.Context, p *project.Project, r Request) (string, error) {
	if err := p.Check(); err != nil {
		return "", err
	}
	files := p.PickFiles(r.Output)
	if len(files) == 0 {
		return "", outOfRange(p)
	}
	folder := filepath.Dir(files[0].Path)
	var sources []string
	for _, c := range p.Files() {
		sources = append(sources, c.File)
	}
	info, err := os.Stat(folder)
	exists := err == nil && info.IsDir()
	if err := media.CheckOutput(folder, sources, exists, false); err != nil {
		return "", err
	}
	if exists {
		for _, f := range files {
			if err := media.CheckOutput(f.Path, sources, r.Overwrite, r.DryRun); err != nil {
				return "", err
			}
		}
	}
	if err := r.checkSpace(ctx, p, true); err != nil {
		return "", err
	}
	if _, err := PicksSummary(ctx, p, r.Output, r.Options); err != nil {
		return "", err
	}
	if !exists {
		if err := os.Mkdir(folder, 0o755); err != nil {
			return "", err
		}
		defer os.Remove(folder) // 试运行或第一段没做成时，不留空文件夹
	}

	run, n := r.Run, len(files)
	r.Force = true
	for i, f := range files {
		r.Log(lang.F("选段 %s/%s %s", p.PickNumber(i), p.PickNumber(n-1), filepath.Base(f.Path)))
		r.Output, r.Start, r.End = f.Path, f.Start, f.End
		r.Run = func(ctx context.Context, cmd []string, output string, duration float64, step string) error {
			return run(ctx, cmd, output, duration, fmt.Sprintf("%d/%d %s", i+1, n, step))
		}
		if err := Export(ctx, p, r); err != nil {
			return "", err
		}
	}
	return folder, nil
}

// PicksSummary 逐段检查导出设置，列出文件名、起止和时长。
func PicksSummary(ctx context.Context, p *project.Project, output string, o Options) ([]Row, error) {
	if err := p.Check(); err != nil {
		return nil, err
	}
	var rows []Row
	for _, f := range p.PickFiles(output) {
		o.Start, o.End = f.Start, f.End
		if _, err := Summary(ctx, p, f.Path, o); err != nil {
			return nil, err
		}
		text := fmt.Sprintf("%s → %s  (%s)", project.Stamp(f.Start), project.Stamp(f.End), project.Stamp(f.End-f.Start))
		rows = append(rows, Row{filepath.Base(f.Path), text})
	}
	return rows, nil
}

// PicksSizes 成片全部保留，中间文件只需留出最大一段的空间。
func PicksSizes(ctx context.Context, p *project.Project, output string, o Options) (Size, error) {
	if err := p.Check(); err != nil {
		return Size{}, err
	}
	var total Size
	for _, f := range p.PickFiles(output) {
		o.Start, o.End = f.Start, f.End
		size, err := Sizes(ctx, p, f.Path, o)
		if err != nil {
			return Size{}, err
		}
		total.Film += size.Film
		total.Lossless += size.Lossless
		total.Temporary = max(total.Temporary, size.Temporary)
	}
	return total, nil
}
