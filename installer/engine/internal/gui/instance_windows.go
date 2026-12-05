package gui

import (
	"errors"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

// On Windows a later start finds the running installer's window by its class and raises it itself: the
// process the user just started may take the foreground, the running one may not. (A local AF_UNIX socket
// would leave a reparse point that the next start cannot remove.)

var (
	user32                  = windows.NewLazySystemDLL("user32.dll")
	procFindWindow          = user32.NewProc("FindWindowW")
	procIsIconic            = user32.NewProc("IsIconic")
	procShowWindow          = user32.NewProc("ShowWindow")
	procSetForegroundWindow = user32.NewProc("SetForegroundWindow")
)

// windowClass is the class Raise looks for, raiseTries how often; showWindow and setForeground change the
// window (a test uses its own class, fewer tries, and records the changes instead of making them).
var (
	windowClass   = WindowClass
	raiseTries    = 50
	showWindow    = func(hwnd, cmd uintptr) { procShowWindow.Call(hwnd, cmd) }
	setForeground = func(hwnd uintptr) { procSetForegroundWindow.Call(hwnd) }
)

type listener struct{}

func listen(string) (listener, error) { return listener{}, nil }
func (listener) serve(func())         {}
func (listener) close()               {}

// Raise restores and brings to the front the running installer's window. The window may not exist yet
// while that installer starts: it is looked for during five seconds.
func Raise(string) error {
	class, err := windows.UTF16PtrFromString(windowClass)
	if err != nil {
		return err
	}
	for range raiseTries {
		if hwnd, _, _ := procFindWindow.Call(uintptr(unsafe.Pointer(class)), 0); hwnd != 0 {
			const swRestore = 9
			if iconic, _, _ := procIsIconic.Call(hwnd); iconic != 0 {
				showWindow(hwnd, swRestore)
			}
			setForeground(hwnd)
			return nil
		}
		time.Sleep(100 * time.Millisecond)
	}
	return errors.New("the running installer's window was not found")
}
