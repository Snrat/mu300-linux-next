//go:build windows || cgo

// Package window draws the graphical installer's model (package gui) with Gio and turns the user's input
// into its actions. Gio is pure Go on Windows; macOS and Linux need cgo, so without cgo there this package
// is left out of the build.
package window

import (
	"image"
	"image/color"
	"io"
	"runtime"
	"strings"
	"time"

	"gioui.org/app"
	"gioui.org/font"
	"gioui.org/font/gofont"
	"gioui.org/io/clipboard"
	"gioui.org/io/event"
	"gioui.org/io/key"
	"gioui.org/io/pointer"
	"gioui.org/io/system"
	"gioui.org/layout"
	"gioui.org/op"
	"gioui.org/op/clip"
	"gioui.org/op/paint"
	"gioui.org/text"
	"gioui.org/unit"
	"gioui.org/widget"
	"gioui.org/widget/material"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui"
)

type (
	C = layout.Context
	D = layout.Dimensions
)

// The palette: light, with one accent and the alert colours.
var (
	colorBg      = color.NRGBA{R: 0xf4, G: 0xf6, B: 0xf8, A: 0xff}
	colorCard    = color.NRGBA{R: 0xff, G: 0xff, B: 0xff, A: 0xff}
	colorText    = color.NRGBA{R: 0x1f, G: 0x23, B: 0x28, A: 0xff}
	colorMuted   = color.NRGBA{R: 0x57, G: 0x60, B: 0x6a, A: 0xff}
	colorBorder  = color.NRGBA{R: 0xd0, G: 0xd7, B: 0xde, A: 0xff}
	colorAccent  = color.NRGBA{R: 0x1d, G: 0x5f, B: 0xd1, A: 0xff}
	colorDanger  = color.NRGBA{R: 0xc6, G: 0x28, B: 0x28, A: 0xff}
	colorWarning = color.NRGBA{R: 0xa3, G: 0x5c, B: 0x00, A: 0xff}
	colorSuccess = color.NRGBA{R: 0x2e, G: 0x7d, B: 0x32, A: 0xff}
	colorDim     = color.NRGBA{A: 0x88}
	colorTint    = map[string]color.NRGBA{
		"error":   {R: 0xfd, G: 0xec, B: 0xec, A: 0xff},
		"warning": {R: 0xff, G: 0xf4, B: 0xe0, A: 0xff},
		"info":    {R: 0xe8, G: 0xf0, B: 0xfe, A: 0xff},
		"success": {R: 0xe8, G: 0xf5, B: 0xe9, A: 0xff},
	}
)

// typeface is the system's UI font with Chinese glyphs; Gio falls back to other system fonts for the rest.
func typeface() font.Typeface {
	switch runtime.GOOS {
	case "windows":
		return "Microsoft YaHei UI, Microsoft YaHei, Segoe UI"
	case "darwin":
		return "PingFang SC, Helvetica Neue"
	}
	return "Noto Sans CJK SC, Noto Sans, DejaVu Sans"
}

// window draws the model and turns the user's input into its actions.
type window struct {
	w       *app.Window
	m       *gui.Model
	th      *material.Theme
	hwnd    uintptr
	clicks  map[string]*widget.Clickable
	editors map[string]*boundEditor
	bools   map[string]*widget.Bool
	enums   map[string]*widget.Enum
	page    widget.List
	log     widget.List
	dialogs widget.List
	overlay int // the dialog overlay's input tag
	focused string
	closing bool
	shown   gui.Screen // the page of the last frame
	titled  gui.Lang   // the language of the window's title
}

type boundEditor struct {
	ed   widget.Editor
	last string
}

// Run opens the installer's window over MODEL and runs it until it closes; INSTANCE (may be nil) brings it
// to the front when the installer is started again. It returns the process's exit code.
func Run(m *gui.Model, instance *gui.Instance) int {
	app.ID = gui.WindowClass // the window's class, by which a second start finds it on Windows
	w := new(app.Window)
	w.Option(app.Title(m.Lang.T("app.title")), app.Size(unit.Dp(1040), unit.Dp(760)),
		app.MinSize(unit.Dp(760), unit.Dp(560)))
	ui := newWindow(w, m)
	m.SetWake(w.Invalidate)
	if instance != nil {
		go instance.Serve(func() { w.Perform(system.ActionRaise) })
	}
	m.Start()
	ui.loop()
	return m.ExitCode
}

func newWindow(w *app.Window, m *gui.Model) *window {
	th := material.NewTheme()
	th.Shaper = text.NewShaper(text.WithCollection(gofont.Collection()))
	th.Face = typeface()
	th.TextSize = unit.Sp(14)
	th.Palette = material.Palette{Bg: colorBg, Fg: colorText, ContrastBg: colorAccent, ContrastFg: colorCard}
	ui := &window{w: w, m: m, th: th, clicks: map[string]*widget.Clickable{}, editors: map[string]*boundEditor{},
		bools: map[string]*widget.Bool{}, enums: map[string]*widget.Enum{}}
	ui.page.Axis, ui.log.Axis, ui.dialogs.Axis = layout.Vertical, layout.Vertical, layout.Vertical
	return ui
}

func (u *window) loop() {
	var ops op.Ops
	for {
		switch e := u.w.Event().(type) {
		case app.DestroyEvent:
			return
		case app.Win32ViewEvent:
			u.hwnd = e.HWND
		case *app.ClosingEvent:
			if !u.m.RequestClose() {
				e.Abort()
				u.w.Invalidate()
			}
		case app.FrameEvent:
			u.m.Pump()
			gtx := app.NewContext(&ops, e)
			u.frame(gtx)
			e.Frame(gtx.Ops)
			if u.m.ShouldClose && !u.closing {
				u.closing = true
				u.w.Perform(system.ActionClose)
			}
		}
	}
}

func (u *window) frame(gtx C) {
	m := u.m
	if u.titled != m.Lang && u.w != nil {
		u.titled = m.Lang
		u.w.Option(app.Title(m.Lang.T("app.title")))
	}
	if m.Clipboard != "" {
		gtx.Execute(clipboard.WriteCmd{Type: "application/text", Data: io.NopCloser(strings.NewReader(m.Clipboard))})
		m.Clipboard = ""
	}
	if m.Following != "" || m.Remote.Running() || m.Closing || m.Busy > 0 {
		gtx.Execute(op.InvalidateCmd{At: gtx.Now.Add(time.Second)})
	}
	paint.Fill(gtx.Ops, colorBg)
	layout.Flex{Axis: layout.Vertical}.Layout(gtx,
		layout.Rigid(u.header),
		layout.Rigid(u.banner),
		layout.Flexed(1, u.content),
		layout.Rigid(u.footer),
	)
	if m.Dialog() != "" {
		u.dialog(gtx)
	} else {
		u.focused = ""
	}
}

// widgets

func (u *window) click(id string) *widget.Clickable {
	c := u.clicks[id]
	if c == nil {
		c = new(widget.Clickable)
		u.clicks[id] = c
	}
	return c
}

const (
	primary = iota
	secondary
	danger
)

// button is the model's ACTION: drawn enabled only when the model offers it.
func (u *window) button(gtx C, action, label string, style int) D {
	c := u.click(action)
	if c.Clicked(gtx) {
		u.m.Act(action)
	}
	if !u.m.Can(action) {
		gtx = gtx.Disabled()
	}
	return u.styled(gtx, c, label, style)
}

// local is a button of the window itself (copy, browse).
func (u *window) local(gtx C, id, label string, enabled bool, do func()) D {
	c := u.click(id)
	if c.Clicked(gtx) && enabled {
		do()
	}
	if !enabled {
		gtx = gtx.Disabled()
	}
	return u.styled(gtx, c, label, secondary)
}

func (u *window) styled(gtx C, c *widget.Clickable, label string, style int) D {
	gtx.Constraints.Min.X = 0
	b := material.Button(u.th, c, label)
	b.TextSize = unit.Sp(14)
	b.Inset = layout.Inset{Top: unit.Dp(8), Bottom: unit.Dp(8), Left: unit.Dp(14), Right: unit.Dp(14)}
	b.CornerRadius = unit.Dp(6)
	switch style {
	case secondary:
		b.Background, b.Color = color.NRGBA{R: 0xe6, G: 0xea, B: 0xef, A: 0xff}, colorText
	case danger:
		b.Background = colorDanger
	}
	if !gtx.Enabled() {
		b.Background, b.Color = color.NRGBA{R: 0xf0, G: 0xf2, B: 0xf4, A: 0xff}, color.NRGBA{R: 0xa8, G: 0xae, B: 0xb4, A: 0xff}
	}
	return b.Layout(gtx)
}

// field is a single-line input bound to TARGET; MASK hides it (passwords).
func (u *window) field(gtx C, id string, target *string, label string, mask bool) D {
	b := u.editors[id]
	if b == nil {
		b = &boundEditor{}
		b.ed.SingleLine = true
		if mask {
			b.ed.Mask = '•'
		}
		b.ed.SetText(*target)
		b.last = *target
		u.editors[id] = b
	}
	if *target != b.last {
		b.ed.SetText(*target)
		b.last = *target
	}
	if u.m.Busy > 0 && u.m.Dialog() == "" {
		gtx = gtx.Disabled()
	}
	gtx.Constraints.Min.X = gtx.Constraints.Max.X
	d := layout.Flex{Axis: layout.Vertical}.Layout(gtx,
		layout.Rigid(func(gtx C) D { return u.caption(gtx, label, colorMuted) }),
		layout.Rigid(layout.Spacer{Height: unit.Dp(4)}.Layout),
		layout.Rigid(func(gtx C) D {
			return widget.Border{Color: colorBorder, CornerRadius: unit.Dp(6), Width: unit.Dp(1)}.Layout(gtx, func(gtx C) D {
				return layout.UniformInset(unit.Dp(8)).Layout(gtx, func(gtx C) D {
					gtx.Constraints.Min.X = gtx.Constraints.Max.X
					e := material.Editor(u.th, &b.ed, "")
					e.TextSize = unit.Sp(14)
					return e.Layout(gtx)
				})
			})
		}),
	)
	if text := b.ed.Text(); text != b.last {
		*target, b.last = text, text
		gtx.Execute(op.InvalidateCmd{})
	}
	return d
}

// focus moves the keyboard to editor ID once (a dialog's typed confirmation).
func (u *window) focus(gtx C, id string) {
	if b := u.editors[id]; b != nil && u.focused != id {
		u.focused = id
		gtx.Execute(key.FocusCmd{Tag: &b.ed})
	}
}

func (u *window) check(gtx C, id string, target *bool, label string) D {
	b := u.bools[id]
	if b == nil {
		b = new(widget.Bool)
		u.bools[id] = b
	}
	b.Value = *target
	if u.m.Busy > 0 && u.m.Dialog() == "" {
		gtx = gtx.Disabled()
	}
	c := material.CheckBox(u.th, b, label)
	c.TextSize = unit.Sp(14)
	d := c.Layout(gtx)
	*target = b.Value
	return d
}

func (u *window) enum(id string) *widget.Enum {
	e := u.enums[id]
	if e == nil {
		e = new(widget.Enum)
		u.enums[id] = e
	}
	return e
}

func (u *window) label(gtx C, size float32, txt string, c color.NRGBA, weight font.Weight) D {
	l := material.Label(u.th, unit.Sp(size), txt)
	l.Color, l.Font.Weight = c, weight
	return l.Layout(gtx)
}

func (u *window) body(gtx C, txt string) D { return u.label(gtx, 14, txt, colorText, font.Normal) }
func (u *window) caption(gtx C, txt string, c color.NRGBA) D {
	return u.label(gtx, 12.5, txt, c, font.Normal)
}
func (u *window) heading(gtx C, txt string) D { return u.label(gtx, 22, txt, colorText, font.SemiBold) }
func (u *window) subheading(gtx C, txt string) D {
	return u.label(gtx, 16, txt, colorText, font.SemiBold)
}

func fill(gtx C, c color.NRGBA, radius int) D {
	size := gtx.Constraints.Min
	paint.FillShape(gtx.Ops, c, clip.UniformRRect(image.Rectangle{Max: size}, radius).Op(gtx.Ops))
	return D{Size: size}
}

// card is a white box around W.
func (u *window) card(gtx C, w layout.Widget) D {
	return u.box(gtx, colorCard, colorBorder, w)
}

func (u *window) box(gtx C, bg, border color.NRGBA, w layout.Widget) D {
	return layout.Stack{}.Layout(gtx,
		layout.Expanded(func(gtx C) D { return fill(gtx, bg, gtx.Dp(8)) }),
		layout.Stacked(func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return widget.Border{Color: border, CornerRadius: unit.Dp(8), Width: unit.Dp(1)}.Layout(gtx, func(gtx C) D {
				return layout.UniformInset(unit.Dp(14)).Layout(gtx, func(gtx C) D {
					gtx.Constraints.Min.X = gtx.Constraints.Max.X
					return w(gtx)
				})
			})
		}),
	)
}

// alert is a tinted box with TEXT: KIND "error", "warning", "info" or "success".
func (u *window) alert(gtx C, kind, txt string) D {
	fg := map[string]color.NRGBA{"error": colorDanger, "warning": colorWarning, "info": colorAccent, "success": colorSuccess}[kind]
	return u.box(gtx, colorTint[kind], fg, func(gtx C) D { return u.label(gtx, 14, txt, fg, font.Medium) })
}

func column(gtx C, gap unit.Dp, widgets ...layout.Widget) D {
	var children []layout.FlexChild
	for i, w := range widgets {
		if w == nil {
			continue
		}
		if i > 0 && len(children) > 0 {
			children = append(children, layout.Rigid(layout.Spacer{Height: gap}.Layout))
		}
		children = append(children, layout.Rigid(w))
	}
	return layout.Flex{Axis: layout.Vertical}.Layout(gtx, children...)
}

func row(gtx C, widgets ...layout.Widget) D {
	var children []layout.FlexChild
	for i, w := range widgets {
		if w == nil {
			continue
		}
		if i > 0 && len(children) > 0 {
			children = append(children, layout.Rigid(layout.Spacer{Width: unit.Dp(8)}.Layout))
		}
		children = append(children, layout.Rigid(w))
	}
	return layout.Flex{Axis: layout.Horizontal, Alignment: layout.Middle}.Layout(gtx, children...)
}

// header, banner, content, footer

func (u *window) header(gtx C) D {
	m := u.m
	return layout.Stack{}.Layout(gtx,
		layout.Expanded(func(gtx C) D { return fill(gtx, colorCard, 0) }),
		layout.Stacked(func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return layout.Inset{Top: unit.Dp(12), Bottom: unit.Dp(12), Left: unit.Dp(20), Right: unit.Dp(20)}.Layout(gtx, func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D {
						return column(gtx, 2,
							func(gtx C) D { return u.label(gtx, 17, m.Lang.T("app.title"), colorText, font.SemiBold) },
							func(gtx C) D { return u.caption(gtx, m.Lang.T("app.subtitle"), colorMuted) })
					}),
					layout.Rigid(func(gtx C) D {
						if m.Busy == 0 && !m.Remote.Running() {
							return D{}
						}
						gtx.Constraints.Max = image.Pt(gtx.Dp(22), gtx.Dp(22))
						return material.Loader(u.th).Layout(gtx)
					}),
					layout.Rigid(layout.Spacer{Width: unit.Dp(12)}.Layout),
					layout.Rigid(func(gtx C) D { return u.button(gtx, "lang", m.Lang.T("lang.switch"), secondary) }),
				)
			})
		}),
	)
}

func (u *window) banner(gtx C) D {
	m := u.m
	b := m.Banner
	if m.Closing {
		b = &gui.Banner{Kind: "warning", Key: "close.waiting"}
	}
	if b == nil {
		return D{}
	}
	return layout.Inset{Top: unit.Dp(10), Left: unit.Dp(20), Right: unit.Dp(20)}.Layout(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		fg := map[string]color.NRGBA{"error": colorDanger, "warning": colorWarning, "info": colorAccent, "success": colorSuccess}[b.Kind]
		return u.box(gtx, colorTint[b.Kind], fg, func(gtx C) D {
			return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
				layout.Flexed(1, func(gtx C) D { return u.label(gtx, 14, b.In(m.Lang), fg, font.Medium) }),
				layout.Rigid(func(gtx C) D {
					if m.Closing {
						return D{}
					}
					return layout.Inset{Left: unit.Dp(8)}.Layout(gtx, func(gtx C) D {
						return u.button(gtx, "dismiss", m.Lang.T("dismiss"), secondary)
					})
				}),
			)
		})
	})
}

// content is the page, centred, scrolling.
func (u *window) content(gtx C) D {
	if u.m.Screen != u.shown {
		u.shown, u.page.Position = u.m.Screen, layout.Position{}
	}
	items := u.pageItems()
	return layout.Inset{Top: unit.Dp(14), Left: unit.Dp(20), Right: unit.Dp(8)}.Layout(gtx, func(gtx C) D {
		list := material.List(u.th, &u.page)
		return list.Layout(gtx, len(items), func(gtx C, i int) D {
			return layout.Inset{Bottom: unit.Dp(12), Right: unit.Dp(12)}.Layout(gtx, func(gtx C) D {
				maxWidth := gtx.Dp(920)
				if gtx.Constraints.Max.X > maxWidth {
					gtx.Constraints.Max.X = maxWidth
				}
				gtx.Constraints.Min.X = gtx.Constraints.Max.X
				return items[i](gtx)
			})
		})
	})
}

func (u *window) footer(gtx C) D {
	buttons := u.footerButtons()
	if len(buttons) == 0 {
		return D{}
	}
	return layout.Stack{}.Layout(gtx,
		layout.Expanded(func(gtx C) D { return fill(gtx, colorCard, 0) }),
		layout.Stacked(func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return layout.Inset{Top: unit.Dp(10), Bottom: unit.Dp(10), Left: unit.Dp(20), Right: unit.Dp(20)}.Layout(gtx, func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle, Spacing: layout.SpaceStart}.Layout(gtx, buttons...)
			})
		}),
	)
}

// dialog draws the model's dialog over a dimmed page that takes no input.
func (u *window) dialog(gtx C) {
	size := gtx.Constraints.Max
	paint.FillShape(gtx.Ops, colorDim, clip.Rect{Max: size}.Op())
	area := clip.Rect{Max: size}.Push(gtx.Ops)
	event.Op(gtx.Ops, &u.overlay)
	for {
		if _, ok := gtx.Event(pointer.Filter{Target: &u.overlay, Kinds: pointer.Press | pointer.Release | pointer.Scroll}); !ok {
			break
		}
	}
	area.Pop()
	layout.Center.Layout(gtx, func(gtx C) D {
		width := min(gtx.Dp(600), size.X-gtx.Dp(40))
		gtx.Constraints = layout.Exact(image.Pt(width, 0))
		gtx.Constraints.Max.Y = size.Y - gtx.Dp(60)
		return u.card(gtx, func(gtx C) D {
			items := u.dialogItems(gtx)
			list := material.List(u.th, &u.dialogs)
			return list.Layout(gtx, len(items), func(gtx C, i int) D {
				return layout.Inset{Bottom: unit.Dp(10)}.Layout(gtx, items[i])
			})
		})
	})
}

// RunError shows MESSAGE in a window until it is closed: a start that cannot open the engine. It returns
// the command line's failure code.
func RunError(lang gui.Lang, message string) int {
	app.ID = gui.WindowClass
	w := new(app.Window)
	w.Option(app.Title(lang.T("app.title")), app.Size(unit.Dp(640), unit.Dp(320)))
	u := newWindow(w, gui.NewModel(nil, lang, gui.Config{}))
	var ops op.Ops
	for {
		switch e := w.Event().(type) {
		case app.DestroyEvent:
			return 1
		case app.FrameEvent:
			gtx := app.NewContext(&ops, e)
			paint.Fill(gtx.Ops, colorBg)
			layout.UniformInset(unit.Dp(24)).Layout(gtx, func(gtx C) D {
				return column(gtx, 12,
					func(gtx C) D { return u.heading(gtx, lang.T("error")) },
					func(gtx C) D { return u.alert(gtx, "error", message) },
					func(gtx C) D {
						return u.local(gtx, "close", lang.T("dismiss"), true, func() { w.Perform(system.ActionClose) })
					})
			})
			e.Frame(gtx.Ops)
		}
	}
}
