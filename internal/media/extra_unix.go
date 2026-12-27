//go:build !windows

package media

import (
	"io"
	"os"
	"os/exec"
)

// extra 给 ffmpeg 准备标准输出以外的 n 路输出：pipe:3、pipe:4……
// started 在启动之后调用，exited 在它退出之后调用，收到退出的错误。
func extra(cmd *exec.Cmd, n int) (readers []io.ReadCloser, started func(), exited func(error), err error) {
	started = func() {
		for _, w := range cmd.ExtraFiles {
			w.Close()
		}
	}
	for range n {
		r, w, err := os.Pipe()
		if err != nil {
			started()
			return readers, nil, nil, err
		}
		readers, cmd.ExtraFiles = append(readers, r), append(cmd.ExtraFiles, w)
	}
	return readers, started, func(error) {}, nil
}
