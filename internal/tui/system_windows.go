package tui

import (
	"os"

	"golang.org/x/sys/windows"
)

func stop(p *os.Process) { p.Kill() }

func driveRoots() (roots []string) {
	mask, _ := windows.GetLogicalDrives()
	for letter := 'A'; letter <= 'Z'; letter++ {
		if mask&1 != 0 {
			roots = append(roots, string(letter)+`:\`)
		}
		mask >>= 1
	}
	return roots
}
