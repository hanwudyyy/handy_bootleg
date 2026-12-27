package temp

import "golang.org/x/sys/windows"

func running(pid int) bool {
	h, err := windows.OpenProcess(windows.PROCESS_QUERY_LIMITED_INFORMATION, false, uint32(pid))
	if err != nil {
		return err == windows.ERROR_ACCESS_DENIED
	}
	defer windows.CloseHandle(h)
	const stillActive = 259
	var code uint32
	err = windows.GetExitCodeProcess(h, &code)
	return err == windows.ERROR_ACCESS_DENIED || err == nil && code == stillActive
}
