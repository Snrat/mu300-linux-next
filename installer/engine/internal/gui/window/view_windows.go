package window

import (
	"gioui.org/app"
	"gioui.org/io/event"
)

// viewEvent keeps the window's HWND (the owner of the file picker). app.Win32ViewEvent exists only in
// Gio's Windows build.
func (u *window) viewEvent(e event.Event) {
	if v, ok := e.(app.Win32ViewEvent); ok {
		u.hwnd = v.HWND
	}
}
