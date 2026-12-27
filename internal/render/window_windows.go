package render

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"sync/atomic"
	"time"

	"golang.org/x/sys/windows"

	"handy_bootleg/internal/media"
)

var pipeID atomic.Uint64

// failures 是解不出多少帧才改用软件解码。显卡不支持这种素材时，这些帧会丢掉，设大了会停到后面的关键帧。
const failures = "3"

func (w *Window) start(args []string) error {
	name := fmt.Sprintf(`\\.\pipe\handy-bootleg-%d-%d`, os.Getpid(), pipeID.Add(1))
	// mpv.com 只是启动器，关掉它不会关掉播放窗口。
	w.cmd = exec.Command("mpv.exe", append(args, "--input-ipc-server="+name)...)
	w.cmd.SysProcAttr = &windows.SysProcAttr{CreationFlags: windows.CREATE_NO_WINDOW}
	if err := w.cmd.Start(); err != nil {
		return err
	}
	go w.wait()
	deadline := time.Now().Add(10 * time.Second)
	for {
		// 读消息时也要能写命令。
		pipe, err := os.OpenFile(name, os.O_RDWR|windows.O_FILE_FLAG_OVERLAPPED, 0)
		if err == nil {
			w.pipe = pipe
			return nil
		}
		if (!os.IsNotExist(err) && !errors.Is(err, windows.ERROR_PIPE_BUSY)) || time.Now().After(deadline) {
			w.cmd.Process.Kill()
			<-w.done
			return err
		}
		select {
		case <-w.done:
			return media.Errorf("播放窗口没有打开，请检查 mpv 和素材文件")
		case <-time.After(25 * time.Millisecond):
		}
	}
}
