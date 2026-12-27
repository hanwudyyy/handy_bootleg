//go:build !windows

package render

import (
	"os"
	"os/exec"
	"syscall"
)

// failures 是解不出多少帧才改用软件解码：Mac 上跳转后头几帧解不出是正常的，不要因此改用软件。
const failures = "60"

func (w *Window) start(args []string) error {
	syscall.ForkLock.RLock() // 两端都不能让别的子进程继承，否则程序退出后 mpv 不知道
	ends, err := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_STREAM, 0)
	if err == nil {
		syscall.CloseOnExec(ends[0])
		syscall.CloseOnExec(ends[1])
	}
	syscall.ForkLock.RUnlock()
	if err != nil {
		return err
	}
	syscall.SetNonblock(ends[0], true)
	ours, theirs := os.NewFile(uintptr(ends[0]), "mpv"), os.NewFile(uintptr(ends[1]), "mpv")
	defer theirs.Close()
	w.pipe = ours
	w.cmd = exec.Command("mpv", append(args, "--input-ipc-client=fd://3")...)
	w.cmd.ExtraFiles = []*os.File{theirs}
	if err := w.cmd.Start(); err != nil {
		ours.Close()
		return err
	}
	go w.wait()
	return nil
}
