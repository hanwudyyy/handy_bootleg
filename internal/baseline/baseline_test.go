// Package baseline 用真实素材核对 Go 版与 Python 版的结果。
//
// 基准由 Python 版导出，不在仓库里；BOOTLEG_BASE 指向它的文件夹，没有就跳过。
package baseline

import (
	"context"
	"encoding/json"
	"math"
	"os"
	"path/filepath"
	"slices"
	"sync"
	"testing"
	"time"
	"unsafe"

	"handy_bootleg/internal/align"
	"handy_bootleg/internal/levels"
	"handy_bootleg/internal/media"
)

type baseline struct {
	Files    []string
	Times    map[string]float64
	Measures []struct {
		Start, Rate float64
		Power       [2]float64
	}
	Pairs []struct {
		I, J   int
		Result *struct {
			Intercept, Drift, Start, End float64
			Points                       [][2]float64
			Windows, Polarity            int
		}
	}
}

func load[T any](t *testing.T, path string) []T {
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var one T
	return unsafe.Slice((*T)(unsafe.Pointer(&raw[0])), len(raw)/int(unsafe.Sizeof(one)))
}

func each(count int, work func(i int)) time.Duration {
	begin := time.Now()
	var group sync.WaitGroup
	for i := range count {
		group.Go(func() { work(i) })
	}
	group.Wait()
	return time.Since(begin)
}

func ignore(float64) {}

func TestAgainstPython(t *testing.T) {
	folder := os.Getenv("BOOTLEG_BASE")
	if folder == "" {
		t.Skip("没有设置 BOOTLEG_BASE")
	}
	shows, _ := filepath.Glob(filepath.Join(folder, "*", "base.json"))
	for _, path := range shows {
		dir := filepath.Dir(path)
		t.Run(filepath.Base(dir), func(t *testing.T) { compare(t, dir) })
	}
}

func compare(t *testing.T, dir string) {
	ctx := context.Background()
	raw, err := os.ReadFile(filepath.Join(dir, "base.json"))
	if err != nil {
		t.Fatal(err)
	}
	var want baseline
	if err := json.Unmarshal(raw, &want); err != nil {
		t.Fatal(err)
	}
	name := func(i int, ext string) string { return filepath.Join(dir, string(rune('0'+i))+ext) }
	files := make([]*media.Media, len(want.Files))
	for i, f := range want.Files {
		if files[i], err = media.Probe(ctx, f); err != nil {
			t.Fatal(err)
		}
	}

	// 与新建工程时一样：每个文件读一遍，同时得到电平和分析用的声音；一对文件都读完就开始对齐
	begin := time.Now()
	samples, measures := make([][]int16, len(files)), make([]*levels.Measure, len(files))
	tracks := make([]*align.Track, len(files))
	for i := range files {
		tracks[i] = align.NewTrack()
	}
	var took time.Duration
	var reading sync.WaitGroup
	reading.Go(func() {
		took = each(len(files), func(i int) {
			var err error
			if measures[i], samples[i], err = levels.ScanMono(ctx, files[i], align.Rate, ignore); err != nil {
				t.Error(err)
			}
			t.Logf("%6.2fs  %s", time.Since(begin).Seconds(), filepath.Base(files[i].Path))
			tracks[i].Set(samples[i])
		})
	})
	var pairs []align.Pair
	for _, p := range want.Pairs {
		pairs = append(pairs, align.Pair{Video: p.I, Audio: p.J})
	}
	results, err := align.All(ctx, tracks, pairs, ignore)
	if err != nil {
		t.Fatal(err)
	}
	reading.Wait()
	t.Logf("读文件  %.2fs，全部完成  %.2fs  Python %.2fs", took.Seconds(), time.Since(begin).Seconds(),
		want.Times["decode"]+want.Times["measure"]+want.Times["align"])
	for i := range files {
		if n := len(load[int16](t, name(i, ".s16"))); len(samples[i]) != n {
			t.Errorf("%s 解码长度不同：%d，应为 %d", files[i].Path, len(samples[i]), n)
		}
	}
	for i, m := range measures {
		w := want.Measures[i]
		if m.Start != w.Start || m.Rate != w.Rate || !slices.Equal(m.Peaks, load[[2]float32](t, name(i, ".peaks"))) {
			t.Errorf("%s 峰值不同", files[i].Path)
		}
		for ch, p := range m.Power {
			if math.Abs(p/w.Power[ch]-1) > 1e-9 {
				t.Errorf("%s 能量不同：%v，应为 %v", files[i].Path, p, w.Power[ch])
			}
		}
		more := 0
		for k, c := range load[bool](t, name(i, ".clipped")) {
			if c && !m.Clipped[k] {
				t.Errorf("%s 第 %d 格漏了削波", files[i].Path, k)
			} else if m.Clipped[k] && !c {
				more++
				if edge := k % 2000; edge != 0 { // Python 版每 2000 格重新开始，接缝处会漏掉
					t.Errorf("%s 第 %d 格多报了削波", files[i].Path, k)
				}
			}
		}
		if more > 0 {
			t.Logf("%s 接缝处多找到 %d 处削波", filepath.Base(files[i].Path), more)
		}
	}

	for n, got := range results {
		p := want.Pairs[n]
		w := p.Result
		if got == nil || w == nil {
			if (got == nil) != (w == nil) {
				t.Errorf("%d-%d 一边对上、一边没有", p.I, p.J)
			}
			continue
		}
		expected := align.Alignment{Intercept: w.Intercept, Drift: w.Drift, Start: w.Start, End: w.End, Windows: w.Windows}
		for _, x := range w.Points {
			expected.Points = append(expected.Points, align.Point{Time: x[0], Offset: x[1]})
		}
		t.Logf("%d-%d  %d/%d %s %+d  Python %d/%d %s %+d  相差 %.4f ms，漂移 %+.2f / %+.2f ppm", p.I, p.J,
			len(got.Points), got.Windows, got.Confidence(), got.Polarity, len(w.Points), w.Windows, expected.Confidence(), w.Polarity,
			(got.Offset()-expected.Offset())*1000, got.Drift*1e6, w.Drift*1e6)
		if expected.Confidence() == "低" {
			if got.Confidence() != "低" {
				t.Errorf("%d-%d Python 版认为对不上", p.I, p.J)
			}
			continue
		}
		if math.Abs(got.Offset()-expected.Offset()) > 0.125e-3 || len(got.Points) != len(w.Points) ||
			got.Windows != w.Windows || got.Polarity != w.Polarity || got.Confidence() != expected.Confidence() {
			t.Errorf("%d-%d 结果不同", p.I, p.J)
		}
	}
}
