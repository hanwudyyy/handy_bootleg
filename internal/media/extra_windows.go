package media

import (
	"fmt"
	"io"
	"net"
	"os/exec"
	"slices"
	"sync"
)

// extra 给 ffmpeg 准备标准输出以外的 n 路输出：pipe:3、pipe:4……
// started 在启动之后调用，exited 在它退出之后调用，收到退出的错误。
// Windows 的子进程只能接过三条标准管道，所以换成本机的 TCP 连接。
func extra(cmd *exec.Cmd, n int) (readers []io.ReadCloser, started func(), exited func(error), err error) {
	exited = func(err error) {
		for _, r := range readers {
			r.(*incoming).end(err != nil)
		}
	}
	for i := range n {
		l, err := net.Listen("tcp", "127.0.0.1:0")
		if err != nil {
			return readers, nil, nil, err
		}
		readers = append(readers, &incoming{listener: l})
		cmd.Args[slices.Index(cmd.Args, fmt.Sprintf("pipe:%d", i+3))] = "tcp://" + l.Addr().String()
	}
	return readers, func() {}, exited, nil
}

type incoming struct {
	listener net.Listener
	lock     sync.Mutex
	conn     net.Conn
	failed   bool
}

// end 在 ffmpeg 退出后让 Read 结束。正常退出时读完余下的内容；被强行结束时连接不一定断开，要在这边关掉。
func (r *incoming) end(failed bool) {
	r.lock.Lock()
	defer r.lock.Unlock()
	r.failed = failed
	r.listener.Close()
	if failed && r.conn != nil {
		r.conn.Close()
	}
}

// Read 出错时也当作结束：连接只会因为 ffmpeg 退出而断开，原因看它的退出码。
func (r *incoming) Read(p []byte) (int, error) {
	if r.conn == nil {
		conn, err := r.listener.Accept()
		if err != nil {
			return 0, io.EOF
		}
		r.lock.Lock()
		r.conn = conn
		if r.failed {
			conn.Close()
		}
		r.lock.Unlock()
	}
	n, err := r.conn.Read(p)
	if err != nil {
		err = io.EOF
	}
	return n, err
}

func (r *incoming) Close() error {
	if r.conn != nil {
		r.conn.Close()
	}
	return r.listener.Close()
}
