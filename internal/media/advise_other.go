//go:build !darwin

package media

import "os"

func advise(f *os.File, offset, size int64) {}
