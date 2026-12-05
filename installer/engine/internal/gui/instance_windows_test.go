package gui

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"runtime"
	"sync"
	"testing"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	procRegisterClassEx = user32.NewProc("RegisterClassExW")
	procCreateWindowEx  = user32.NewProc("CreateWindowExW")
	procDestroyWindow   = user32.NewProc("DestroyWindow")
	procDefWindowProc   = user32.NewProc("DefWindowProcW")
)

// quickRaise makes Raise look for a class no window has (never a running installer's) and give up quickly.
func quickRaise(t *testing.T) {
	tries, class := raiseTries, windowClass
	raiseTries, windowClass = 3, fmt.Sprintf("FusionInstallerNone%d", os.Getpid())
	t.Cleanup(func() { raiseTries, windowClass = tries, class })
}

// raised records what Raise would do to a window instead of doing it: the tests change nothing on the
// desktop.
type raised struct {
	mu         sync.Mutex
	restored   []uintptr
	foreground []uintptr
}

func recordRaise(t *testing.T, class string) *raised {
	r := &raised{}
	saved := []any{windowClass, showWindow, setForeground}
	windowClass = class
	showWindow = func(hwnd, cmd uintptr) {
		r.mu.Lock()
		defer r.mu.Unlock()
		if cmd == 9 {
			r.restored = append(r.restored, hwnd)
		}
	}
	setForeground = func(hwnd uintptr) {
		r.mu.Lock()
		defer r.mu.Unlock()
		r.foreground = append(r.foreground, hwnd)
	}
	t.Cleanup(func() {
		windowClass = saved[0].(string)
		showWindow = saved[1].(func(uintptr, uintptr))
		setForeground = saved[2].(func(uintptr))
	})
	return r
}

func (r *raised) did(hwnd uintptr) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	return len(r.restored) == 1 && r.restored[0] == hwnd && len(r.foreground) == 1 && r.foreground[0] == hwnd
}

// hiddenWindow is a minimized, never shown top-level window of CLASS: FindWindow finds it, nobody sees it.
func hiddenWindow(t *testing.T, class string) uintptr {
	t.Helper()
	ready := make(chan uintptr)
	quit := make(chan struct{})
	go func() {
		runtime.LockOSThread()
		name, _ := windows.UTF16PtrFromString(class)
		procDefWindowProc.Find()
		wc := struct {
			size, style                        uint32
			proc                               uintptr
			clsExtra, wndExtra                 int32
			instance, icon, cursor, background uintptr
			menu, className                    *uint16
			iconSmall                          uintptr
		}{proc: procDefWindowProc.Addr(), className: name}
		wc.size = uint32(unsafe.Sizeof(wc))
		procRegisterClassEx.Call(uintptr(unsafe.Pointer(&wc)))
		const wsOverlappedWindow, wsMinimize, wsExToolWindow = 0x00CF0000, 0x20000000, 0x80
		hwnd, _, _ := procCreateWindowEx.Call(wsExToolWindow, uintptr(unsafe.Pointer(name)), uintptr(unsafe.Pointer(name)),
			wsOverlappedWindow|wsMinimize, 0, 0, 320, 200, 0, 0, 0, 0)
		ready <- hwnd
		<-quit
		procDestroyWindow.Call(hwnd)
	}()
	hwnd := <-ready
	t.Cleanup(func() { close(quit) })
	if hwnd == 0 {
		t.Fatal("no test window")
	}
	if r, _, _ := procIsIconic.Call(hwnd); r == 0 {
		t.Fatal("the test window starts minimized")
	}
	return hwnd
}

// A second start finds the running installer's minimized window by its class, restores it and asks for the
// foreground.
func TestRaiseRestoresTheMinimizedWindow(t *testing.T) {
	class := fmt.Sprintf("FusionInstallerTest%d", os.Getpid())
	hwnd := hiddenWindow(t, class)
	r := recordRaise(t, class)
	if err := Raise(""); err != nil {
		t.Fatal(err)
	}
	if !r.did(hwnd) {
		t.Fatalf("restored %v, foreground %v; window %v", r.restored, r.foreground, hwnd)
	}
}

// A second process (this test binary started again) is refused and raises the first one's window.
func TestSecondProcessRaisesTheFirst(t *testing.T) {
	if dir := os.Getenv("FUSION_GUI_INSTANCE_DIR"); dir != "" {
		r := recordRaise(t, os.Getenv("FUSION_GUI_INSTANCE_CLASS"))
		var hwnd uintptr
		fmt.Sscan(os.Getenv("FUSION_GUI_INSTANCE_HWND"), &hwnd)
		if _, err := Claim(dir); err != ErrRunning {
			fmt.Println("claim:", err)
			os.Exit(3)
		}
		if !r.did(hwnd) {
			fmt.Println("raised:", r.restored, r.foreground, hwnd)
			os.Exit(4)
		}
		os.Exit(0)
	}
	class := fmt.Sprintf("FusionInstallerTestP%d", os.Getpid())
	hwnd := hiddenWindow(t, class)
	dir := shortDir(t)
	first, err := Claim(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer first.Close()
	cmd := exec.Command(os.Args[0], "-test.run=^TestSecondProcessRaisesTheFirst$")
	cmd.Env = append(os.Environ(), "FUSION_GUI_INSTANCE_DIR="+dir, "FUSION_GUI_INSTANCE_CLASS="+class,
		fmt.Sprintf("FUSION_GUI_INSTANCE_HWND=%d", hwnd))
	if out, err := cmd.CombinedOutput(); err != nil {
		var exit *exec.ExitError
		errors.As(err, &exit)
		t.Fatalf("second process: %v\n%s", err, out)
	}
}
