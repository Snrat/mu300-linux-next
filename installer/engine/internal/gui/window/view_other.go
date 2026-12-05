//go:build !windows && cgo

package window

import "gioui.org/io/event"

// viewEvent: outside Windows the window needs no native handle (there is no native file picker).
func (u *window) viewEvent(event.Event) {}
