package project

import (
	"cmp"
	"context"
	"fmt"
	"maps"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"gonum.org/v1/gonum/mat"

	"handy_bootleg/internal/align"
	"handy_bootleg/internal/lang"
	"handy_bootleg/internal/media"
)

// Sources 是新建工程时给出的文件；Auto 自动判断归属，其余直接指定。
type Sources struct {
	Videos, Mics [Lanes][]string
	Auto         []string
}

// Create 新建工程：对齐全部文件，再写工程文件。
func Create(ctx context.Context, path string, sources Sources, overwrite bool, r Report) (*Project, error) {
	if _, err := os.Stat(path); err == nil && !overwrite {
		return nil, media.Errorf("工程文件已存在：%s（加 -y 覆盖）", path)
	}
	if info, err := os.Stat(filepath.Dir(path)); err != nil || !info.IsDir() {
		return nil, media.Errorf("目录不存在：%s", filepath.Dir(path))
	}
	p := New(path)
	var given []*Clip
	for i := range Lanes {
		for _, f := range sources.Videos[i] {
			p.Videos[i] = append(p.Videos[i], &Clip{File: f})
		}
		for _, f := range sources.Mics[i] {
			p.Mics[i] = append(p.Mics[i], &Clip{File: f})
		}
	}
	given = p.Files()
	for _, f := range sources.Auto {
		if !IsImage(f) { // 图片由 Add 说明
			given = append(given, &Clip{File: f})
		}
	}
	if err := openAll(ctx, given, nil); err != nil {
		return nil, err
	}
	for _, c := range p.VideoClips() {
		if !c.IsVideo() {
			return nil, media.Errorf("%s 中没有视频轨", c.File)
		}
	}
	for _, c := range p.MicClips() {
		if !c.HasSound() {
			return nil, media.Errorf("%s 中没有音轨", c.File)
		}
	}
	seen := map[string]bool{}
	for _, c := range p.Files() {
		if name := resolve(c.File); seen[name] {
			return nil, media.Errorf("同一个文件被指定了多次")
		} else {
			seen[name] = true
		}
	}
	for _, f := range sources.Auto {
		if _, err := p.add(ctx, f, given); err != nil {
			return nil, err
		}
	}
	if len(p.Files()) == 0 {
		return nil, media.Errorf("请给出视频或录音文件")
	}
	if err := p.Realign(ctx, r); err != nil {
		return nil, err
	}
	return p, p.Save()
}

// Realign 对齐全部文件，再判断归属；手动填写的位置和归属不变。
func (p *Project) Realign(ctx context.Context, r Report) error {
	if err := p.locate(ctx, r); err != nil {
		return err
	}
	p.assign(r)
	return nil
}

type edge struct {
	i, j   int
	points [][2]float64 // 相匹配的时刻：文件 i 的时间，文件 j 的时间
}

// sign 是一对文件的极性：相同为正，相反为负，说不清为 0；大小是一致的窗口数。
type sign struct{ i, j, votes int }

// match 是一个文件最好的一次对齐结果。
type match struct {
	agreeing int
	text     string
}

// matcher 两两比对，记下全部结果。
type matcher struct {
	p     *Project
	clips []*Clip
	first int // 第一个录音的编号
	total int // 预计要比对几对
	r     Report

	reading *reading
	edges   []edge
	signs   []sign
	best    map[int]match
	tried   map[align.Pair]bool
	done    int     // 比对完几对
	now     float64 // 正在比对的这一批的进度
	batch   int
	mu      sync.Mutex
	shown   float64
}

// report 上报总进度：读文件占大头。文件越读越多时，已经显示的进度不往回退。
func (m *matcher) report() {
	read := m.reading.fraction()
	m.mu.Lock()
	defer m.mu.Unlock()
	compared := min(1, (float64(m.done)+m.now*float64(m.batch))/float64(m.total))
	m.shown = max(m.shown, 0.7*read+0.3*compared)
	m.r.progress(m.shown)
}

// advance 记下又比对完 done 对，接下来的一批有 batch 对。
func (m *matcher) advance(done, batch int) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.done, m.now, m.batch = m.done+done, 0, batch
}

func (m *matcher) compare(ctx context.Context, pairs []align.Pair) error {
	pairs = slices.DeleteFunc(pairs, func(x align.Pair) bool {
		return !m.clips[x.Video].HasSound() || !m.clips[x.Audio].HasSound()
	})
	results, paths := make([]*align.Alignment, len(pairs)), make([]string, len(pairs))
	var todo []int
	for n, x := range pairs {
		m.tried[x] = true
		var err error
		if paths[n], err = m.p.cachePath("align1", m.clips[x.Video], m.clips[x.Audio]); err != nil {
			return err
		}
		if known := (align.Alignment{}); loadCache(paths[n], &known) {
			results[n] = &known // 上次对不上的存成空的，Windows 为 0
		} else {
			todo = append(todo, n)
		}
	}
	m.advance(len(pairs)-len(todo), len(todo))
	if len(todo) < len(pairs) {
		m.r.log(lang.F("比对    %d 对文件沿用上次的结果", len(pairs)-len(todo)))
	}
	if len(todo) > 0 {
		m.r.log(lang.T("分析    正在比对音频…"))
		found, err := m.align(ctx, pairs, todo)
		if err != nil {
			return err
		}
		for k, n := range todo {
			if results[n] = found[k]; results[n] == nil {
				results[n] = &align.Alignment{}
			}
			if err := saveCache(paths[n], results[n]); err != nil {
				return media.Errorf("无法保存对齐结果：%v", err)
			}
		}
	}
	m.advance(len(todo), 0)
	for n, x := range pairs {
		a := results[n]
		if a.Windows == 0 || a.Confidence() == "低" {
			continue
		}
		i, j, agreeing := x.Video, x.Audio, len(a.Points)
		m.r.log(lang.F("匹配    %s ↔ %s：%d/%d 个窗口一致", m.clips[i].Name(), m.clips[j].Name(), agreeing, a.Windows))
		if j >= m.first {
			m.signs = append(m.signs, sign{i, j, a.Polarity * agreeing})
		}
		e := edge{i, j, nil}
		for _, point := range a.Points {
			e.points = append(e.points, [2]float64{point.Time, point.Time - point.Offset})
		}
		m.edges = append(m.edges, e)
		text := fmt.Sprintf("%s %d/%d", a.Confidence(), agreeing, a.Windows)
		for _, k := range []int{i, j} {
			if b := m.best[k]; agreeing > b.agreeing || agreeing == b.agreeing && text > b.text {
				m.best[k] = match{agreeing, text}
			}
		}
	}
	return nil
}

func (m *matcher) align(ctx context.Context, pairs []align.Pair, todo []int) ([]*align.Alignment, error) {
	ctx, stop := context.WithCancelCause(ctx)
	defer stop(nil)
	tracks, need := make([]*align.Track, len(m.clips)), make([]align.Pair, len(todo))
	for k, n := range todo {
		need[k] = pairs[n]
		for _, i := range []int{need[k].Video, need[k].Audio} {
			if tracks[i] == nil {
				tracks[i] = m.reading.track(m.clips[i], stop)
			}
		}
	}
	return align.All(ctx, tracks, need, func(fraction float64) {
		m.mu.Lock()
		m.now = fraction
		m.mu.Unlock()
		m.report()
	})
}

// rescue 用已经对上的文件去找还没对上的，直到找不出新的；everything 表示全部互相比对。
func (m *matcher) rescue(ctx context.Context, from, to int, everything bool) error {
	for {
		var pairs []align.Pair
		for i := from; i < to; i++ {
			for j := i + 1; j < to; j++ {
				_, a := m.best[i]
				_, b := m.best[j]
				if x := (align.Pair{Video: i, Audio: j}); !m.tried[x] && (everything || a != b) {
					pairs = append(pairs, x)
				}
			}
		}
		known := len(m.best)
		if len(pairs) == 0 {
			return nil
		}
		if err := m.compare(ctx, pairs); err != nil {
			return err
		}
		if everything || len(m.best) == known {
			return nil
		}
	}
}

// locate 两两比对，再把所有结果放进一个最小二乘问题，一次解出全部位置和漂移。
//
// 每个文件的时间线时间是 T = u * e + v（主视频的 u 固定为 1）。两个文件里相匹配的
// 时刻对应同一个 T，于是每个匹配窗口给出一个关于 u、v 的线性方程。
// 没有视频时各录音互相比对；声音无从比对的，依次用录音机时间戳、文件名顺序定位。
// 比对的同时测好电平：对齐后马上要用。
func (p *Project) locate(ctx context.Context, r Report) error {
	videos, mics := p.VideoClips(), p.MicClips()
	clips := append(slices.Clone(videos), mics...)
	n := len(videos)
	for _, c := range clips {
		if c.Match == Stamped || c.Match == Named || c.Match == Alone { // 上次的退路，这次重新来过
			c.Position, c.Placed, c.Match = 0, false, ""
		}
	}
	total := n * len(mics)
	if total == 0 {
		total = max(1, len(clips)*(len(clips)-1)/2)
	}
	m := &matcher{p: p, clips: clips, first: n, total: total, r: r, best: map[int]match{}, tried: map[align.Pair]bool{}}
	running, stop := context.WithCancel(ctx)
	defer stop()
	m.reading = newReading(running, p, m.report)
	m.reading.startAll()
	defer m.reading.group.Wait()

	compare := func() error {
		var pairs []align.Pair
		for i := range n {
			for j := n; j < len(clips); j++ {
				pairs = append(pairs, align.Pair{Video: i, Audio: j})
			}
		}
		if err := m.compare(running, pairs); err != nil {
			return err
		}
		// 整段落在画面空档里的录音，靠别的录音定位；没有视频时全靠互相比对
		if err := m.rescue(running, n, len(clips), n == 0); err != nil {
			return err
		}
		// 只有原声的多台相机，或者没有与任何录音重叠的视频，靠别的视频定位
		return m.rescue(running, 0, n, len(mics) == 0)
	}
	if err := compare(); err != nil {
		stop()
		return err
	}
	m.reading.group.Wait()
	if ctx.Err() != nil {
		return context.Cause(ctx)
	}
	for _, c := range clips {
		if job := m.reading.jobs[c]; job != nil && job.err != nil {
			r.log(lang.T("注意    ") + job.err.Error()) // 真正用到时会再测一次，那时再报错
		}
	}

	m.place(r)
	if n == 1 && !videos[0].Placed {
		videos[0].Position, videos[0].Placed = 0, true
	}
	byRecorderClock(mics, n == 0)
	if n == 0 && !slices.ContainsFunc(mics, func(c *Clip) bool { return c.Placed }) {
		cursor, sorted := 0.0, slices.Clone(mics)
		slices.SortStableFunc(sorted, func(a, b *Clip) int { return natural(a.Name(), b.Name()) })
		for _, c := range sorted {
			c.Position, c.Placed, c.Match = cursor, true, Named
			if len(mics) == 1 {
				c.Match = Alone
			}
			cursor += c.Media.Duration
		}
	}
	for _, c := range clips {
		if !c.Placed {
			r.log(lang.F("注意    %s 对不上，请手动填写位置", c.Name()))
		}
	}
	return nil
}

// place 由比对结果解出各文件的位置和漂移。
func (m *matcher) place(r Report) {
	clips, n := m.clips, m.first
	placed := largestGroup(len(clips), n, m.edges)
	edges := slices.DeleteFunc(slices.Clone(m.edges), func(e edge) bool { return !placed[e.i] })
	if len(edges) == 0 {
		return
	}
	clock := map[int]bool{}
	for i := range n {
		clock[i] = true
	}
	u, v := solve(clips, clock, edges, nil)
	if n > 1 {
		// 先用大致的位置分出各路视频。每台相机的时钟快慢不同，只能以主视频为准
		var trial [Lanes][]*Clip
		number := map[*Clip]int{}
		for lane, group := range m.p.Videos {
			for _, c := range group {
				i := len(number)
				t := *c
				t.Position, t.Placed = v[i]+c.First, placed[i]
				number[&t] = i
				trial[lane] = append(trial[lane], &t)
			}
		}
		main := map[int]bool{}
		for _, lane := range assignVideos(trial) {
			for _, t := range lane {
				if t.Placed {
					main[number[t]] = true
				}
			}
			if len(main) > 0 {
				break
			}
		}
		others := false
		for i := range n {
			others = others || !main[i] && placed[i]
		}
		if len(main) > 0 && others {
			clock = main
			u, v = solve(clips, clock, edges, nil)
		}
	}
	if links := seamlessPairs(clips, n, placed, u, v); len(links) > 0 {
		u, v = solve(clips, clock, edges, links)
		for _, l := range links {
			r.log(lang.F("衔接    %s → %s：连续录音，无缝衔接", clips[l[0]].Name(), clips[l[1]].Name()))
		}
	}
	origin := math.Inf(1) // 时间线 0 秒：第一段画面，没有视频时是最早的录音
	for i := range clips {
		if placed[i] && i < n {
			origin = min(origin, v[i]+clips[i].First)
		}
	}
	if math.IsInf(origin, 1) {
		for i := range placed {
			origin = min(origin, v[i])
		}
	}
	polarity := polarities(n, m.signs)
	shift := 0.0 // 时间线 0 秒移动了多少，手动定位的文件要跟着移
	for i, c := range clips {
		if !placed[i] || c.Match == Manual {
			continue
		}
		position := v[i] + c.First - origin
		if c.Placed {
			shift = position - c.Position
		}
		c.Position, c.Placed, c.Drift, c.Match = position, true, 1-1/u[i], m.best[i].text
		c.Inverted = polarity[i] < 0
		if c.Inverted {
			other := lang.T("相机")
			if n == 0 {
				other = lang.T("其他录音")
			}
			r.log(lang.F("极性    %s 与%s相反，混音和用原声补空时会自动统一", c.Name(), other))
		}
		c.MixedPhase = !c.Inverted && slices.ContainsFunc(m.signs, func(s sign) bool {
			return s.i < n && s.j == i && s.votes == 0
		})
		if c.MixedPhase {
			r.log(lang.F("注意    %s 与相机只有部分频段反相，翻转极性也无法统一；与原声混音时有的频段会变薄，建议单独使用", c.Name()))
		}
	}
	for _, c := range clips {
		if c.Match == Manual {
			c.Position += shift
		}
	}
	for i := range m.p.Cuts {
		m.p.Cuts[i].Start += shift
	}
	for i := range m.p.Picks {
		m.p.Picks[i].Start, m.p.Picks[i].End = m.p.Picks[i].Start+shift, m.p.Picks[i].End+shift
	}
	worst := 0.0
	for _, e := range edges {
		for _, x := range e.points {
			worst = max(worst, math.Abs(u[e.i]*x[0]+v[e.i]-u[e.j]*x[1]-v[e.j]))
		}
	}
	if worst > 0.02 {
		r.log(lang.F("注意    各文件的对齐结果互相矛盾，最大相差 %.0f ms，请用预览仔细核对", worst*1000))
	}
}

// byRecorderClock 把对不上的录音，按录音机写入的时间（BWF time_reference）相对同一台机器的其他文件定位。
//
// anchor 为真时，即使没有任何文件已经定位，也以时间最早的一个为起点。
func byRecorderClock(mics []*Clip, anchor bool) {
	type stamp struct {
		machine string
		seconds float64
	}
	clocks, known := map[*Clip]stamp{}, []*Clip{}
	for _, c := range mics {
		s := c.Sound()
		if samples, _ := strconv.ParseInt(c.Media.Tags["time_reference"], 10, 64); samples != 0 {
			clocks[c] = stamp{c.Media.Tags["encoded_by"] + "|" + s.CodecName + "|" + s.SampleRate,
				float64(samples) / float64(s.Rate())}
			known = append(known, c)
		}
	}
	if anchor && len(known) > 0 && !slices.ContainsFunc(mics, func(c *Clip) bool { return c.Placed }) {
		first := slices.MinFunc(known, func(a, b *Clip) int { return cmp.Compare(clocks[a].seconds, clocks[b].seconds) })
		first.Position, first.Placed, first.Match = 0, true, Stamped
	}
	for _, c := range known {
		own := clocks[c]
		near := slices.DeleteFunc(slices.Clone(known), func(x *Clip) bool {
			return !x.Placed || clocks[x].machine != own.machine
		})
		if c.Placed || len(near) == 0 {
			continue
		}
		other := slices.MinFunc(near, func(a, b *Clip) int {
			return cmp.Compare(math.Abs(clocks[a].seconds-own.seconds), math.Abs(clocks[b].seconds-own.seconds))
		})
		// 时间从午夜算起。有日期就连日期一起算，没有则取 12 小时以内的差，跨过午夜也正确
		passed := own.seconds - clocks[other].seconds
		a, okA := recordedOn(c)
		b, okB := recordedOn(other)
		if okA && okB {
			passed += a.Sub(b).Seconds()
		} else {
			passed = math.Mod(math.Mod(passed+43200, 86400)+86400, 86400) - 43200
		}
		if math.Abs(passed) > 43200 { // 不是同一场
			continue
		}
		c.Position, c.Placed = other.Position+passed/(1-other.Drift), true
		c.Drift, c.Match = other.Drift, Stamped
	}
}

func recordedOn(c *Clip) (time.Time, bool) {
	text := c.Media.Tags["date"]
	text = text[:min(10, len(text))]
	for _, layout := range []string{"2006-01-02", "20060102"} {
		if day, err := time.Parse(layout, text); err == nil {
			return day, true
		}
	}
	return time.Time{}, false
}

// natural 比较文件名，里面的数字按大小排，2 在 10 前面。
func natural(a, b string) int {
	digit := func(c byte) bool { return '0' <= c && c <= '9' }
	run := func(s string, digits bool) int {
		n := 0
		for n < len(s) && digit(s[n]) == digits {
			n++
		}
		return n
	}
	for digits := false; a != "" || b != ""; digits = !digits {
		i, j := run(a, digits), run(b, digits)
		x, y := a[:i], b[:j]
		a, b = a[i:], b[j:]
		order := strings.Compare(strings.ToLower(x), strings.ToLower(y))
		if digits {
			x, y = strings.TrimLeft(x, "0"), strings.TrimLeft(y, "0")
			order = cmp.Or(cmp.Compare(len(x), len(y)), strings.Compare(x, y))
		}
		if order != 0 {
			return order
		}
	}
	return 0
}

// largestGroup 是匹配关系连成的各组中，视频最多的一组。
func largestGroup(count, videos int, edges []edge) map[int]bool {
	group := make([]int, count)
	for i := range group {
		group[i] = i
	}
	for _, e := range edges {
		old, now := group[e.j], group[e.i]
		for i, g := range group {
			if g == old {
				group[i] = now
			}
		}
	}
	best, most := map[int]bool{}, [2]int{}
	for g := range count {
		members, size := map[int]bool{}, [2]int{}
		for i := range count {
			if group[i] == g {
				members[i] = true
				size[1]++
				if i < videos {
					size[0]++
				}
			}
		}
		if slices.Compare(size[:], most[:]) > 0 {
			best, most = members, size
		}
	}
	if len(best) < 2 {
		return nil
	}
	return best
}

// polarities 是各文件相对相机的极性，1 或 -1。与多段视频匹配时按窗口数投票。
func polarities(videos int, signs []sign) map[int]int {
	out, votes := map[int]int{}, map[int]int{}
	for i := range videos {
		out[i] = 1
	}
	if videos == 0 && len(signs) > 0 {
		out[signs[0].i] = 1
	}
	for _, s := range signs {
		if s.i < videos {
			votes[s.j] += s.votes
		}
	}
	for j, sum := range votes {
		out[j] = 1
		if sum < 0 {
			out[j] = -1
		}
	}
	for _, s := range signs { // 靠别的录音定位的，跟着那个录音推算
		same := 1
		if s.votes < 0 {
			same = -1
		}
		if out[s.i] != 0 {
			if out[s.j] == 0 {
				out[s.j] = out[s.i] * same
			}
		} else if out[s.j] != 0 {
			out[s.i] = out[s.j] * same
		}
	}
	return out
}

// seamlessPairs 是录音机自动分段的文件：前一个、后一个的编号，按时间排列。
func seamlessPairs(clips []*Clip, videos int, placed map[int]bool, u, v []float64) (pairs [][2]int) {
	order := slices.DeleteFunc(slices.Sorted(maps.Keys(placed)), func(i int) bool { return i < videos })
	slices.SortStableFunc(order, func(a, b int) int { return cmp.Compare(v[a], v[b]) })
	for _, i := range order {
		for _, j := range order {
			a, b := clips[i], clips[j]
			x, y := a.Sound(), b.Sound()
			if i != j && x.CodecName == y.CodecName && x.SampleRate == y.SampleRate && x.Channels == y.Channels &&
				a.Match != Manual && b.Match != Manual && math.Abs(u[i]*a.Media.Duration+v[i]-v[j]) < seamless {
				pairs = append(pairs, [2]int{i, j})
			}
		}
	}
	return pairs
}

// solve 解出每个文件的 u、v。clock 是时间以它们为准的文件；links 里的文件视为同一段录音：漂移相同，首尾精确相接。
func solve(clips []*Clip, clock map[int]bool, edges []edge, links [][2]int) (u, v []float64) {
	count := len(clips)
	length := make([]float64, count) // 所在整段连续录音的总长
	for i, c := range clips {
		length[i] = c.Media.Duration
	}
	for _, l := range links {
		length[l[1]] += length[l[0]]
	}
	for _, l := range slices.Backward(links) {
		length[l[0]] = length[l[1]]
	}
	fixed := maps.Clone(clock)
	if len(fixed) == 0 { // 没有视频时，以最长的录音为时钟基准
		longest := edges[0].i
		if clips[edges[0].j].Media.Duration > clips[longest].Media.Duration {
			longest = edges[0].j
		}
		fixed = map[int]bool{longest: true}
	}
	for {
		var rows, values []float64
		type entry struct {
			column int
			x      float64
		}
		add := func(value float64, entries ...entry) {
			row := make([]float64, 2*count)
			for _, e := range entries {
				row[e.column] += e.x
			}
			rows, values = append(rows, row...), append(values, value)
		}
		for i := range count {
			// 主视频的 u 固定为 1；其余的 u 只给很弱的约束，避免很短的文件拟合出离谱的漂移
			weight := 2.0
			if fixed[i] {
				weight = 1e6
			}
			add(weight, entry{i, weight})
		}
		add(0, entry{count + edges[0].i, 1})
		for _, e := range edges {
			for _, x := range e.points {
				add(0, entry{e.i, x[0]}, entry{count + e.i, 1}, entry{e.j, -x[1]}, entry{count + e.j, -1})
			}
		}
		for _, l := range links {
			i, j := l[0], l[1]
			add(0, entry{i, 1e6}, entry{j, -1e6})
			add(0, entry{i, 1e6 * clips[i].Media.Duration}, entry{count + i, 1e6}, entry{count + j, -1e6})
		}
		solution := leastSquares(rows, values)
		u, v = solution[:count], solution[count:]
		steady := false
		for i := range count {
			if !fixed[i] && math.Abs(u[i]-1)*length[i] < negligibleDrift {
				fixed[i], steady = true, true
			}
		}
		if !steady {
			for i := range fixed {
				u[i] = 1
			}
			for _, l := range links {
				i, j := l[0], l[1]
				u[j], v[j] = u[i], u[i]*clips[i].Media.Duration+v[i]
			}
			return u, v
		}
		// 漂移可以忽略的文件按无漂移重新求解，导出时就不必重采样
	}
}

// leastSquares 求最小二乘解；没有约束到的未知数为 0。
func leastSquares(rows, values []float64) []float64 {
	height := len(values)
	width := len(rows) / height
	var svd mat.SVD
	svd.Factorize(mat.NewDense(height, width, rows), mat.SVDThin)
	var out mat.Dense
	svd.SolveTo(&out, mat.NewDense(height, 1, values), svd.Rank(float64(max(height, width))*0x1p-52))
	return mat.Col(nil, 0, &out)
}
