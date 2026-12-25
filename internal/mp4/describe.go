package mp4

import (
	"encoding/binary"
	"os"
	"slices"
	"sort"

	"handy_bootleg/internal/lang"
)

// Fill 是成片里用另一份编码说明的一段（秒）；Source 是带有这份说明的 MP4。
type Fill struct {
	Start, End float64
	Source     string
}

// node 是一个 box；容器的内容在 children 里，其余在 body 里。
type node struct {
	kind     string
	body     []byte
	children []*node
}

var containers = []string{"moov", "trak", "mdia", "minf", "stbl", "edts"}

func parse(data []byte) (nodes []*node) {
	for len(data) >= 8 {
		size := int(binary.BigEndian.Uint32(data))
		if size < 8 || size > len(data) {
			break
		}
		n := &node{kind: string(data[4:8]), body: data[8:size]}
		if slices.Contains(containers, n.kind) {
			n.children, n.body = parse(n.body), nil
		}
		nodes = append(nodes, n)
		data = data[size:]
	}
	return nodes
}

func (n *node) bytes() []byte {
	out := append([]byte{0, 0, 0, 0}, n.kind...)
	out = append(out, n.body...)
	for _, c := range n.children {
		out = append(out, c.bytes()...)
	}
	binary.BigEndian.PutUint32(out, uint32(len(out)))
	return out
}

// at 逐层找第一个该类型的 box，没有则为空的 box。
func (n *node) at(path ...string) *node {
	for _, kind := range path {
		i := slices.IndexFunc(n.children, func(c *node) bool { return c.kind == kind })
		if i < 0 {
			return &node{}
		}
		n = n.children[i]
	}
	return n
}

func videoTrack(moov *node) *node {
	for _, n := range moov.children {
		if handler := n.at("mdia", "hdlr").body; n.kind == "trak" && len(handler) >= 12 && string(handler[8:12]) == "vide" {
			return n
		}
	}
	return &node{}
}

// table 是开头 4 字节版本、4 字节行数的表里的全部数。
func table(n *node, width int) []int64 { return numbers(n.body, 8, width) }

func encode(rows int, values []int64, width int) []byte {
	out := binary.BigEndian.AppendUint32(make([]byte, 4), uint32(rows))
	for _, v := range values {
		if width == 8 {
			out = binary.BigEndian.AppendUint64(out, uint64(v))
		} else {
			out = binary.BigEndian.AppendUint32(out, uint32(v))
		}
	}
	return out
}

// AddDescriptions 给 MP4/MOV 补登另外几份视频编码说明。
//
// H.265 的解码参数存放在索引（moov）的 stsd 表里。插入的空档画面与原片参数不同，需要各用
// 各的说明，而 ffmpeg 拼接时只写第一份，苹果的解码器会因此报错。这里把空档画面的说明追加进
// stsd，并在 stsc 表里标明哪些帧用它。只改文件末尾的索引，不动任何音视频数据。
func AddDescriptions(path string, fills []Fill) error {
	f, err := os.OpenFile(path, os.O_RDWR, 0)
	if err != nil {
		return err
	}
	defer f.Close()
	raw, position, err := readMoov(f)
	if err != nil {
		return err
	}
	if info, err := f.Stat(); err != nil || position+int64(len(raw)) != info.Size() {
		return lang.Error("moov 不在文件末尾")
	}
	moov := &node{kind: "moov", children: parse(raw)}
	track := videoTrack(moov)
	stbl := track.at("mdia", "minf", "stbl")
	times := sampleTimes(track, stbl)
	sizes := table(stbl.at("stsz"), 4) // 前 8 字节是版本和统一大小
	if len(times) == 0 || len(sizes) == 0 {
		return errIndex
	}
	fixed, sizes := int64(binary.BigEndian.Uint32(stbl.at("stsz").body[4:])), sizes[1:]

	// 每一帧用第几份说明（从 1 开始）
	entries, which := [][]byte{stbl.at("stsd").body[8:]}, make([]int64, len(times))
	for i := range which {
		which[i] = 1
	}
	order := slices.Sorted(slices.Values(times))
	for _, fill := range fills {
		own, err := description(fill.Source)
		if err != nil {
			return err
		}
		n := slices.IndexFunc(entries, func(e []byte) bool { return slices.Equal(e, own) })
		if n < 0 {
			n, entries = len(entries), append(entries, own)
		}
		// 空档之前的帧时间戳都更早、之后的都更晚，所以按数量就能定位（表按解码顺序排列）
		low, high := sort.SearchFloat64s(order, fill.Start-0.001), sort.SearchFloat64s(order, fill.End-0.001)
		for i := low; i < high; i++ {
			which[i] = int64(n + 1)
		}
	}

	offsets, width := stbl.at("stco"), 4
	if offsets.body == nil {
		offsets, width = stbl.at("co64"), 8
	}
	groups := table(stbl.at("stsc"), 4)
	// 在说明切换处把数据块一分为二，再重写 stsc 和块位置表
	var chunks, rows []int64
	sample := 0
	for i, offset := range table(offsets, width) {
		if len(groups) >= 6 && int64(i+1) >= groups[3] {
			groups = groups[3:]
		}
		if len(groups) < 3 || sample+int(groups[1]) > len(which) {
			return errIndex
		}
		for last := sample + int(groups[1]); sample < last; {
			count, begin := int64(0), offset
			for used := which[sample]; sample < last && which[sample] == used; sample++ {
				count++
				if fixed != 0 {
					offset += fixed
				} else {
					offset += sizes[sample]
				}
			}
			chunks = append(chunks, begin)
			if n := len(rows); n == 0 || rows[n-2] != count || rows[n-1] != which[sample-1] {
				rows = append(rows, int64(len(chunks)), count, which[sample-1])
			}
		}
	}

	stbl.at("stsd").body = append(encode(len(entries), nil, 4), slices.Concat(entries...)...)
	stbl.at("stsc").body = encode(len(rows)/3, rows, 4)
	offsets.body = encode(len(chunks), chunks, width)
	out := moov.bytes()
	start := position - 8 // 索引不会大到需要 16 字节的开头
	if _, err := f.WriteAt(out, start); err != nil {
		return err
	}
	return f.Truncate(start + int64(len(out)))
}

// sampleTimes 是每一帧的显示时间（秒），最早的为 0，按解码顺序。
func sampleTimes(track, stbl *node) (times []float64) {
	header := track.at("mdia", "mdhd").body
	if len(header) < 24 {
		return nil
	}
	at := 12
	if header[0] != 0 {
		at = 20
	}
	scale := float64(binary.BigEndian.Uint32(header[at:]))
	var ticks []int64
	next := int64(0)
	for rows := table(stbl.at("stts"), 4); len(rows) >= 2; rows = rows[2:] {
		for range rows[0] {
			ticks = append(ticks, next)
			next += rows[1]
		}
	}
	i := 0
	for rows := table(stbl.at("ctts"), 4); len(rows) >= 2; rows = rows[2:] {
		for n := rows[0]; n > 0 && i < len(ticks); n-- {
			ticks[i] += int64(int32(rows[1]))
			i++
		}
	}
	if len(ticks) == 0 {
		return nil
	}
	first := slices.Min(ticks)
	for _, t := range ticks {
		times = append(times, float64(t-first)/scale)
	}
	return times
}

func description(path string) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	raw, _, err := readMoov(f)
	if err != nil {
		return nil, err
	}
	stsd := videoTrack(&node{children: parse(raw)}).at("mdia", "minf", "stbl", "stsd").body
	if len(stsd) < 8 {
		return nil, errIndex
	}
	return stsd[8:], nil
}
