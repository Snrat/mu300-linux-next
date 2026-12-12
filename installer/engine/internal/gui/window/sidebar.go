//go:build windows || cgo

package window

import (
	"image"
	"image/color"

	"gioui.org/font"
	"gioui.org/layout"
	"gioui.org/op/clip"
	"gioui.org/op/paint"
	"gioui.org/unit"
	"gioui.org/widget"
	"gioui.org/widget/material"
	icondata "golang.org/x/exp/shiny/materialdesign/icons"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui"
)

// icons are the Material icons the window uses, by name: a section's id, an alert's kind or a thing.
var icons = map[string]*widget.Icon{}

func init() {
	for name, data := range map[string][]byte{
		"home": icondata.ActionDashboard, "install": icondata.FileFileDownload, "uninstall": icondata.ActionDelete,
		"other": icondata.ActionBuild, "update": icondata.ActionSystemUpdateAlt, "rollback": icondata.ActionRestore,
		"resume": icondata.AVReplay, "records": icondata.ActionHistory, "device": icondata.HardwarePhoneAndroid,
		"package": icondata.ContentArchive, "signed": icondata.ActionVerifiedUser, "error": icondata.AlertError,
		"warning": icondata.AlertWarning, "info": icondata.ActionInfo, "success": icondata.ActionDone,
		"check": icondata.NavigationCheck, "storage": icondata.DeviceStorage, "lock": icondata.ActionLock,
		"log": icondata.ActionSearch, "settings": icondata.ActionSettings, "wireless": icondata.DeviceDevices,
		"power": icondata.ActionPowerSettingsNew, "plan": icondata.ActionDoneAll,
	} {
		icon, err := widget.NewIcon(data)
		if err != nil {
			panic(err)
		}
		icons[name] = icon
	}
}

func alertIcon(kind string) string {
	if kind == "" {
		return "info"
	}
	return kind
}

// icon draws icon NAME, SIZE dp square, in C.
func (u *window) icon(gtx C, name string, size unit.Dp, c color.NRGBA) D {
	px := gtx.Dp(size)
	gtx.Constraints = layout.Exact(image.Pt(px, px))
	if icon := icons[name]; icon != nil {
		return icon.Layout(gtx, c)
	}
	return D{Size: image.Pt(px, px)}
}

// iconTile is icon NAME on a tinted rounded square of SIZE dp: the alert's colours for an alert's icon,
// the accent's otherwise.
func (u *window) iconTile(gtx C, name string, size, iconSize unit.Dp) D {
	px := gtx.Dp(size)
	gtx.Constraints = layout.Exact(image.Pt(px, px))
	fg, bg := colorAccent, colorAccentBg
	if colors, ok := alertColors[name]; ok {
		fg, bg = colors[0], colors[1]
	}
	paint.FillShape(gtx.Ops, bg, clip.UniformRRect(image.Rectangle{Max: image.Pt(px, px)}, px/4).Op(gtx.Ops))
	layout.Center.Layout(gtx, func(gtx C) D { return u.icon(gtx, name, iconSize, fg) })
	return D{Size: image.Pt(px, px)}
}

// sidebar is the navigation: the installer's name, the sections by group (the current one highlighted),
// and the device and package the operations use.
func (u *window) sidebar(gtx C) D {
	m := u.m
	l := m.Lang
	width := gtx.Dp(236)
	gtx.Constraints = layout.Exact(image.Pt(width, gtx.Constraints.Max.Y))
	paint.FillShape(gtx.Ops, colorNav, clip.Rect{Max: gtx.Constraints.Max}.Op())
	return layout.Flex{Axis: layout.Vertical}.Layout(gtx,
		layout.Rigid(func(gtx C) D {
			return layout.Inset{Top: unit.Dp(22), Bottom: unit.Dp(18), Left: unit.Dp(20), Right: unit.Dp(16)}.Layout(gtx, func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
					layout.Rigid(func(gtx C) D {
						px := gtx.Dp(36)
						gtx.Constraints = layout.Exact(image.Pt(px, px))
						paint.FillShape(gtx.Ops, colorAccent, clip.UniformRRect(image.Rectangle{Max: image.Pt(px, px)}, px/4).Op(gtx.Ops))
						layout.Center.Layout(gtx, func(gtx C) D { return u.icon(gtx, "storage", 21, colorCard) })
						return D{Size: image.Pt(px, px)}
					}),
					layout.Rigid(layout.Spacer{Width: unit.Dp(11)}.Layout),
					layout.Flexed(1, func(gtx C) D {
						return column(gtx, 1,
							func(gtx C) D { return u.label(gtx, 15.5, "MU300 Fusion", colorCard, font.SemiBold) },
							func(gtx C) D { return u.label(gtx, 12, l.T("side.subtitle"), colorNavMuted, font.Normal) })
					}),
				)
			})
		}),
		layout.Flexed(1, func(gtx C) D {
			var entries []layout.Widget
			group := ""
			for _, s := range gui.Sections {
				if s.Group != group {
					group = s.Group
					entries = append(entries, func(gtx C) D {
						return layout.Inset{Top: unit.Dp(16), Bottom: unit.Dp(6), Left: unit.Dp(22)}.Layout(gtx, func(gtx C) D {
							return u.label(gtx, 11.5, l.T(s.Group), colorNavMuted, font.Medium)
						})
					})
				}
				entries = append(entries, func(gtx C) D { return u.navItem(gtx, s.ID) })
			}
			list := material.List(u.th, &u.nav)
			return list.Layout(gtx, len(entries), func(gtx C, i int) D { return entries[i](gtx) })
		}),
		layout.Rigid(u.status),
	)
}

// navItem is section ID's entry: highlighted when it is the current section, faded when the navigation is
// closed (an operation runs or a question waits).
func (u *window) navItem(gtx C, id string) D {
	m := u.m
	action := "nav:" + id
	c := u.click(action)
	input := gtx
	if !m.Can(action) {
		input = gtx.Disabled() // an entry the model does not offer takes no press
	}
	if c.Clicked(input) {
		m.Act(action)
		u.acted()
	}
	current := m.Current() == id
	enabled := m.Can(action)
	if !enabled && !current {
		gtx = gtx.Disabled()
	}
	return layout.Inset{Left: unit.Dp(12), Right: unit.Dp(12), Bottom: unit.Dp(2)}.Layout(gtx, func(gtx C) D {
		return c.Layout(gtx, func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			bg, fg, iconColor, weight := color.NRGBA{}, colorNavText, colorNavMuted, font.Normal
			switch {
			case current:
				bg, fg, iconColor, weight = colorAccent, colorCard, colorCard, font.SemiBold
			case !gtx.Enabled():
				fg, iconColor = rgb(0x56647b), rgb(0x45526a)
			case c.Hovered():
				bg = colorNavHover
			}
			return layout.Stack{}.Layout(gtx,
				layout.Expanded(func(gtx C) D { return fill(gtx, bg, gtx.Dp(8)) }),
				layout.Stacked(func(gtx C) D {
					gtx.Constraints.Min.X = gtx.Constraints.Max.X
					return layout.Inset{Top: unit.Dp(9), Bottom: unit.Dp(9), Left: unit.Dp(10), Right: unit.Dp(10)}.Layout(gtx, func(gtx C) D {
						return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
							layout.Rigid(func(gtx C) D { return u.icon(gtx, id, 19, iconColor) }),
							layout.Rigid(layout.Spacer{Width: unit.Dp(12)}.Layout),
							layout.Flexed(1, func(gtx C) D { return u.label(gtx, 14, m.Lang.T("nav."+id), fg, weight) }),
						)
					})
				}),
			)
		})
	})
}

// status is the device the operations use and the package, always in view.
func (u *window) status(gtx C) D {
	m := u.m
	l := m.Lang
	device, deviceColor := l.T("side.nodevice"), colorNavMuted
	for _, d := range m.Devices {
		if d.Serial == m.Serial {
			name := d.Label
			if name == "" {
				name = l.T("unknown")
			}
			device = name + " · " + maskSerial(d.Serial, d.Wireless)
			deviceColor = rgb(0xf0b44c)
			if d.State == "device" {
				deviceColor = rgb(0x4cc38a)
			}
		}
	}
	pkg, pkgColor := m.Info.Version, rgb(0x4cc38a)
	switch {
	case m.Info.Err != "":
		pkg, pkgColor = l.T("error"), rgb(0xf07167)
	case m.Info.Signer == "" && m.Info.Path != "":
		pkgColor = rgb(0xf0b44c)
	}
	if pkg == "" {
		pkg = "—"
	}
	line := func(icon, title, value string, dot color.NRGBA) layout.Widget {
		return func(gtx C) D {
			return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
				layout.Rigid(func(gtx C) D { return u.icon(gtx, icon, 18, colorNavMuted) }),
				layout.Rigid(layout.Spacer{Width: unit.Dp(10)}.Layout),
				layout.Flexed(1, func(gtx C) D {
					return column(gtx, 1,
						func(gtx C) D { return u.label(gtx, 11.5, title, colorNavMuted, font.Normal) },
						func(gtx C) D { return u.label(gtx, 13, value, colorNavText, font.Medium) })
				}),
				layout.Rigid(func(gtx C) D {
					px := gtx.Dp(9)
					paint.FillShape(gtx.Ops, dot, clip.Ellipse{Max: image.Pt(px, px)}.Op(gtx.Ops))
					return D{Size: image.Pt(px, px)}
				}),
			)
		}
	}
	return layout.Stack{}.Layout(gtx,
		layout.Expanded(func(gtx C) D {
			paint.FillShape(gtx.Ops, rgb(0x0b1424), clip.Rect{Max: gtx.Constraints.Min}.Op())
			return D{Size: gtx.Constraints.Min}
		}),
		layout.Stacked(func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return layout.Inset{Top: unit.Dp(14), Bottom: unit.Dp(16), Left: unit.Dp(20), Right: unit.Dp(18)}.Layout(gtx, func(gtx C) D {
				items := []layout.Widget{line("device", l.T("side.device"), device, deviceColor),
					line("package", l.T("side.package"), pkg, pkgColor)}
				if m.Busy > 0 || m.Remote.Running() {
					items = append(items, func(gtx C) D {
						return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
							layout.Rigid(func(gtx C) D {
								px := gtx.Dp(18)
								gtx.Constraints = layout.Exact(image.Pt(px, px))
								loader := material.Loader(u.th)
								loader.Color = colorAccent
								return loader.Layout(gtx)
							}),
							layout.Rigid(layout.Spacer{Width: unit.Dp(10)}.Layout),
							layout.Rigid(func(gtx C) D { return u.label(gtx, 13, l.T("side.busy"), colorNavText, font.Normal) }))
					})
				}
				return column(gtx, 12, items...)
			})
		}),
	)
}
