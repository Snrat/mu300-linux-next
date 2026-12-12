//go:build windows || cgo

// Package window draws the graphical installer's model (package gui) with Gio and turns the user's input
// into its actions. Gio is pure Go on Windows; macOS and Linux need cgo, so without cgo there this package
// is left out of the build.
//
// The window is divided by function: the navigation on the left (the overview, the device operations over
// ADB, the installed system over SSH, the records), the current device and package under it, and on the
// right the section's title, its steps, the page and the page's buttons.
package window

import (
	"image"
	"image/color"
	"io"
	"runtime"
	"strings"
	"time"
	"unicode/utf8"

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

func rgb(v uint32) color.NRGBA {
	return color.NRGBA{R: uint8(v >> 16), G: uint8(v >> 8), B: uint8(v), A: 0xff}
}

// The palette: a dark navigation, a light page, one accent and the alert colours.
var (
	colorBg       = rgb(0xf3f5f9)
	colorCard     = rgb(0xffffff)
	colorText     = rgb(0x1b2330)
	colorMuted    = rgb(0x5b6675)
	colorBorder   = rgb(0xe1e6ee)
	colorAccent   = rgb(0x2563eb)
	colorAccentBg = rgb(0xeaf1fe)
	colorDanger   = rgb(0xc62828)
	colorWarning  = rgb(0xa35c00)
	colorSuccess  = rgb(0x2e7d32)
	colorNav      = rgb(0x111c30)
	colorNavHover = rgb(0x1c2a44)
	colorNavText  = rgb(0xd6deea)
	colorNavMuted = rgb(0x7f8ea6)
	colorShadow   = color.NRGBA{A: 0x10}
	colorDim      = color.NRGBA{R: 0x0b, G: 0x14, B: 0x24, A: 0x99}
	alertColors   = map[string][2]color.NRGBA{
		"error":   {colorDanger, rgb(0xfdecec)},
		"warning": {colorWarning, rgb(0xfff4e0)},
		"info":    {colorAccent, colorAccentBg},
		"success": {colorSuccess, rgb(0xe8f5e9)},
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
	nav     widget.List
	overlay int // the dialog overlay's input tag
	focused string
	closing bool
	shown   gui.Screen // the page of the last frame
	titled  gui.Lang   // the language of the window's title
	// asciiFocus: an ASCII-only field has the keyboard in this frame; imeOff: the input method is off (setIME)
	asciiFocus, imeOff bool
	// changed: input in this frame changed the model (acted), so the frame ends by asking for another one
	changed bool
	// focusWait: the dialog field focus() waits for (created later in the frame that asked)
	focusWait string
	// section: the section of the last frame; the page scrolls back to its top when it changes
	section string
}

// asciiFields are the fields that take only printable ASCII (gui.ASCIIOnly): passwords, addresses, the partition
// size, typed confirmations, the hotspot key and the APN. The input method is off while they have the keyboard
// (Windows). The hotspot name and file paths keep it: they may be Chinese.
var asciiFields = map[string]bool{
	"address": true, "apn": true, "key": true, "size": true, "format": true,
	"typed": true, "question-typed": true, "decision-typed": true, "model-typed": true, "remote-typed": true,
	"remote-host": true, "remote-password": true, "remote-password-again": true,
	"resume-password": true, "verify-host": true, "verify-password": true,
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
	w.Option(app.Title(m.Lang.T("app.title")), app.Size(unit.Dp(1180), unit.Dp(780)),
		app.MinSize(unit.Dp(900), unit.Dp(580)))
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
	ui.page.Axis, ui.log.Axis, ui.dialogs.Axis, ui.nav.Axis = layout.Vertical, layout.Vertical, layout.Vertical, layout.Vertical
	return ui
}

func (u *window) loop() {
	var ops op.Ops
	for {
		switch e := u.w.Event().(type) {
		case app.DestroyEvent:
			return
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
		default:
			u.viewEvent(e) // the native window handle, where the platform gives one (view_*.go)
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
	u.asciiFocus = false
	defer func() {
		if u.asciiFocus != u.imeOff {
			u.imeOff = u.asciiFocus
			u.setIME(!u.asciiFocus)
		}
	}()
	if m.Following != "" || m.Remote.Running() || m.Closing || m.Busy > 0 {
		gtx.Execute(op.InvalidateCmd{At: gtx.Now.Add(time.Second)})
	}
	paint.Fill(gtx.Ops, colorBg)
	layout.Flex{}.Layout(gtx,
		layout.Rigid(u.sidebar),
		layout.Flexed(1, func(gtx C) D {
			return layout.Flex{Axis: layout.Vertical}.Layout(gtx,
				layout.Rigid(u.sectionHeader),
				layout.Rigid(u.banner),
				layout.Flexed(1, u.content),
				layout.Rigid(u.footer),
			)
		}),
	)
	if m.Dialog() != "" {
		u.dialog(gtx)
	} else {
		u.focused, u.focusWait = "", ""
	}
	if u.changed {
		u.changed = false
		gtx.Execute(op.InvalidateCmd{})
	}
}

// acted records that input handled in this frame changed the model. A control handles its click while the
// frame is laid out, after the sidebar, the header and the cards above it were drawn from the old state; Gio
// draws again only on the next input (a button's press animation asks for frames, a checkbox, a radio button,
// a tile or a sidebar entry does not), so the window showed half the change until the pointer crossed another
// control, and a second click then undid or repeated the first. The frame now ends by asking for another.
func (u *window) acted() { u.changed = true }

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
	return u.actionButton(gtx, action, action, label, style)
}

// actionButton is button ACTION under the click state ID: two controls with one action (a page's button and
// the sidebar's entry) must not share one, or hovering either lights both and a press on one is drawn on both.
// A control the model does not offer is disabled before it reads its input: it took the press and drew the
// press animation of a working button, and then nothing happened.
func (u *window) actionButton(gtx C, id, action, label string, style int) D {
	c := u.click(id)
	if !u.m.Can(action) {
		gtx = gtx.Disabled()
	}
	if c.Clicked(gtx) {
		u.m.Act(action)
		u.acted()
	}
	return u.styled(gtx, c, label, style)
}

// local is a button of the window itself (copy, browse).
func (u *window) local(gtx C, id, label string, enabled bool, do func()) D {
	c := u.click(id)
	if !enabled {
		gtx = gtx.Disabled()
	}
	if c.Clicked(gtx) {
		do()
		u.acted()
	}
	return u.styled(gtx, c, label, secondary)
}

func (u *window) styled(gtx C, c *widget.Clickable, label string, style int) D {
	gtx.Constraints.Min.X = 0
	b := material.Button(u.th, c, label)
	b.TextSize = unit.Sp(14)
	b.Inset = layout.Inset{Top: unit.Dp(9), Bottom: unit.Dp(9), Left: unit.Dp(16), Right: unit.Dp(16)}
	b.CornerRadius = unit.Dp(8)
	switch style {
	case secondary:
		b.Background, b.Color = rgb(0xe8ecf2), colorText
	case danger:
		b.Background = colorDanger
	}
	if !gtx.Enabled() {
		b.Background, b.Color = rgb(0xeff2f6), rgb(0xa6aeb9)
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
	focused := gtx.Focused(&b.ed)
	if focused && asciiFields[id] {
		u.asciiFocus = true
	}
	d := layout.Flex{Axis: layout.Vertical}.Layout(gtx,
		layout.Rigid(func(gtx C) D { return u.caption(gtx, label, colorMuted) }),
		layout.Rigid(layout.Spacer{Height: unit.Dp(5)}.Layout),
		layout.Rigid(func(gtx C) D {
			border, bg := colorBorder, colorCard
			switch {
			case focused:
				border = colorAccent
			case !gtx.Enabled():
				bg = colorBg // it takes no caret now: it must not look like a field that does
			}
			return layout.Stack{}.Layout(gtx,
				layout.Expanded(func(gtx C) D { return fill(gtx, bg, gtx.Dp(8)) }),
				layout.Stacked(func(gtx C) D {
					return widget.Border{Color: border, CornerRadius: unit.Dp(8), Width: unit.Dp(1)}.Layout(gtx, func(gtx C) D {
						return layout.Inset{Top: unit.Dp(9), Bottom: unit.Dp(9), Left: unit.Dp(11), Right: unit.Dp(11)}.Layout(gtx,
							func(gtx C) D {
								gtx.Constraints.Min.X = gtx.Constraints.Max.X
								e := material.Editor(u.th, &b.ed, "")
								e.TextSize = unit.Sp(14)
								return e.Layout(gtx)
							})
					})
				}),
			)
		}),
	)
	if text := b.ed.Text(); text != b.last {
		if asciiFields[id] {
			if clean, dropped := gui.ASCIIOnly(text); clean != text {
				// the caret stays after what was typed: the clean form of the text before it
				caret, _ := b.ed.Selection()
				runes := []rune(text)
				if caret > len(runes) {
					caret = len(runes)
				}
				before, _ := gui.ASCIIOnly(string(runes[:caret]))
				b.ed.SetText(clean)
				n := utf8.RuneCountInString(before)
				b.ed.SetCaret(n, n)
				text = clean
				if dropped {
					u.m.Say("info", "input.ascii")
				}
			}
		}
		*target, b.last = text, text
		u.acted()
	}
	return d
}

// focus moves the keyboard to editor ID once (a dialog's typed confirmation). The first time a dialog opens,
// its field is created after this call, later in the same frame: the next frame, asked for once, focuses it
// (the field had no caret, and what was typed went nowhere, until the user clicked into it).
func (u *window) focus(gtx C, id string) {
	if u.focused == id {
		return
	}
	b := u.editors[id]
	if b == nil {
		if u.focusWait != id {
			u.focusWait = id
			u.acted()
		}
		return
	}
	u.focused, u.focusWait = id, ""
	gtx.Execute(key.FocusCmd{Tag: &b.ed})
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
	c.TextSize, c.Color, c.IconColor = unit.Sp(14), colorText, colorAccent
	d := c.Layout(gtx)
	if *target != b.Value {
		*target = b.Value
		u.acted()
	}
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
func (u *window) subheading(gtx C, txt string) D {
	return u.label(gtx, 15, txt, colorText, font.SemiBold)
}

func fill(gtx C, c color.NRGBA, radius int) D {
	size := gtx.Constraints.Min
	paint.FillShape(gtx.Ops, c, clip.UniformRRect(image.Rectangle{Max: size}, radius).Op(gtx.Ops))
	return D{Size: size}
}

// box is a rounded box with a border and padding, as wide as it may be.
func (u *window) box(gtx C, bg, border color.NRGBA, pad unit.Dp, w layout.Widget) D {
	return layout.Stack{}.Layout(gtx,
		layout.Expanded(func(gtx C) D { return fill(gtx, bg, gtx.Dp(10)) }),
		layout.Stacked(func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return widget.Border{Color: border, CornerRadius: unit.Dp(10), Width: unit.Dp(1)}.Layout(gtx, func(gtx C) D {
				return layout.UniformInset(pad).Layout(gtx, func(gtx C) D {
					gtx.Constraints.Min.X = gtx.Constraints.Max.X
					return w(gtx)
				})
			})
		}),
	)
}

// card is a white panel with a soft shadow; TITLE and ICON head it when given, TRAILING sits at its right.
func (u *window) card(gtx C, icon, title string, trailing layout.Widget, w layout.Widget) D {
	return layout.Stack{}.Layout(gtx,
		layout.Expanded(func(gtx C) D {
			defer op.Offset(image.Pt(0, gtx.Dp(2))).Push(gtx.Ops).Pop()
			return fill(gtx, colorShadow, gtx.Dp(12))
		}),
		layout.Stacked(func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return layout.Stack{}.Layout(gtx,
				layout.Expanded(func(gtx C) D { return fill(gtx, colorCard, gtx.Dp(12)) }),
				layout.Stacked(func(gtx C) D {
					return widget.Border{Color: colorBorder, CornerRadius: unit.Dp(12), Width: unit.Dp(1)}.Layout(gtx, func(gtx C) D {
						return layout.UniformInset(unit.Dp(18)).Layout(gtx, func(gtx C) D {
							gtx.Constraints.Min.X = gtx.Constraints.Max.X
							if title == "" {
								return w(gtx)
							}
							return column(gtx, 14, func(gtx C) D { return u.cardTitle(gtx, icon, title, trailing) }, w)
						})
					})
				}),
			)
		}),
	)
}

func (u *window) cardTitle(gtx C, icon, title string, trailing layout.Widget) D {
	return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
		layout.Rigid(func(gtx C) D {
			if icon == "" {
				return D{}
			}
			return layout.Inset{Right: unit.Dp(10)}.Layout(gtx, func(gtx C) D { return u.iconTile(gtx, icon, 30, 18) })
		}),
		layout.Flexed(1, func(gtx C) D { return u.subheading(gtx, title) }),
		layout.Rigid(func(gtx C) D {
			if trailing == nil {
				return D{}
			}
			return trailing(gtx)
		}),
	)
}

// alert is a tinted box with TEXT: KIND "error", "warning", "info" or "success".
func (u *window) alert(gtx C, kind, txt string) D {
	colors := alertColors[kind]
	return u.box(gtx, colors[1], colors[1], 12, func(gtx C) D {
		return layout.Flex{}.Layout(gtx,
			layout.Rigid(func(gtx C) D {
				return layout.Inset{Right: unit.Dp(10)}.Layout(gtx, func(gtx C) D { return u.icon(gtx, alertIcon(kind), 18, colors[0]) })
			}),
			layout.Flexed(1, func(gtx C) D { return u.label(gtx, 14, txt, colors[0], font.Medium) }),
		)
	})
}

func column(gtx C, gap unit.Dp, widgets ...layout.Widget) D {
	var children []layout.FlexChild
	for _, w := range widgets {
		if w == nil {
			continue
		}
		if len(children) > 0 {
			children = append(children, layout.Rigid(layout.Spacer{Height: gap}.Layout))
		}
		children = append(children, layout.Rigid(w))
	}
	return layout.Flex{Axis: layout.Vertical}.Layout(gtx, children...)
}

func row(gtx C, widgets ...layout.Widget) D {
	var children []layout.FlexChild
	for _, w := range widgets {
		if w == nil {
			continue
		}
		if len(children) > 0 {
			children = append(children, layout.Rigid(layout.Spacer{Width: unit.Dp(8)}.Layout))
		}
		children = append(children, layout.Rigid(w))
	}
	return layout.Flex{Axis: layout.Horizontal, Alignment: layout.Middle}.Layout(gtx, children...)
}

// grid lays WIDGETS out in COLS equal columns, row by row.
func grid(gtx C, cols int, gap unit.Dp, widgets ...layout.Widget) D {
	var rows []layout.Widget
	for start := 0; start < len(widgets); start += cols {
		cells := widgets[start:min(start+cols, len(widgets))]
		rows = append(rows, func(gtx C) D {
			var children []layout.FlexChild
			for i := range cols {
				if i > 0 {
					children = append(children, layout.Rigid(layout.Spacer{Width: gap}.Layout))
				}
				var cell layout.Widget = func(gtx C) D { return D{} }
				if i < len(cells) {
					cell = cells[i]
				}
				children = append(children, layout.Flexed(1, cell))
			}
			return layout.Flex{}.Layout(gtx, children...)
		})
	}
	return column(gtx, gap, rows...)
}

// the right side: the section's header, the message line, the page and its buttons

func (u *window) sectionHeader(gtx C) D {
	m := u.m
	l := m.Lang
	section := m.Current()
	headline, desc := l.T("section.home"), l.T("home.intro")
	if section != "home" {
		headline, desc = l.T("purpose."+section), l.T("purpose."+section+".desc")
	}
	steps, step := m.Flow()
	return layout.Stack{}.Layout(gtx,
		layout.Expanded(func(gtx C) D { return fill(gtx, colorCard, 0) }),
		layout.Stacked(func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return layout.Inset{Top: unit.Dp(18), Bottom: unit.Dp(16), Left: unit.Dp(28), Right: unit.Dp(24)}.Layout(gtx, func(gtx C) D {
				head := func(gtx C) D {
					return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
						layout.Rigid(func(gtx C) D {
							return layout.Inset{Right: unit.Dp(14)}.Layout(gtx, func(gtx C) D { return u.iconTile(gtx, section, 44, 24) })
						}),
						layout.Flexed(1, func(gtx C) D {
							return column(gtx, 3,
								func(gtx C) D { return u.label(gtx, 21, headline, colorText, font.SemiBold) },
								func(gtx C) D { return u.caption(gtx, desc, colorMuted) })
						}),
						layout.Rigid(func(gtx C) D {
							return layout.Inset{Left: unit.Dp(12)}.Layout(gtx, func(gtx C) D {
								return u.button(gtx, "lang", l.T("lang.switch"), secondary)
							})
						}),
					)
				}
				if step < 0 {
					return head(gtx)
				}
				return column(gtx, 16, head, func(gtx C) D { return u.stepper(gtx, steps, step) })
			})
		}),
		layout.Expanded(func(gtx C) D {
			// the header's bottom edge
			size := gtx.Constraints.Min
			paint.FillShape(gtx.Ops, colorBorder, clip.Rect{Min: image.Pt(0, size.Y-1), Max: size}.Op())
			return D{Size: size}
		}),
	)
}

// stepper shows the flow's STEPS, the CURRENT one highlighted, the ones before it done.
func (u *window) stepper(gtx C, steps []string, current int) D {
	l := u.m.Lang
	var children []layout.FlexChild
	for i, key := range steps {
		if i > 0 {
			done := i <= current
			children = append(children, layout.Flexed(1, func(gtx C) D {
				height := gtx.Dp(2)
				width := gtx.Constraints.Max.X
				c := colorBorder
				if done {
					c = colorAccent
				}
				return layout.Inset{Left: unit.Dp(10), Right: unit.Dp(10)}.Layout(gtx, func(gtx C) D {
					width = gtx.Constraints.Max.X
					paint.FillShape(gtx.Ops, c, clip.Rect{Max: image.Pt(width, height)}.Op())
					return D{Size: image.Pt(width, height)}
				})
			}))
		}
		children = append(children, layout.Rigid(func(gtx C) D {
			return row(gtx,
				func(gtx C) D { return u.stepMark(gtx, i, current) },
				func(gtx C) D {
					c, weight := colorMuted, font.Normal
					if i == current {
						c, weight = colorText, font.SemiBold
					}
					return u.label(gtx, 13.5, l.T(key), c, weight)
				})
		}))
	}
	return layout.Flex{Alignment: layout.Middle}.Layout(gtx, children...)
}

func (u *window) stepMark(gtx C, i, current int) D {
	size := gtx.Dp(24)
	gtx.Constraints = layout.Exact(image.Pt(size, size))
	circle := clip.Ellipse{Max: image.Pt(size, size)}
	switch {
	case i < current:
		paint.FillShape(gtx.Ops, colorAccent, circle.Op(gtx.Ops))
		layout.Center.Layout(gtx, func(gtx C) D { return u.icon(gtx, "check", 15, colorCard) })
	case i == current:
		paint.FillShape(gtx.Ops, colorAccent, circle.Op(gtx.Ops))
		layout.Center.Layout(gtx, func(gtx C) D { return u.label(gtx, 12.5, itoa(i+1), colorCard, font.Bold) })
	default:
		paint.FillShape(gtx.Ops, colorBorder, circle.Op(gtx.Ops))
		inner := gtx.Dp(2)
		paint.FillShape(gtx.Ops, colorCard, clip.Ellipse{Min: image.Pt(inner, inner), Max: image.Pt(size-inner, size-inner)}.Op(gtx.Ops))
		layout.Center.Layout(gtx, func(gtx C) D { return u.label(gtx, 12.5, itoa(i+1), colorMuted, font.Medium) })
	}
	return D{Size: image.Pt(size, size)}
}

func itoa(n int) string {
	if n < 10 {
		return string(rune('0' + n))
	}
	return string(rune('0'+n/10)) + string(rune('0'+n%10))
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
	colors := alertColors[b.Kind]
	return layout.Inset{Top: unit.Dp(14), Left: unit.Dp(28), Right: unit.Dp(28)}.Layout(gtx, func(gtx C) D {
		maxWidth := gtx.Dp(980)
		if gtx.Constraints.Max.X > maxWidth {
			gtx.Constraints.Max.X = maxWidth
		}
		return u.box(gtx, colors[1], colors[1], 12, func(gtx C) D {
			return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
				layout.Rigid(func(gtx C) D {
					return layout.Inset{Right: unit.Dp(10)}.Layout(gtx, func(gtx C) D { return u.icon(gtx, alertIcon(b.Kind), 20, colors[0]) })
				}),
				layout.Flexed(1, func(gtx C) D { return u.label(gtx, 14, b.In(m.Lang), colors[0], font.Medium) }),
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

// content is the page, scrolling, at most 980 dp wide.
func (u *window) content(gtx C) D {
	// sections share pages (install, uninstall and other the options page): one opened from another scrolled
	// down on it opened scrolled down too, its first controls out of view
	if section := u.m.Current(); u.m.Screen != u.shown || section != u.section {
		u.shown, u.section, u.page.Position = u.m.Screen, section, layout.Position{}
	}
	items := u.pageItems()
	return layout.Inset{Top: unit.Dp(18), Left: unit.Dp(28), Right: unit.Dp(12)}.Layout(gtx, func(gtx C) D {
		list := material.List(u.th, &u.page)
		return list.Layout(gtx, len(items), func(gtx C, i int) D {
			return layout.Inset{Bottom: unit.Dp(16), Right: unit.Dp(16)}.Layout(gtx, func(gtx C) D {
				maxWidth := gtx.Dp(980)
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
	back, forward := u.footerButtons()
	if len(back) == 0 && len(forward) == 0 {
		return D{}
	}
	return layout.Stack{}.Layout(gtx,
		layout.Expanded(func(gtx C) D {
			size := gtx.Constraints.Min
			paint.FillShape(gtx.Ops, colorCard, clip.Rect{Max: size}.Op())
			paint.FillShape(gtx.Ops, colorBorder, clip.Rect{Max: image.Pt(size.X, 1)}.Op())
			return D{Size: size}
		}),
		layout.Stacked(func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return layout.Inset{Top: unit.Dp(12), Bottom: unit.Dp(12), Left: unit.Dp(28), Right: unit.Dp(28)}.Layout(gtx, func(gtx C) D {
				children := append(back, layout.Flexed(1, func(gtx C) D { return D{Size: image.Pt(gtx.Constraints.Min.X, 0)} }))
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx, append(children, forward...)...)
			})
		}),
	)
}

// dialog draws the model's dialog over a dimmed window that takes no input.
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
		width := min(gtx.Dp(620), size.X-gtx.Dp(40))
		gtx.Constraints = layout.Exact(image.Pt(width, 0))
		gtx.Constraints.Max.Y = size.Y - gtx.Dp(60)
		return u.card(gtx, "", "", nil, func(gtx C) D {
			items := u.dialogItems(gtx)
			list := material.List(u.th, &u.dialogs)
			return list.Layout(gtx, len(items), func(gtx C, i int) D {
				return layout.Inset{Bottom: unit.Dp(12)}.Layout(gtx, items[i])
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
					func(gtx C) D { return u.label(gtx, 21, lang.T("error"), colorText, font.SemiBold) },
					func(gtx C) D { return u.alert(gtx, "error", message) },
					func(gtx C) D {
						return u.local(gtx, "close", lang.T("dismiss"), true, func() { w.Perform(system.ActionClose) })
					})
			})
			e.Frame(gtx.Ops)
		}
	}
}
