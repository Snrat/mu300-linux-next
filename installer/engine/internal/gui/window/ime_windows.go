package window

import "syscall"

var procImmAssociateContextEx = syscall.NewLazyDLL("imm32.dll").NewProc("ImmAssociateContextEx")

const iaceDefault = 0x0010 // IACE_DEFAULT: the window's default input context again

// setIME turns the window's input method off (no input context) while an ASCII-only field has the keyboard,
// as browsers do for password fields, and back on (the default context) when it leaves: Gio's SetInputHint does
// nothing on Windows. IMM calls belong on the window's thread, which Window.Run runs them on.
func (u *window) setIME(on bool) {
	if u.hwnd == 0 || u.w == nil {
		return
	}
	hwnd, flags := u.hwnd, uintptr(0)
	if on {
		flags = iaceDefault
	}
	u.w.Run(func() { procImmAssociateContextEx.Call(hwnd, 0, flags) })
}
