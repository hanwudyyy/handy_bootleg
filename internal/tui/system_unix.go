//go:build !windows

package tui

import (
	"os"
	"syscall"
)

func stop(p *os.Process) { p.Signal(syscall.SIGTERM) }

func driveRoots() []string { return nil }
