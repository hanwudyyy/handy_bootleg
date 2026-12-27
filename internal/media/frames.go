package media

import (
	"context"
	"fmt"
	"math"
	"slices"
	"strings"

	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/number"
)

// SeekMargin 是跳转时提前的秒数：从关键帧前一点开始，避免取整误差跳过该关键帧。
const SeekMargin = 0.001

type packet struct {
	time float64
	key  bool
}

// packets 是 [begin, end]（秒，从文件开头算起）附近的画面，按解码顺序。
func (m *Media) packets(ctx context.Context, begin, end float64) ([]packet, error) {
	begin, end = max(0, begin+m.StartTime), max(0, end+m.StartTime)
	out, err := Output(ctx, lang.F("无法读取 %s 的关键帧", m.Path), "ffprobe", "-v", "error",
		"-select_streams", "V:0", "-read_intervals", fmt.Sprintf("%.6f%%%.6f", begin, end),
		"-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", m.Path)
	if err != nil {
		return nil, err
	}
	var found []packet
	for line := range strings.Lines(string(out)) {
		if r := strings.Split(strings.TrimSpace(line), ","); len(r) > 1 && r[0] != "N/A" {
			found = append(found, packet{parse(r[0]) - m.StartTime, strings.Contains(r[1], "K")})
		}
	}
	return found, nil
}

// KeyframeBefore 是 time 处或之前最近的关键帧（秒，从文件开头算起）。
func (m *Media) KeyframeBefore(ctx context.Context, time float64) (float64, error) {
	for _, lookback := range []float64{30, 300, time + m.StartTime} {
		found, err := m.packets(ctx, time-lookback, time+1)
		if err != nil {
			return 0, err
		}
		best, ok := 0.0, false
		for _, p := range found {
			if p.key && p.time <= time+1e-6 && (!ok || p.time > best) {
				best, ok = p.time, true
			}
		}
		if ok {
			return best, nil
		}
	}
	return 0, nil
}

// keyframes 是 [begin, end]（秒，从文件开头算起）里的全部关键帧。
func (m *Media) keyframes(ctx context.Context, begin, end float64) (times []float64, err error) {
	found, err := m.packets(ctx, begin, end)
	for _, p := range found {
		if p.key {
			times = append(times, p.time)
		}
	}
	return times, err
}

// entries 是 [begin, end]（秒，从文件开头算起）里可以接在别的画面后面的关键帧。
//
// 开放 GOP 的关键帧不算：它的画面序号沿用前面的，接在别的画面后面时，播放器会把前后几帧排错。
func (m *Media) entries(ctx context.Context, begin, end float64) ([]float64, error) {
	var times []float64
	types := map[string]string{"h264": "5", "hevc": "16-20"}[m.Video().CodecName]
	if types == "" {
		return m.keyframes(ctx, begin, end)
	}
	begin = max(0, begin)
	out, err := Output(ctx, lang.F("无法读取 %s 的关键帧", m.Path), "ffmpeg", "-v", "error", "-copyts",
		"-ss", number.Fixed(begin, 6), "-t", number.Fixed(end-begin, 6), "-i", m.Path, "-map", "0:V:0", "-c", "copy",
		"-bsf:v", "filter_units=pass_types="+types, "-f", "framecrc", "-")
	if err != nil {
		return nil, err
	}
	num, den := 0.0, 1.0
	for line := range strings.Lines(string(out)) {
		line = strings.TrimSpace(line)
		if strings.HasPrefix(line, "#tb") && num == 0 {
			fields := strings.Fields(line)
			a, b, _ := strings.Cut(fields[len(fields)-1], "/")
			num, den = parse(a), parse(b)
		} else if r := strings.Split(line, ","); !strings.HasPrefix(line, "#") && len(r) > 2 {
			times = append(times, parse(strings.TrimSpace(r[2]))*num/den-m.StartTime)
		}
	}
	return times, nil
}

// KeyframesAround 是 time 前后最近的关键帧（秒，从文件开头算起）：正好或之前的，和之后的；没有则为 NaN。
// joined 时只算能接在别的画面后面的。
func (m *Media) KeyframesAround(ctx context.Context, time float64, joined bool) (before, after float64, err error) {
	for _, reach := range []float64{2, 30, 300} {
		find := m.keyframes
		if joined {
			find = m.entries
		}
		times, err := find(ctx, time-reach, time+reach)
		if err != nil {
			return 0, 0, err
		}
		before, after = math.NaN(), math.NaN()
		for _, t := range times {
			if t <= time+0.001 && !(t <= before) {
				before = t
			}
			if t > time+0.001 && !(t >= after) {
				after = t
			}
		}
		if !math.IsNaN(before) && (!math.IsNaN(after) || time+reach >= m.Duration) {
			break
		}
	}
	return before, after, nil
}

// CleanEnd 是在 time 处切断时，第一帧不要的画面的时间（秒，从文件开头算起）。
//
// B 帧要参考它后面的画面，切在中间会解码出错，所以可能提前一两帧。显示不到半帧的零头也不要。
func (m *Media) CleanEnd(ctx context.Context, time float64) (float64, error) {
	found, err := m.packets(ctx, time-2, time+1)
	if err != nil {
		return 0, err
	}
	following := math.Inf(1)
	for _, p := range found {
		if p.time >= time-0.5/m.Video().FrameRate() {
			following = min(following, p.time)
		}
	}
	if math.IsInf(following, 1) {
		return time, nil
	}
	var ends []float64
	for _, p := range found {
		if p.time <= following {
			ends = append(ends, p.time)
		}
	}
	slices.Sort(ends)
	slices.Reverse(ends)
	for _, end := range ends {
		first := slices.IndexFunc(found, func(p packet) bool { return p.time >= end })
		if !slices.ContainsFunc(found[first:], func(p packet) bool { return p.time < end }) {
			return end, nil
		}
	}
	return time, nil
}

// VideoSpan 是第一帧画面的开始与最后一帧的结束（秒，从文件开头算起）。
func (m *Media) VideoSpan(ctx context.Context) (first, last float64, err error) {
	first = m.VideoStart()
	for _, lookback := range []float64{10, m.Duration} {
		out, err := Output(ctx, lang.F("无法读取 %s 的画面时长", m.Path), "ffprobe", "-v", "error",
			"-select_streams", "V:0", "-read_intervals",
			fmt.Sprintf("%.6f%%", max(0, m.StartTime+m.Duration-lookback)),
			"-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", m.Path)
		if err != nil {
			return 0, 0, err
		}
		last = math.Inf(-1)
		for line := range strings.Lines(string(out)) {
			if r := strings.Split(strings.TrimSpace(line), ","); len(r) > 1 && r[0] != "N/A" {
				last = max(last, parse(r[0])+parse(r[1])) // 没有写时长时为 N/A，按 0 算
			}
		}
		if !math.IsInf(last, -1) {
			return first, last - m.StartTime, nil
		}
	}
	return first, m.Duration, nil
}
