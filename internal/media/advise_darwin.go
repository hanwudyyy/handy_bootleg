package media

import (
	"os"
	"syscall"
	"unsafe"
)

func advise(f *os.File, offset, size int64) {
	advice := struct { // struct radvisory
		offset int64
		count  int32
	}{offset, int32(size)}
	syscall.Syscall(syscall.SYS_FCNTL, f.Fd(), syscall.F_RDADVISE, uintptr(unsafe.Pointer(&advice)))
}
