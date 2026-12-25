// Package mp4 读取 MP4/MOV 的索引（moov）。
package mp4

import (
	"encoding/binary"
	"io"
	"os"

	"handy_bootleg/internal/lang"
)

const errIndex = lang.Error("无法解析 MP4 索引")

// box 在同级的内容里找第一个该类型的 box，返回它的内容；path 逐层深入。
func box(data []byte, path ...string) []byte {
	for _, kind := range path {
		data = first(boxes(data, kind))
	}
	return data
}

func first(found [][]byte) []byte {
	if len(found) == 0 {
		return nil
	}
	return found[0]
}

func boxes(data []byte, kind string) (found [][]byte) {
	for len(data) >= 8 {
		size := int(binary.BigEndian.Uint32(data))
		if size < 8 || size > len(data) {
			break
		}
		if string(data[4:8]) == kind {
			found = append(found, data[8:size])
		}
		data = data[size:]
	}
	return found
}

// readMoov 返回 moov 的内容，和内容在文件里的位置。
func readMoov(f *os.File) (moov []byte, position int64, err error) {
	info, err := f.Stat()
	if err != nil {
		return nil, 0, err
	}
	head := make([]byte, 16)
	for at := int64(0); at+8 <= info.Size(); {
		if _, err := f.ReadAt(head, at); err != nil && err != io.EOF {
			return nil, 0, err
		}
		size, header := int64(binary.BigEndian.Uint32(head)), int64(8)
		if size == 1 {
			size, header = int64(binary.BigEndian.Uint64(head[8:])), 16
		}
		if size < header || size > info.Size()-at {
			break
		}
		if string(head[4:8]) == "moov" {
			moov := make([]byte, size-header)
			_, err := f.ReadAt(moov, at+header)
			return moov, at + header, err
		}
		at += size
	}
	return nil, 0, errIndex
}

// Range 是文件里的一段。
type Range struct{ Start, Size int64 }

// AudioChunks 返回第一条音轨的各个数据块在文件里的位置，按出现顺序。
func AudioChunks(f *os.File) ([]Range, error) {
	moov, _, err := readMoov(f)
	if err != nil {
		return nil, err
	}
	for _, track := range boxes(moov, "trak") {
		if handler := box(track, "mdia", "hdlr"); len(handler) >= 12 && string(handler[8:12]) == "soun" {
			return chunks(box(track, "mdia", "minf", "stbl"))
		}
	}
	return nil, errIndex
}

func chunks(table []byte) ([]Range, error) {
	offsets := numbers(box(table, "stco"), 8, 4)
	if offsets == nil {
		offsets = numbers(box(table, "co64"), 8, 8)
	}
	groups := numbers(box(table, "stsc"), 8, 4) // 每三个一组：从第几块开始、每块几个采样、用哪份说明
	header := numbers(box(table, "stsz"), 4, 4) // 统一大小（0 表示各不相同）、采样数，之后是各采样的大小
	if len(offsets) == 0 || len(groups) < 3 || len(header) < 2 {
		return nil, errIndex
	}
	fixed, sizes := header[0], header[2:]
	out := make([]Range, len(offsets))
	for i, offset := range offsets {
		if len(groups) >= 6 && int64(i+1) >= groups[3] {
			groups = groups[3:]
		}
		count := groups[1]
		out[i] = Range{offset, fixed * count}
		if fixed == 0 {
			if count > int64(len(sizes)) {
				return nil, errIndex
			}
			for _, size := range sizes[:count] {
				out[i].Size += size
			}
			sizes = sizes[count:]
		}
	}
	return out, nil
}

// numbers 从 data 的第 skip 个字节起，把每 width 个字节读成一个大端整数。
func numbers(data []byte, skip, width int) []int64 {
	if len(data) < skip {
		return nil
	}
	data = data[skip:]
	out := make([]int64, len(data)/width)
	for i := range out {
		for _, b := range data[i*width : (i+1)*width] {
			out[i] = out[i]<<8 | int64(b)
		}
	}
	return out
}
