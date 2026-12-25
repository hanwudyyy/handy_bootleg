// Package levels 测量电平：峰值、左右声道的能量和削波位置。
package levels

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"math"
	"slices"
	"unsafe"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
)

const (
	BinsPerSecond = 100
	ClipLevel     = 0.988 // 约 -0.1 dBFS；连续 3 个采样停在这以上且几乎不变，视为削顶
	still         = 1e-4
	blockBins     = 200 // 一次处理多少格；小到能放进处理器缓存
	buffers       = 4
)

// DeclipFilter 修复削顶。滤镜对满刻度信号没有余量，先降 12 dB，修完再加回来。
const DeclipFilter = "aformat=sample_fmts=dblp,volume=-12dB:precision=double,adeclip," +
	"volume=12dB:precision=double"

type Measure struct {
	Start   float64      // 音轨在文件内的起点（秒）
	Rate    float64      // 每秒多少格
	Peaks   [][2]float32 // 每格左右声道的峰值，线性
	Clipped []bool       // 这一格是否有削顶
	Power   [2]float64   // 左右声道的平方和
}

// StereoFilter 把任意声道数变成左右两路。
func StereoFilter(channels int) string {
	if channels == 1 {
		return "pan=stereo|c0=c0|c1=c0"
	}
	return "aformat=channel_layouts=stereo"
}

// Scan 解码第一条音轨并测量；progress 收到 0～1。
func Scan(ctx context.Context, m *media.Media, declip bool, progress func(float64)) (*Measure, error) {
	filter := media.Gather + "," + StereoFilter(m.Audio()[0].Channels)
	if declip {
		filter = DeclipFilter + "," + filter
	}
	out, read := prepare(m, progress)
	return out, m.Run(ctx, message(m), append([]string{"-map", "0:a:0", "-af", filter}, floats...), read)
}

// ScanMono 与 Scan 相同，同时给出对齐用的单声道声音。文件只读、只解码一遍，比分开做快得多。
func ScanMono(ctx context.Context, m *media.Media, rate int, progress func(float64)) (*Measure, []int16, error) {
	filter := fmt.Sprintf("[0:a:0]%s,asplit[a][b];[a]%s[levels];[b]%s[mono]",
		media.Gather, StereoFilter(m.Audio()[0].Channels), media.MonoFilter(rate))
	output := slices.Concat([]string{"-filter_complex", filter, "-map", "[levels]"}, floats,
		[]string{"-map", "[mono]", "-f", "s16le", "pipe:3"})
	out, read := prepare(m, progress)
	var samples []int16
	err := m.Run(ctx, message(m), output, read, func(r io.Reader) (err error) {
		samples, err = m.ReadMono(r, rate)
		return err
	})
	return out, samples, err
}

func message(m *media.Media) string { return lang.F("无法测量 %s 的音频", m.Path) }

// floats 是把 32 位浮点采样写到标准输出的参数。
var floats = []string{"-c:a", "pcm_f32le", "-f", "f32le", "-"}

// prepare 返回还没填好的结果，和读取 floats 输出、把它填好的函数。
func prepare(m *media.Media, progress func(float64)) (*Measure, func(io.Reader) error) {
	rate := m.Audio()[0].Rate()
	size := max(1, int(math.RoundToEven(float64(rate)/BinsPerSecond)))
	out := &Measure{Start: m.AudioStart(), Rate: float64(rate) / float64(size)}
	total := max(1, m.Duration*out.Rate)
	return out, func(r io.Reader) error {
		// 边读边算：几块缓冲区轮流用，ffmpeg 不必等这边算完
		type block struct {
			raw []byte
			n   int
		}
		empty, full := make(chan []byte, buffers), make(chan block, buffers)
		for range buffers {
			empty <- make([]byte, size*8*blockBins)
		}
		var failed error
		go func() {
			defer close(full)
			for raw := range empty {
				n, err := io.ReadFull(r, raw)
				full <- block{raw, n}
				if err != nil {
					if !errors.Is(err, io.EOF) && !errors.Is(err, io.ErrUnexpectedEOF) {
						failed = err
					}
					return
				}
			}
		}()
		s := scanner{last: [2]float32{2, 2}} // 超出满刻度，不会与第一个采样相近
		for b := range full {
			out.add(&s, frames(b.raw[:b.n/8*8]), size)
			progress(min(1, float64(len(out.Peaks))/total))
			empty <- b.raw
		}
		return failed
	}
}

// scanner 记住每个声道最近的一个采样，和已经连着几次几乎没变。
type scanner struct {
	last [2]float32
	run  [2]int
}

func (m *Measure) add(s *scanner, x [][2]float32, size int) {
	for len(x) > 0 {
		bin := x[:min(size, len(x))]
		x = x[len(bin):]
		var peak [2]float32
		clipped := false
		for ch := range 2 {
			last, run, top, power := s.last[ch], s.run[ch], float32(0), 0.0
			for i := range bin {
				v := bin[i][ch]
				a := v
				if a < 0 {
					a = -a
				}
				power += float64(v) * float64(v)
				top = max(top, a)
				if d := v - last; d < still && d > -still {
					run++
					clipped = clipped || a >= ClipLevel && run >= 2
				} else {
					run = 0
				}
				last = v
			}
			s.last[ch], s.run[ch], peak[ch] = last, run, top
			m.Power[ch] += power
		}
		m.Peaks = append(m.Peaks, peak)
		m.Clipped = append(m.Clipped, clipped)
	}
}

// frames 把小端浮点字节直接当作左右声道的采样，不复制。
func frames(raw []byte) [][2]float32 {
	if len(raw) == 0 {
		return nil
	}
	if binary.NativeEndian.Uint16([]byte{1, 0}) != 1 {
		panic("只支持小端机器")
	}
	return unsafe.Slice((*[2]float32)(unsafe.Pointer(&raw[0])), len(raw)/8)
}
