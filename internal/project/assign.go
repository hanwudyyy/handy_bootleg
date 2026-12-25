package project

import (
	"cmp"
	"math"
	"regexp"
	"slices"
	"strings"

	"handy_bootleg/internal/lang"
)

// assign 判断 Auto 的文件属于第几路视频、第几个机位；手动指定过的不动。需要先对齐。
func (p *Project) assign(r Report) {
	p.Videos = assignVideos(p.Videos)
	p.Mics = assign(p.Mics, 2) // 录音即使不重叠，看起来不像同一台设备录的，也分到两个机位
	for i, group := range [][Lanes][]*Clip{p.Videos, p.Mics} {
		title := []string{lang.T("同一路视频的画面"), lang.T("同一机位的录音")}[i]
		for _, track := range group {
			var clash []string
			for k, a := range track {
				for _, b := range track[k+1:] {
					if overlaps(a, b) {
						clash = append(clash, a.Name()+lang.T(" 与 ")+b.Name())
					}
				}
			}
			if len(clash) > 0 {
				r.log(lang.F("注意    %s时间重叠：%s。最多支持 %d 路，请移除多余的文件或改归属",
					title, strings.Join(clash, lang.T("、")), Lanes))
			}
		}
	}
}

func assignVideos(tracks [Lanes][]*Clip) [Lanes][]*Clip {
	lanes := assign(tracks, 1)
	total := func(lane []*Clip) (sum float64) {
		for _, c := range lane {
			sum += c.Media.Duration
		}
		return sum
	}
	if !slices.ContainsFunc(slices.Concat(lanes[:]...), func(c *Clip) bool { return !c.Auto }) { // 总时长最长的是视频1
		slices.SortStableFunc(lanes[:], func(a, b []*Clip) int { return cmp.Compare(total(b), total(a)) })
	}
	return lanes
}

// assign 把各轨里 Auto 的文件重新分配，返回新的各轨。
//
// 时间重叠的一定在不同的轨；互不重叠的按格式和文件名归到最相近的轨。至少可以用 least 轨，
// 不够时才多开。
func assign(tracks [Lanes][]*Clip, least int) (out [Lanes][]*Clip) {
	clips := slices.Concat(tracks[:]...)
	lane := map[*Clip]int{}
	for m, track := range tracks {
		for _, c := range track {
			if !c.Auto {
				lane[c] = m
			}
		}
	}
	fit := func(c *Clip, m int) float64 {
		sum, count := 0.0, 0
		for _, other := range clips {
			if at, ok := lane[other]; ok && at == m {
				sum += likeness(c, other)
				count++
			}
		}
		if count == 0 {
			return 0.49
		}
		return sum / float64(count)
	}

	// 重叠关系连成的每一组里，先分出谁与谁不同轨，再判断各是第几轨
	type cluster struct {
		clips []*Clip
		side  map[*Clip]int
		sides int
	}
	var groups []cluster
	seen := map[*Clip]bool{}
	for _, first := range clips {
		if seen[first] {
			continue
		}
		seen[first] = true
		group := []*Clip{first}
		for i := 0; i < len(group); i++ {
			for _, b := range clips {
				if !seen[b] && overlaps(group[i], b) {
					seen[b] = true
					group = append(group, b)
				}
			}
		}
		sorted := slices.Clone(group)
		slices.SortStableFunc(sorted, func(a, b *Clip) int { return cmp.Compare(a.placedOrZero(), b.placedOrZero()) })
		side := map[*Clip]int{}
		for _, a := range sorted {
			side[a] = max(0, free(group, side, a))
		}
		var order []int // 看不出差别时，先添加的在前
		for _, c := range group {
			if !slices.Contains(order, side[c]) {
				order = append(order, side[c])
			}
		}
		for c, m := range side {
			side[c] = slices.Index(order, m)
		}
		groups = append(groups, cluster{group, side, len(order)})
	}
	// 先放有把握的：手动指定过的，然后是同时有几个机位的
	sure := func(g cluster) int {
		rank := 0
		if !slices.ContainsFunc(g.clips, func(c *Clip) bool { _, ok := lane[c]; return ok }) {
			rank += 2
		}
		if g.sides == 1 {
			rank++
		}
		return rank
	}
	slices.SortStableFunc(groups, func(a, b cluster) int { return cmp.Compare(sure(a), sure(b)) })
	used := least
	for _, m := range lane {
		used = max(used, m+1)
	}
	for _, g := range groups {
		used = max(used, g.sides)
	}
	for _, g := range groups {
		var best []int
		bestFixed, bestSum := -1, math.Inf(-1)
		permutations(used, g.sides, func(order []int) {
			fixed, sum := 0, 0.0
			for _, c := range g.clips {
				m := order[g.side[c]]
				if at, ok := lane[c]; ok && at == m {
					fixed++
				}
				sum += fit(c, m)
			}
			if fixed > bestFixed || fixed == bestFixed && sum > bestSum {
				best, bestFixed, bestSum = slices.Clone(order), fixed, sum
			}
		})
		for _, c := range g.clips {
			if _, ok := lane[c]; !ok {
				lane[c] = best[g.side[c]]
			}
		}
	}
	for _, c := range clips { // 与手动指定的撞在一起时，换到空着的轨
		if c.Auto && slices.ContainsFunc(clips, func(b *Clip) bool { return b != c && overlaps(b, c) && lane[b] == lane[c] }) {
			if m := free(clips, lane, c); m >= 0 {
				lane[c] = m
			}
		}
	}
	for _, c := range clips {
		out[lane[c]] = append(out[lane[c]], c)
	}
	return out
}

// free 是第一条没有被与 c 重叠的文件占用的轨；没有则为 -1。
func free(clips []*Clip, lane map[*Clip]int, c *Clip) int {
	var taken [Lanes]bool
	for _, b := range clips {
		if m, ok := lane[b]; ok && b != c && overlaps(b, c) {
			taken[m] = true
		}
	}
	return slices.Index(taken[:], false)
}

// permutations 依次给出从 0 到 n-1 里取 k 个的全部排列，按字典序。
func permutations(n, k int, use func([]int)) {
	var extend func(order []int)
	extend = func(order []int) {
		if len(order) == k {
			use(order)
			return
		}
		for m := range n {
			if !slices.Contains(order, m) {
				extend(append(order, m))
			}
		}
	}
	extend(make([]int, 0, k))
}

func (c *Clip) placedOrZero() float64 {
	if c.Placed {
		return c.Position
	}
	return 0
}

// overlaps 表示两个文件在时间上重叠，来自不同机位。
func overlaps(a, b *Clip) bool {
	return a.Placed && b.Placed && min(a.ToTimeline(a.Media.Duration), b.ToTimeline(b.Media.Duration))-
		max(a.Position, b.Position) > parallel
}

var digits = regexp.MustCompile(`\p{Nd}+`)

// likeness 是两个文件有多像同一台设备录的，0～1；格式相同就至少 0.5。
func likeness(a, b *Clip) float64 {
	kind := func(c *Clip) any {
		if c.IsVideo() {
			return c.Look()
		}
		s := c.Sound()
		return [4]any{s.CodecName, s.SampleRate, s.Channels, s.SampleFormat}
	}
	name := func(c *Clip) []rune {
		return []rune(digits.ReplaceAllString(strings.ToLower(stem(c.File)), "0"))
	}
	same := 0.0
	if kind(a) == kind(b) {
		same = 0.5
	}
	return same + similarity(name(a), name(b))*0.5
}

// similarity 是两段文字的相似程度，0～1：反复取最长的公共片段，再看它的左边和右边。
func similarity(a, b []rune) float64 {
	if len(a)+len(b) == 0 {
		return 1
	}
	return 2 * float64(common(a, b)) / float64(len(a)+len(b))
}

func common(a, b []rune) int {
	at, bt, size := 0, 0, 0
	for i := range a {
		for j := range b {
			n := 0
			for i+n < len(a) && j+n < len(b) && a[i+n] == b[j+n] {
				n++
			}
			if n > size {
				at, bt, size = i, j, n
			}
		}
	}
	if size == 0 {
		return 0
	}
	return size + common(a[:at], b[:bt]) + common(a[at+size:], b[bt+size:])
}
