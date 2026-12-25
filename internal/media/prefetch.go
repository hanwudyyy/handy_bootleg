package media

import (
	"context"
	"os"

	"handy_bootleg/internal/mp4"
)

// prefetch 提示系统提前读入音频，返回打开这个文件的 ffmpeg 参数。
//
// 视频里的音频散在几万处，ffmpeg 逐处读取，大部分时间都在等磁盘。MP4/MOV 的索引写明了
// 这些位置，先一次告诉系统，可以快几倍。
func (m *Media) prefetch(ctx context.Context) []string {
	plain := []string{"-i", m.Path}
	f, err := os.Open(m.Path)
	if err != nil {
		return plain
	}
	chunks, err := mp4.AudioChunks(f)
	if err != nil { // 不是 MP4
		f.Close()
		return plain
	}
	go func() {
		defer f.Close()
		for _, c := range chunks {
			if ctx.Err() != nil {
				return
			}
			advise(f, c.Start, c.Size)
		}
	}()
	// ffmpeg 每次也必须少读，否则读到提示范围之外仍要等待
	return append([]string{"-blocksize", "4096"}, plain...)
}
