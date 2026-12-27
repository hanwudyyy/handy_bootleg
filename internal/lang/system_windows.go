package lang

import (
	"unsafe"

	"golang.org/x/sys/windows"
)

func preferred() string {
	kernel := windows.NewLazySystemDLL("kernel32.dll")
	id, _, _ := kernel.NewProc("GetUserDefaultUILanguage").Call()
	var name [85]uint16
	kernel.NewProc("LCIDToLocaleName").Call(id, uintptr(unsafe.Pointer(&name[0])), uintptr(len(name)), 0)
	return pick(windows.UTF16ToString(name[:]))
}
