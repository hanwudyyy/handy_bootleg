//go:build !windows

package lang

import (
	"os/exec"
	"strings"
)

func preferred() string {
	out, _ := exec.Command("defaults", "read", "-g", "AppleLanguages").Output()
	return pick(strings.Trim(string(out), "( \n\""))
}
