//go:build !windows && cgo

package window

// setIME: outside Windows the window does not switch the input method; ASCII-only fields still filter what they get
// (field).
func (u *window) setIME(bool) {}
