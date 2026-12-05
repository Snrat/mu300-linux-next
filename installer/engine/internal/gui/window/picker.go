//go:build windows || cgo

package window

import (
	"gioui.org/layout"
	"gioui.org/unit"
)

// pickKind is a file picker's question: a file to open, a file to save or a folder.
type pickKind int

const (
	pickOpen pickKind = iota
	pickSave
	pickFolder
)

// browse is the button that fills TARGET from the system's file picker (where there is one; elsewhere the
// path is typed).
func (u *window) browse(gtx C, id string, target *string, kind pickKind, pattern string) D {
	if !pickerAvailable {
		return D{}
	}
	return layout.Inset{Left: unit.Dp(8)}.Layout(gtx, func(gtx C) D {
		return u.local(gtx, "browse:"+id, u.m.Lang.T("browse"), u.m.Busy == 0, func() {
			owner, current, m := u.hwnd, *target, u.m
			go func() {
				if path, ok := pick(owner, kind, current, pattern); ok {
					m.Post(func() { *target = path })
				}
			}()
		})
	})
}
