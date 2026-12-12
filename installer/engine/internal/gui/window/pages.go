//go:build windows || cgo

package window

import (
	"fmt"
	"image"
	"path/filepath"
	"strings"
	"time"

	"gioui.org/font"
	"gioui.org/io/key"
	"gioui.org/layout"
	"gioui.org/op/clip"
	"gioui.org/op/paint"
	"gioui.org/unit"
	"gioui.org/widget/material"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
)

// The pages: each is a list of cards (pageItems) and the footer's buttons; the section header above them
// says where the user is.

func (u *window) pageItems() []layout.Widget {
	switch u.m.Screen {
	case gui.ScreenOptions:
		return u.optionsPage()
	case gui.ScreenPlan:
		return u.planPage()
	case gui.ScreenProgress:
		return u.progressPage()
	case gui.ScreenResume:
		return u.resumePage()
	case gui.ScreenRemote:
		return u.remotePage()
	case gui.ScreenRecords:
		return u.recordsPage()
	}
	return u.homePage()
}

// footerButtons are the page's buttons: going back on the left, going on on the right.
func (u *window) footerButtons() (back, forward []layout.FlexChild) {
	m := u.m
	l := m.Lang
	add := func(list *[]layout.FlexChild, action, label string, style int) {
		if len(*list) > 0 {
			*list = append(*list, layout.Rigid(layout.Spacer{Width: unit.Dp(10)}.Layout))
		}
		*list = append(*list, layout.Rigid(func(gtx C) D { return u.button(gtx, action, label, style) }))
	}
	switch m.Screen {
	case gui.ScreenOptions:
		add(&back, "back", l.T("back"), secondary)
		label := l.T("options.plan")
		if m.Method == "uninstall" {
			label = l.T("options.plan.uninstall")
		}
		add(&forward, "plan", label, primary)
	case gui.ScreenPlan:
		add(&back, "back", l.T("back"), secondary)
		style, label := primary, l.T("plan.start")
		if m.Word == "ERASE" || (m.Tx != nil && m.Tx.Choices.Method == "uninstall") {
			style = danger
		}
		if m.Tx != nil && m.Tx.Choices.Method == "uninstall" {
			label = l.T("plan.start.uninstall")
		}
		add(&forward, "start", label, style)
	case gui.ScreenProgress:
		if m.Can("home") {
			add(&back, "home", l.T("home"), secondary)
		}
		if m.Can("decision-reopen") {
			add(&forward, "decision-reopen", l.T("decision.reopen"), secondary)
		}
		if m.OperationActive() {
			add(&forward, "pause", l.T("progress.pause"), secondary)
		} else if m.Tx != nil && m.Tx.Status != "completed" && m.Can("retry") {
			add(&forward, "retry", l.T("progress.retry"), primary)
		}
	}
	return back, forward
}

func maskSerial(serial string, wireless bool) string {
	if wireless || len(serial) <= 4 {
		return serial
	}
	return "••••" + serial[len(serial)-4:]
}

// overview

func (u *window) homePage() []layout.Widget {
	m := u.m
	l := m.Lang
	items := []layout.Widget{
		func(gtx C) D {
			if gtx.Constraints.Max.X < gtx.Dp(760) {
				return column(gtx, 16, u.packageCard, u.devicesCard)
			}
			return layout.Flex{}.Layout(gtx,
				layout.Flexed(0.42, u.packageCard),
				layout.Rigid(layout.Spacer{Width: unit.Dp(16)}.Layout),
				layout.Flexed(0.58, u.devicesCard))
		},
	}
	if len(m.Unfinished()) > 0 {
		items = append(items, u.unfinishedCard)
	}
	items = append(items, func(gtx C) D {
		var tiles []layout.Widget
		for _, p := range []string{"install", "uninstall", "other", "update", "rollback", "resume", "records"} {
			tiles = append(tiles, func(gtx C) D { return u.tile(gtx, p) })
		}
		cols := 2
		if gtx.Constraints.Max.X > gtx.Dp(900) {
			cols = 3
		}
		return column(gtx, 12,
			func(gtx C) D { return u.label(gtx, 15, l.T("home.quick"), colorText, font.SemiBold) },
			func(gtx C) D { return grid(gtx, cols, 12, tiles...) })
	})
	return append(items, u.creditsCard)
}

// creditsCard names the author of the installer this one comes from and the projects it builds on.
func (u *window) creditsCard(gtx C) D {
	l := u.m.Lang
	rows := []layout.Widget{func(gtx C) D { return u.body(gtx, l.T("credits.author", gui.InstallerAuthor)) }}
	for _, c := range gui.Credits {
		rows = append(rows, func(gtx C) D {
			return column(gtx, 2,
				func(gtx C) D { return u.label(gtx, 14, c.Name, colorText, font.SemiBold) },
				func(gtx C) D { return u.caption(gtx, l.T("credits.authors", c.Authors)+" · "+c.URL, colorMuted) })
		})
	}
	return u.card(gtx, "info", l.T("credits.title"), nil, func(gtx C) D { return column(gtx, 10, rows...) })
}

// tile is a purpose of the overview: its icon, name and description; a click opens its section.
func (u *window) tile(gtx C, p string) D {
	m := u.m
	action := "purpose:" + p
	c := u.click(action)
	if !m.Can(action) {
		gtx = gtx.Disabled()
	}
	if c.Clicked(gtx) {
		m.Act(action)
		u.acted()
	}
	return c.Layout(gtx, func(gtx C) D {
		border := colorBorder
		if c.Hovered() && gtx.Enabled() {
			border = colorAccent
		}
		if !gtx.Enabled() {
			// while a task of the user's runs (the device scan when the installer starts, a refresh) the
			// tiles take no click: they looked like tiles that do, and the click was dropped unseen
			defer paint.PushOpacity(gtx.Ops, 0.5).Pop()
		}
		return u.box(gtx, colorCard, border, 16, func(gtx C) D {
			return layout.Flex{}.Layout(gtx,
				layout.Rigid(func(gtx C) D {
					return layout.Inset{Right: unit.Dp(12)}.Layout(gtx, func(gtx C) D { return u.iconTile(gtx, p, 36, 20) })
				}),
				layout.Flexed(1, func(gtx C) D {
					return column(gtx, 4,
						func(gtx C) D { return u.label(gtx, 14.5, m.Lang.T("nav."+p), colorText, font.SemiBold) },
						func(gtx C) D { return u.caption(gtx, m.Lang.T("purpose."+p+".desc"), colorMuted) })
				}),
			)
		})
	})
}

func (u *window) packageCard(gtx C) D {
	m := u.m
	l := m.Lang
	info := m.Info
	return u.card(gtx, "package", l.T("package.title"), nil, func(gtx C) D {
		kind := l.T("package.extracted")
		if info.Bundle {
			kind = l.T("package.bundle")
		}
		blocks := []layout.Widget{func(gtx C) D { return u.caption(gtx, kind+" · "+info.Path, colorMuted) }}
		if info.Version != "" {
			blocks = append(blocks, func(gtx C) D { return u.body(gtx, l.T("package.version", info.Version)) })
		}
		if len(info.Products) > 0 {
			blocks = append(blocks, func(gtx C) D { return u.body(gtx, l.T("package.products", l.BundleModels(info.Products))) })
		}
		switch {
		case info.Err != "":
			blocks = append(blocks, func(gtx C) D { return u.alert(gtx, "error", info.Err) })
		case info.Signer != "":
			blocks = append(blocks, func(gtx C) D { return u.signed(gtx, info.Signer) })
		case info.Path != "":
			blocks = append(blocks, func(gtx C) D { return u.alert(gtx, "warning", l.T("package.unsigned")) })
		}
		return column(gtx, 8, blocks...)
	})
}

func (u *window) signed(gtx C, signer string) D {
	return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
		layout.Rigid(func(gtx C) D { return u.icon(gtx, "signed", 18, colorSuccess) }),
		layout.Rigid(layout.Spacer{Width: unit.Dp(6)}.Layout),
		layout.Flexed(1, func(gtx C) D {
			return u.label(gtx, 14, u.m.Lang.T("package.signed", signer), colorSuccess, font.Medium)
		}))
}

// deviceRows are the listed devices with their select buttons.
func (u *window) deviceRows(gtx C) D {
	m := u.m
	l := m.Lang
	if len(m.Devices) == 0 {
		text := l.T("devices.none")
		if !m.DevicesLoaded {
			text = l.T("busy")
		}
		return u.caption(gtx, text, colorMuted)
	}
	var rows []layout.Widget
	for _, d := range m.Devices {
		rows = append(rows, func(gtx C) D {
			kind := l.T("devices.usb")
			if d.Wireless {
				kind = l.T("devices.wireless")
			}
			state := l.T("state." + d.State)
			if strings.HasPrefix(state, "state.") {
				state = d.State
			}
			name := d.Label
			if name == "" {
				name = l.T("unknown")
			}
			selected := d.Serial == m.Serial
			bg, border := colorCard, colorBorder
			if selected {
				bg, border = colorAccentBg, colorAccent
			}
			return u.box(gtx, bg, border, 10, func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
					layout.Rigid(func(gtx C) D {
						return layout.Inset{Right: unit.Dp(10)}.Layout(gtx, func(gtx C) D { return u.icon(gtx, "device", 20, colorMuted) })
					}),
					layout.Flexed(1, func(gtx C) D {
						return column(gtx, 2,
							func(gtx C) D { return u.label(gtx, 14, name, colorText, font.Medium) },
							func(gtx C) D {
								return u.caption(gtx, fmt.Sprintf("%s · %s · %s", maskSerial(d.Serial, d.Wireless), state, kind), colorMuted)
							})
					}),
					layout.Rigid(func(gtx C) D {
						if selected {
							return row(gtx,
								func(gtx C) D { return u.icon(gtx, "check", 18, colorAccent) },
								func(gtx C) D { return u.label(gtx, 13.5, l.T("devices.selected"), colorAccent, font.SemiBold) })
						}
						return u.button(gtx, "select:"+d.Serial, l.T("devices.select"), secondary)
					}),
				)
			})
		})
	}
	return column(gtx, 8, rows...)
}

func (u *window) wirelessControls(gtx C, disconnect bool) D {
	m := u.m
	l := m.Lang
	return column(gtx, 8,
		func(gtx C) D {
			return layout.Flex{Alignment: layout.End}.Layout(gtx,
				layout.Flexed(1, func(gtx C) D {
					return u.field(gtx, "address", &m.Address, l.T("wireless.title")+" · "+l.T("wireless.address"), false)
				}),
				layout.Rigid(layout.Spacer{Width: unit.Dp(8)}.Layout),
				layout.Rigid(func(gtx C) D { return u.button(gtx, "connect", l.T("wireless.connect"), secondary) }),
				layout.Rigid(func(gtx C) D {
					if !disconnect || !m.Can("disconnect") {
						return D{}
					}
					return layout.Inset{Left: unit.Dp(8)}.Layout(gtx, func(gtx C) D {
						return u.button(gtx, "disconnect", l.T("wireless.disconnect"), secondary)
					})
				}),
			)
		},
		func(gtx C) D { return u.caption(gtx, l.T("wireless.help"), colorMuted) },
	)
}

func (u *window) devicesCard(gtx C) D {
	m := u.m
	l := m.Lang
	refresh := func(gtx C) D { return u.button(gtx, "refresh", l.T("devices.refresh"), secondary) }
	return u.card(gtx, "device", l.T("devices.title"), refresh, func(gtx C) D {
		return column(gtx, 14, u.deviceRows, func(gtx C) D { return u.wirelessControls(gtx, m.Screen == gui.ScreenHome) })
	})
}

func (u *window) unfinishedCard(gtx C) D {
	m := u.m
	l := m.Lang
	return u.card(gtx, "resume", l.T("unfinished.title"), nil, func(gtx C) D {
		var blocks []layout.Widget
		for _, r := range m.Unfinished() {
			blocks = append(blocks, func(gtx C) D { return u.recordRow(gtx, r, "continue:"+r.ID, l.T("unfinished.continue")) })
		}
		return column(gtx, 10, blocks...)
	})
}

func (u *window) recordRow(gtx C, r *gui.Snapshot, action, label string) D {
	m := u.m
	when := time.Unix(int64(r.Updated), 0).Format("2006-01-02 15:04")
	return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
		layout.Flexed(1, func(gtx C) D {
			return column(gtx, 3,
				func(gtx C) D { return u.label(gtx, 14, m.RecordLine(r), colorText, font.Medium) },
				func(gtx C) D { return u.caption(gtx, when+" · "+r.Short()+" · "+r.Device.Serial, colorMuted) })
		}),
		layout.Rigid(func(gtx C) D { return u.button(gtx, action, label, primary) }),
	)
}

// options

func (u *window) optionsPage() []layout.Widget {
	m := u.m
	l := m.Lang
	items := []layout.Widget{u.devicesCard}
	if m.Package != nil {
		items = append(items, func(gtx C) D {
			return u.card(gtx, "package", l.T("package.title"), nil, func(gtx C) D {
				return u.packageLine(gtx, m.Package.Profile, m.Package.ReleaseVersion, m.Package.Signer)
			})
		})
	}
	if m.Mode == "other" {
		items = append(items, u.methodCard)
	}
	if m.SizeOffered() || m.FormatOffered() || m.Method == "boot" {
		items = append(items, func(gtx C) D {
			return u.card(gtx, "storage", l.T("method."+m.Method), nil, func(gtx C) D {
				var blocks []layout.Widget
				if m.SizeOffered() {
					blocks = append(blocks, func(gtx C) D { return u.field(gtx, "size", &m.Size, l.T("options.size"), false) })
				}
				if m.FormatOffered() {
					blocks = append(blocks, func(gtx C) D { return u.field(gtx, "format", &m.Format, l.T("options.format"), false) })
				}
				if m.Method == "boot" {
					blocks = append(blocks,
						func(gtx C) D { return u.check(gtx, "repair", &m.RepairBoot, l.T("options.repair")) },
						func(gtx C) D { return u.caption(gtx, l.T("options.repair.desc"), colorMuted) })
				}
				return column(gtx, 12, blocks...)
			})
		})
	}
	if m.SettingsOffered() {
		items = append(items, u.settingsCard)
	}
	if m.ExtensionsOffered() {
		items = append(items, u.extensionsCard)
	}
	if problem := m.OptionsProblem(); problem != "" {
		items = append(items, func(gtx C) D { return u.alert(gtx, "warning", problem) })
	}
	return items
}

func (u *window) packageLine(gtx C, profile, version, signer string) D {
	l := u.m.Lang
	// the device's own model once it is known, else every model the package installs on
	name := l.ProductModels(profile)
	if model := l.DeviceModel(u.m.Device); model != "" {
		name = model
	}
	return column(gtx, 6,
		func(gtx C) D { return u.body(gtx, l.T("package.selected", name, version)) },
		func(gtx C) D {
			if signer != "" {
				return u.signed(gtx, signer)
			}
			return u.alert(gtx, "warning", l.T("package.unsigned"))
		})
}

func (u *window) methodCard(gtx C) D {
	m := u.m
	l := m.Lang
	e := u.enum("method")
	e.Value = m.Method
	return u.card(gtx, "other", l.T("method.title"), nil, func(gtx C) D {
		var options []layout.Widget
		for _, method := range gui.OtherMethods {
			options = append(options, func(gtx C) D {
				action := "method:" + method
				// the whole card chooses its method: it is drawn as one choice, and its description below the
				// radio button's line took no clicks
				card := u.click("method-card:" + method)
				g := gtx
				if !m.Can(action) {
					g = gtx.Disabled()
				}
				if card.Clicked(g) {
					e.Value = method
					// the radio button clicked before keeps the keyboard and its halo otherwise
					g.Execute(key.FocusCmd{})
				}
				selected := m.Method == method
				return card.Layout(g, func(gtx C) D {
					bg, border := colorCard, colorBorder
					switch {
					case selected:
						bg, border = colorAccentBg, colorAccent
					case card.Hovered() && gtx.Enabled():
						border = colorAccent
					}
					if !gtx.Enabled() {
						defer paint.PushOpacity(gtx.Ops, 0.5).Pop()
					}
					return u.box(gtx, bg, border, 12, func(gtx C) D {
						return column(gtx, 2,
							func(gtx C) D {
								r := material.RadioButton(u.th, e, method, l.T("method."+method))
								r.TextSize, r.IconColor = unit.Sp(14.5), colorAccent
								return r.Layout(gtx)
							},
							func(gtx C) D {
								return layout.Inset{Left: unit.Dp(32)}.Layout(gtx, func(gtx C) D {
									return u.caption(gtx, l.T("method."+method+".desc"), colorMuted)
								})
							})
					})
				})
			})
		}
		d := grid(gtx, 2, 10, options...)
		if e.Value != m.Method {
			m.Act("method:" + e.Value)
			u.acted()
		}
		return d
	})
}

func (u *window) settingsCard(gtx C) D {
	m := u.m
	l := m.Lang
	return u.card(gtx, "settings", l.T("settings.title"), nil, func(gtx C) D {
		return column(gtx, 12,
			func(gtx C) D {
				return layout.Flex{}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.field(gtx, "ssid", &m.SSID, l.T("settings.ssid"), false) }),
					layout.Rigid(layout.Spacer{Width: unit.Dp(12)}.Layout),
					layout.Flexed(1, func(gtx C) D { return u.field(gtx, "key", &m.Key, l.T("settings.key"), false) }))
			},
			func(gtx C) D { return u.field(gtx, "apn", &m.APN, l.T("settings.apn"), false) },
		)
	})
}

func (u *window) extensionsCard(gtx C) D {
	m := u.m
	l := m.Lang
	return u.card(gtx, "package", l.T("ext.title"), nil, func(gtx C) D {
		blocks := []layout.Widget{
			func(gtx C) D { return u.caption(gtx, l.T("ext.hint"), colorMuted) },
			func(gtx C) D {
				return layout.Flex{Alignment: layout.End}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.field(gtx, "extpath", &m.ExtPath, l.T("ext.path"), false) }),
					layout.Rigid(func(gtx C) D { return u.browse(gtx, "extpath", &m.ExtPath, pickOpen, "*.zip") }),
					layout.Rigid(layout.Spacer{Width: unit.Dp(8)}.Layout),
					layout.Rigid(func(gtx C) D { return u.button(gtx, "import-ext", l.T("ext.import"), secondary) }),
				)
			},
			func(gtx C) D { return u.check(gtx, "allow-unsigned-ext", &m.AllowUnsignedExt, l.T("ext.unsigned")) },
		}
		groups, members := m.ExtensionGroups()
		for _, group := range groups {
			blocks = append(blocks, func(gtx C) D { return u.extensionGroup(gtx, group, members[group]) })
		}
		if len(m.Imported) > 0 {
			blocks = append(blocks, func(gtx C) D { return u.button(gtx, "clear-ext", l.T("ext.clear"), secondary) })
		}
		return column(gtx, 10, blocks...)
	})
}

func (u *window) extensionGroup(gtx C, group string, members []service.Imported) D {
	m := u.m
	l := m.Lang
	return u.box(gtx, colorBg, colorBorder, 12, func(gtx C) D {
		var blocks []layout.Widget
		if group != "" {
			blocks = append(blocks, func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.label(gtx, 14, l.T("ext.group", group), colorText, font.SemiBold) }),
					layout.Rigid(func(gtx C) D { return u.button(gtx, "ext-none:"+group, l.T("ext.group.none"), secondary) }))
			})
		}
		for _, i := range members {
			blocks = append(blocks, func(gtx C) D {
				id := i.Ext.ID
				selected := m.Selected[id]
				was := selected
				origin := l.T("ext.signed", i.Signer)
				if i.Signer == "" {
					origin = l.T("ext.unsigned.label")
				}
				if i.Member != "" {
					origin += l.T("ext.bundle", filepath.Base(i.File))
				}
				d := column(gtx, 2,
					func(gtx C) D { return u.check(gtx, "ext:"+id, &selected, id+" — "+i.Label()) },
					func(gtx C) D {
						return layout.Inset{Left: unit.Dp(32)}.Layout(gtx, func(gtx C) D { return u.caption(gtx, origin, colorMuted) })
					})
				if selected != was {
					m.Act("ext:" + id)
					u.acted()
				}
				return d
			})
		}
		return column(gtx, 6, blocks...)
	})
}

// plan

func (u *window) planPage() []layout.Widget {
	m := u.m
	l := m.Lang
	s := m.Tx
	if s == nil {
		return nil
	}
	device := s.Device.Model + " · " + s.Device.Serial
	if m.Device != nil {
		device = l.T("plan.device", l.DeviceModel(m.Device), m.Device.Model, m.Device.Slot)
	}
	version := s.Package.ReleaseVersion
	if version == "" {
		version = s.Package.Name
	}
	items := []layout.Widget{
		func(gtx C) D {
			return u.card(gtx, "plan", m.Title(), nil, func(gtx C) D {
				blocks := []layout.Widget{
					func(gtx C) D { return u.label(gtx, 14, device, colorText, font.Medium) },
					func(gtx C) D { return u.packageLine(gtx, s.Package.Profile, version, s.Package.Signer) },
				}
				for _, line := range m.Lines {
					blocks = append(blocks, func(gtx C) D {
						return layout.Flex{}.Layout(gtx,
							layout.Rigid(func(gtx C) D {
								return layout.Inset{Right: unit.Dp(8), Top: unit.Dp(1)}.Layout(gtx, func(gtx C) D { return u.icon(gtx, "check", 17, colorAccent) })
							}),
							layout.Flexed(1, func(gtx C) D { return u.body(gtx, line) }))
					})
				}
				return column(gtx, 10, blocks...)
			})
		},
	}
	if s.ModelOverride != nil {
		items = append(items, func(gtx C) D { return u.alert(gtx, "error", l.T("plan.model")) })
	}
	if m.Word == "ERASE" {
		items = append(items, func(gtx C) D { return u.alert(gtx, "error", strings.Join(m.Lines[:min(2, len(m.Lines))], "\n")) })
	}
	items = append(items, func(gtx C) D {
		return u.card(gtx, "lock", l.T("plan.confirm.title"), nil, func(gtx C) D {
			return u.field(gtx, "typed", &m.Typed, l.T("plan.confirm", m.Word), false)
		})
	})
	return items
}

// progress

func (u *window) progressPage() []layout.Widget {
	m := u.m
	l := m.Lang
	s := m.Tx
	if s == nil {
		return nil
	}
	items := []layout.Widget{u.activity}
	if s.Status == "completed" {
		items = append(items, u.result)
	} else {
		if help := m.WaitingHelp(); help != "" {
			items = append(items, func(gtx C) D { return u.alert(gtx, "info", help) })
		}
		if m.WaitingForAndroid() {
			items = append(items, func(gtx C) D {
				return u.card(gtx, "wireless", l.T("wireless.title"), nil, func(gtx C) D {
					return column(gtx, 8,
						func(gtx C) D { return u.caption(gtx, l.T("progress.reconnect"), colorMuted) },
						func(gtx C) D { return u.wirelessControls(gtx, false) })
				})
			})
		}
		if m.WaitingForOpenWrt() {
			items = append(items, u.verification)
		}
		for _, warning := range u.progressWarnings() {
			items = append(items, func(gtx C) D { return u.alert(gtx, "error", warning) })
		}
		if s.Error != nil && s.Error.Message != "" {
			items = append(items, func(gtx C) D {
				return column(gtx, 8,
					func(gtx C) D { return u.alert(gtx, "error", s.Error.Message) },
					func(gtx C) D { return u.button(gtx, "copy-diagnostics", l.T("progress.copy.diagnostics"), secondary) })
			})
		}
		switch {
		case s.Status == "cancelled":
			items = append(items, func(gtx C) D { return u.alert(gtx, "info", l.T("progress.cancelled")) })
		case s.Status == "failed":
			items = append(items, func(gtx C) D { return u.caption(gtx, l.T("progress.failed"), colorMuted) })
		case m.Stopped && m.Offer() == nil:
			items = append(items, func(gtx C) D { return u.alert(gtx, "warning", l.T("progress.stopped")) })
		}
	}
	return append(items, u.logPanel)
}

func (u *window) progressWarnings() []string {
	m := u.m
	l := m.Lang
	s := m.Tx
	var out []string
	if s.Unsafe {
		out = append(out, l.T("progress.unsafe"))
	}
	if s.Choices.Method == "uninstall" && s.Uninstall != nil && s.Uninstall.Armed {
		out = append(out, l.T("progress.uninstall.armed"))
	} else if s.Choices.Method == "uninstall" && s.Unsafe {
		out = append(out, l.T("progress.uninstall.uncertain"))
	}
	if s.Expand != nil && s.Expand.ResetArmed {
		out = append(out, l.T("progress.expand.armed"))
	} else if s.Expand != nil && s.Expand.Committed {
		out = append(out, l.T("progress.expand.committed"))
	}
	return out
}

// engineSteps are the engine's five phases of the followed operation.
func (u *window) engineSteps(gtx C) D {
	m := u.m
	current := gui.Phase(m.Tx.Stage)
	if m.Tx.Status == "completed" {
		current = 5
	}
	var children []layout.FlexChild
	for i, name := range m.Steps() {
		children = append(children, layout.Flexed(1, func(gtx C) D {
			c, bar, weight := colorMuted, colorBorder, font.Normal
			switch {
			case i < current:
				c, bar = colorSuccess, colorSuccess
			case i == current:
				c, bar, weight = colorAccent, colorAccent, font.SemiBold
			}
			return layout.Inset{Right: unit.Dp(8)}.Layout(gtx, func(gtx C) D {
				return column(gtx, 6,
					func(gtx C) D {
						height, width := gtx.Dp(4), gtx.Constraints.Max.X
						paint.FillShape(gtx.Ops, bar, clip.UniformRRect(image.Rectangle{Max: image.Pt(width, height)}, height/2).Op(gtx.Ops))
						return D{Size: image.Pt(width, height)}
					},
					func(gtx C) D { return u.label(gtx, 12.5, name, c, weight) })
			})
		}))
	}
	return layout.Flex{}.Layout(gtx, children...)
}

func (u *window) activity(gtx C) D {
	m := u.m
	l := m.Lang
	s := m.Tx
	icon := "info"
	switch {
	case s.Status == "completed":
		icon = "success"
	case s.Status == "failed":
		icon = "error"
	case s.Waiting():
		icon = "device"
	}
	status := m.StatusLabel(s.Status) + " · " + l.T("progress.elapsed", m.Duration(m.Elapsed(time.Now())))
	return u.card(gtx, icon, m.Title(), func(gtx C) D { return u.caption(gtx, status, colorMuted) }, func(gtx C) D {
		blocks := []layout.Widget{
			u.engineSteps,
			func(gtx C) D {
				tool := s.Device.Model + " · " + s.Package.ReleaseVersion
				if s.Details.Tool != "" {
					tool += " · " + s.Details.Tool
				}
				return u.caption(gtx, tool, colorMuted)
			},
		}
		if t := m.Transfer; t != nil && s.Status == "running" && t.Total > 0 {
			blocks = append(blocks,
				func(gtx C) D { return u.body(gtx, fmt.Sprintf("%s  %d%%", t.Name, t.Bytes*100/t.Total)) },
				func(gtx C) D {
					bar := material.ProgressBar(u.th, float32(t.Bytes)/float32(t.Total))
					bar.Color, bar.TrackColor, bar.Height, bar.Radius = colorAccent, colorAccentBg, unit.Dp(8), unit.Dp(4)
					return bar.Layout(gtx)
				},
				func(gtx C) D { return u.caption(gtx, m.TransferLine(), colorMuted) })
		} else if s.Status == "running" {
			blocks = append(blocks, func(gtx C) D {
				return row(gtx,
					func(gtx C) D {
						px := gtx.Dp(20)
						gtx.Constraints = layout.Exact(image.Pt(px, px))
						return material.Loader(u.th).Layout(gtx)
					},
					func(gtx C) D { return u.caption(gtx, l.T("progress.working"), colorMuted) })
			})
		}
		return column(gtx, 12, blocks...)
	})
}

func (u *window) verification(gtx C) D {
	m := u.m
	l := m.Lang
	s := m.Tx
	return u.card(gtx, "power", l.T("stage.openwrt_boot"), nil, func(gtx C) D {
		blocks := []layout.Widget{
			func(gtx C) D {
				return layout.Flex{}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.field(gtx, "verify-host", &m.VerifyHost, l.T("progress.verify.host"), false) }),
					layout.Rigid(layout.Spacer{Width: unit.Dp(12)}.Layout),
					layout.Flexed(1, func(gtx C) D {
						return u.field(gtx, "verify-password", &m.VerifyPassword, l.T("progress.verify.password"), true)
					}))
			},
		}
		if s.Choices.Method != "uninstall" && s.Choices.Method != "expand" {
			login := l.T("done.login.default")
			if s.Choices.Method == "boot" {
				login = l.T("done.login.existing")
			}
			blocks = append(blocks, func(gtx C) D { return u.caption(gtx, login, colorMuted) })
		}
		if s.Details.VerificationError != "" {
			blocks = append(blocks, func(gtx C) D {
				return u.alert(gtx, "warning", l.T("progress.verify.error", s.Details.VerificationError))
			})
		}
		blocks = append(blocks, func(gtx C) D {
			return row(gtx,
				func(gtx C) D {
					if !m.ManualRestart() {
						return D{}
					}
					return u.button(gtx, "reboot", l.T("progress.reboot"), primary)
				},
				func(gtx C) D { return u.button(gtx, "verify", l.T("progress.verify"), secondary) })
		})
		return column(gtx, 12, blocks...)
	})
}

func (u *window) result(gtx C) D {
	m := u.m
	l := m.Lang
	s := m.Tx
	r := s.Result
	method := s.Choices.Method
	return u.card(gtx, "success", l.T("done.result"), nil, func(gtx C) D {
		var blocks []layout.Widget
		fact := func(name, value string) {
			blocks = append(blocks, func(gtx C) D {
				return layout.Flex{}.Layout(gtx,
					layout.Rigid(func(gtx C) D {
						gtx.Constraints.Min.X = gtx.Dp(230)
						return u.caption(gtx, name, colorMuted)
					}),
					layout.Flexed(1, func(gtx C) D { return u.label(gtx, 14, value, colorText, font.Medium) }))
			})
		}
		if r != nil {
			if method == "uninstall" || method == "expand" {
				// a removal from the TF card or the userdata image leaves Android's capacity as it was (G9c-3)
				if r.FilesystemBytes > 0 {
					fact(l.T("done.android"), m.GiB(r.FilesystemBytes))
				}
			} else {
				if r.FilesystemBytes > 0 {
					fact(l.T("done.actual"), m.GiB(r.FilesystemBytes))
				}
				if r.URL != "" {
					fact(l.T("done.visit"), r.URL)
				}
			}
			if h := r.Hotspot; h != nil {
				name := h.SSID
				if name == "" {
					name = h.SSIDPattern + l.T("done.hotspot.mac")
				}
				switch h.Source {
				case "android":
					name += " · " + l.T("done.hotspot.android")
				case "user":
					name += " · " + l.T("done.hotspot.user")
				case "generated":
					name += " · " + l.T("done.hotspot.generated")
				}
				fact(l.T("done.hotspot"), name)
			}
			if m.Revealed != "" {
				blocks = append(blocks, func(gtx C) D {
					colors := alertColors["warning"]
					return u.box(gtx, colors[1], colors[0], 14, func(gtx C) D {
						return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
							layout.Flexed(1, func(gtx C) D {
								return column(gtx, 4,
									func(gtx C) D { return u.label(gtx, 13, l.T("done.password.title"), colors[0], font.SemiBold) },
									func(gtx C) D { return u.label(gtx, 22, m.Revealed, colorText, font.Bold) })
							}),
							layout.Rigid(func(gtx C) D {
								return u.local(gtx, "copy-password", l.T("copy"), true, func() {
									m.Clipboard = m.Revealed
									m.Say("success", "copied")
								})
							}))
					})
				})
			}
			if r.BackupDirectory != "" {
				blocks = append(blocks, func(gtx C) D { return u.caption(gtx, l.T("done.backups", r.BackupDirectory), colorMuted) })
			}
			if r.PriorDataIdentityChanged {
				blocks = append(blocks, func(gtx C) D { return u.alert(gtx, "error", l.T("done.identity")) })
			}
		}
		next := l.T("done.next.install")
		migrated := method == "uninstall" && s.Migrated()
		switch method {
		case "uninstall":
			next = l.T("done.next.uninstall")
			if migrated {
				next = l.T("done.next.migrate")
			}
		case "expand":
			next = l.T("done.next.expand")
		}
		blocks = append(blocks, func(gtx C) D { return u.subheading(gtx, l.T("done.next")) },
			func(gtx C) D { return u.body(gtx, next) })
		if migrated {
			// the second half of a migration: a new installation, nothing imported from the old system
			blocks = append(blocks, func(gtx C) D {
				return u.actionButton(gtx, "done:install", "nav:install", l.T("done.install.next"), primary)
			})
		}
		if method != "uninstall" && method != "expand" {
			login := l.T("done.login.default")
			if method == "boot" {
				login = l.T("done.login.existing")
			}
			blocks = append(blocks, func(gtx C) D { return u.caption(gtx, login, colorMuted) })
		}
		return column(gtx, 10, blocks...)
	})
}

func (u *window) logPanel(gtx C) D {
	m := u.m
	l := m.Lang
	lines := m.Log
	copyLog := func(gtx C) D {
		return u.local(gtx, "copy-log", l.T("copy"), len(lines) > 0, func() {
			m.Clipboard = strings.Join(lines, "\n")
			m.Say("success", "copied")
		})
	}
	return u.card(gtx, "log", l.T("progress.log"), copyLog, func(gtx C) D {
		if len(lines) == 0 {
			return u.caption(gtx, l.T("progress.log.empty"), colorMuted)
		}
		gtx.Constraints.Max.Y = gtx.Dp(240)
		list := material.List(u.th, &u.log)
		return list.Layout(gtx, len(lines), func(gtx C, i int) D {
			return u.caption(gtx, lines[len(lines)-1-i], colorText)
		})
	})
}

// resume

func (u *window) resumePage() []layout.Widget {
	m := u.m
	l := m.Lang
	records := m.Resumable()
	maintenance := false
	for _, r := range records {
		maintenance = maintenance || r.Choices.Method == "uninstall" || r.Choices.Method == "expand"
	}
	items := []layout.Widget{func(gtx C) D {
		return u.card(gtx, "resume", l.T("resume.title"), nil, func(gtx C) D {
			blocks := []layout.Widget{func(gtx C) D { return u.caption(gtx, l.T("resume.intro"), colorMuted) }}
			if len(records) == 0 {
				blocks = append(blocks, func(gtx C) D { return u.alert(gtx, "info", l.T("resume.none")) })
			}
			for _, r := range records {
				blocks = append(blocks, func(gtx C) D {
					label := l.T("resume.continue")
					if kind, _ := r.PendingOffer(); kind != "" {
						label = l.T("resume.decision")
					}
					return u.box(gtx, colorBg, colorBorder, 12, func(gtx C) D { return u.recordRow(gtx, r, "continue:"+r.ID, label) })
				})
			}
			return column(gtx, 10, blocks...)
		})
	}}
	items = append(items, func(gtx C) D {
		return u.card(gtx, "lock", l.T("resume.password"), nil, func(gtx C) D {
			return u.field(gtx, "resume-password", &m.ResumePassword, l.T("resume.password"), true)
		})
	})
	if maintenance {
		items = append(items, u.reconnectCard)
	}
	return items
}

func (u *window) reconnectCard(gtx C) D {
	m := u.m
	l := m.Lang
	e := u.enum("reconnect")
	e.Value = m.ReconnectSerial
	refresh := func(gtx C) D { return u.button(gtx, "refresh", l.T("devices.refresh"), secondary) }
	return u.card(gtx, "wireless", l.T("resume.reconnect"), refresh, func(gtx C) D {
		blocks := []layout.Widget{
			func(gtx C) D { return u.caption(gtx, l.T("resume.reconnect.help"), colorMuted) },
			func(gtx C) D { return material.RadioButton(u.th, e, "", l.T("resume.keep")).Layout(gtx) },
		}
		for _, d := range m.Devices {
			blocks = append(blocks, func(gtx C) D {
				return material.RadioButton(u.th, e, d.Serial, d.Label+" · "+d.Serial+" · "+d.State).Layout(gtx)
			})
		}
		blocks = append(blocks, func(gtx C) D { return u.wirelessControls(gtx, false) })
		d := column(gtx, 8, blocks...)
		if m.ReconnectSerial != e.Value {
			m.ReconnectSerial = e.Value
			u.acted()
		}
		return d
	})
}

// remote

func (u *window) remotePage() []layout.Widget {
	m := u.m
	l := m.Lang
	r := &m.Remote
	items := []layout.Widget{
		func(gtx C) D {
			return u.card(gtx, "lock", l.T("remote.connect"), nil, func(gtx C) D {
				blocks := []layout.Widget{
					func(gtx C) D {
						return layout.Flex{}.Layout(gtx,
							layout.Flexed(1, func(gtx C) D { return u.field(gtx, "remote-host", &r.Host, l.T("remote.host"), false) }),
							layout.Rigid(layout.Spacer{Width: unit.Dp(12)}.Layout),
							layout.Flexed(1, func(gtx C) D {
								return u.field(gtx, "remote-password", &r.Password, l.T("remote.password"), true)
							}))
					},
					func(gtx C) D { return u.caption(gtx, l.T("done.login.existing"), colorMuted) },
				}
				if r.Mode == "update" {
					blocks = append(blocks, func(gtx C) D {
						return layout.Flex{Alignment: layout.End}.Layout(gtx,
							layout.Flexed(1, func(gtx C) D { return u.field(gtx, "remote-ext", &r.ExtPath, l.T("remote.extensions"), false) }),
							layout.Rigid(func(gtx C) D { return u.browse(gtx, "remote-ext", &r.ExtPath, pickOpen, "*.zip") }),
							layout.Rigid(layout.Spacer{Width: unit.Dp(8)}.Layout),
							layout.Rigid(func(gtx C) D { return u.button(gtx, "remote-ext-add", l.T("remote.ext.add"), secondary) }))
					})
					for _, path := range r.Extensions {
						blocks = append(blocks, func(gtx C) D { return u.body(gtx, "•  "+path) })
					}
					if len(r.Extensions) > 0 {
						blocks = append(blocks, func(gtx C) D { return u.button(gtx, "remote-ext-clear", l.T("remote.ext.clear"), secondary) })
					}
				}
				blocks = append(blocks, func(gtx C) D { return u.button(gtx, "remote-connect", l.T("remote.connect"), primary) })
				return column(gtx, 12, blocks...)
			})
		},
	}
	switch r.Phase {
	case "reading":
		items = append(items, func(gtx C) D { return u.alert(gtx, "info", l.T("remote.reading")) })
	case "running":
		items = append(items, func(gtx C) D { return u.alert(gtx, "info", l.T("remote.running")) })
	case "done":
		items = append(items, func(gtx C) D { return u.alert(gtx, "success", r.Message) })
	case "declined":
		items = append(items, func(gtx C) D { return u.alert(gtx, "info", r.Message) })
	case "failed":
		items = append(items, func(gtx C) D { return u.alert(gtx, "error", r.Message) })
	}
	if len(r.Lines) > 0 {
		items = append(items, func(gtx C) D {
			return u.card(gtx, "log", l.T("progress.log"), nil, func(gtx C) D {
				var blocks []layout.Widget
				for _, line := range r.Lines {
					blocks = append(blocks, func(gtx C) D { return u.caption(gtx, line, colorText) })
				}
				return column(gtx, 4, blocks...)
			})
		})
	}
	return items
}

// records

func (u *window) recordsPage() []layout.Widget {
	m := u.m
	l := m.Lang
	refresh := func(gtx C) D { return u.button(gtx, "records-refresh", l.T("records.refresh"), secondary) }
	items := []layout.Widget{
		func(gtx C) D {
			return u.card(gtx, "records", l.T("records.summary", len(m.Entries), gui.ByteSize(m.TotalBytes())), refresh, func(gtx C) D {
				return column(gtx, 10,
					func(gtx C) D { return u.caption(gtx, l.T("records.intro"), colorMuted) },
					func(gtx C) D {
						return layout.Flex{Alignment: layout.End}.Layout(gtx,
							layout.Flexed(1, func(gtx C) D { return u.field(gtx, "import", &m.ImportPath, l.T("records.import.path"), false) }),
							layout.Rigid(func(gtx C) D { return u.browse(gtx, "import", &m.ImportPath, pickFolder, "") }),
							layout.Rigid(layout.Spacer{Width: unit.Dp(8)}.Layout),
							layout.Rigid(func(gtx C) D { return u.button(gtx, "records-import", l.T("records.import"), secondary) }))
					},
					func(gtx C) D { return u.caption(gtx, l.T("records.import.hint"), colorMuted) })
			})
		},
	}
	if m.EntriesLoaded && len(m.Entries) == 0 {
		items = append(items, func(gtx C) D { return u.alert(gtx, "info", l.T("records.none")) })
	}
	for _, e := range m.Entries {
		items = append(items, func(gtx C) D { return u.entry(gtx, e) })
	}
	return items
}

func (u *window) entry(gtx C, e gui.RecordEntry) D {
	m := u.m
	l := m.Lang
	r := e.Record
	state := m.StatusLabel(r.Status)
	if e.Running {
		state = l.T("records.inuse")
	}
	version := r.Package.ReleaseVersion
	if version == "" {
		version = r.Package.Name
	}
	model := r.Device.Model
	if model == "" {
		model = l.ProductModels(r.Package.Profile)
	}
	id := r.ID
	badge := func(gtx C) D { return u.label(gtx, 13, state, colorAccent, font.SemiBold) }
	return u.card(gtx, "device", model, badge, func(gtx C) D {
		return column(gtx, 6,
			func(gtx C) D {
				when := time.Unix(int64(r.Updated), 0).Format("2006-01-02 15:04")
				return u.caption(gtx, m.MethodLabel(r.Choices.Method)+" · "+when+" · "+version, colorMuted)
			},
			func(gtx C) D { return u.caption(gtx, l.T("records.files", gui.ByteSize(e.Bytes), e.Files), colorMuted) },
			func(gtx C) D {
				return u.caption(gtx, l.T("records.details", r.ID, r.Device.Serial, l.ProductModels(r.Package.Profile),
					r.Package.Kernel), colorMuted)
			},
			func(gtx C) D {
				return row(gtx,
					func(gtx C) D { return u.button(gtx, "export:"+id, l.T("records.export"), secondary) },
					func(gtx C) D { return u.button(gtx, "delete:"+id, l.T("records.delete"), secondary) },
					func(gtx C) D { return u.button(gtx, "diagnostics:"+id, l.T("records.diagnostics"), secondary) })
			},
		)
	})
}

// dialogs

func (u *window) dialogItems(gtx C) []layout.Widget {
	m := u.m
	l := m.Lang
	text := func(t string) layout.Widget { return func(gtx C) D { return u.body(gtx, t) } }
	head := func(icon, t string) layout.Widget {
		return func(gtx C) D { return u.cardTitle(gtx, icon, t, nil) }
	}
	buttons := func(actions ...[3]string) layout.Widget {
		return func(gtx C) D {
			var ws []layout.Widget
			for _, a := range actions {
				style := secondary
				switch a[2] {
				case "primary":
					style = primary
				case "danger":
					style = danger
				}
				ws = append(ws, func(gtx C) D { return u.button(gtx, a[0], a[1], style) })
			}
			return layout.Flex{Spacing: layout.SpaceStart}.Layout(gtx, layout.Rigid(func(gtx C) D { return row(gtx, ws...) }))
		}
	}
	switch m.Dialog() {
	case "close-operation":
		items := []layout.Widget{head("warning", l.T("close.title")), text(l.T("close.desc"))}
		if m.Tx != nil && m.Tx.Unsafe {
			items = append(items, func(gtx C) D { return u.alert(gtx, "warning", l.T("progress.unsafe")) })
		}
		return append(items, buttons([3]string{"close-keep", l.T("close.keep"), ""}, [3]string{"close-safe", l.T("close.safe"), "danger"}))
	case "close-remote":
		return []layout.Widget{head("warning", l.T("close.title")), text(l.T("close.remote.desc")),
			buttons([3]string{"close-keep", l.T("close.keep"), ""}, [3]string{"close-remote", l.T("close.remote.close"), "danger"})}
	case "model":
		w := m.ModelPrompt.Warning
		desc := ""
		if w != nil {
			board := ""
			if w.ExpectedBoard != nil {
				board = *w.ExpectedBoard
			}
			models := strings.Join(w.ExpectedModels, ", ")
			if board != "" {
				models += ", " + board
			}
			desc = l.T("model.desc", w.ActualModel, w.ActualBoard, w.ActualPlatform, w.ExpectedProfile, models)
		}
		u.focus(gtx, "model-typed")
		return []layout.Widget{head("warning", l.T("model.title")), text(desc + " ••••" + m.ModelPrompt.SerialHint),
			func(gtx C) D { return u.alert(gtx, "error", l.T("model.risk")) },
			func(gtx C) D { return u.field(gtx, "model-typed", &m.ModelTyped, l.T("model.typed"), false) },
			buttons([3]string{"model-cancel", l.T("model.cancel"), ""}, [3]string{"model-accept", l.T("model.continue"), "danger"})}
	case "systems", "migrate":
		// a removal's question (INSTALLER-MIGRATION 7.6): the third-party container, then every system
		kind := m.Dialog()
		u.focus(gtx, "question-typed")
		items := []layout.Widget{head("warning", l.T(kind+".title")), text(l.T(kind + ".desc"))}
		if where := m.Question.Container; kind == "migrate" && where != nil {
			place := l.T("migrate.region")
			switch where.Kind {
			case "partition":
				place = l.T("migrate.part", where.Name)
			case "tf":
				place = l.T("migrate.tf", where.Name)
			}
			items = append(items, text(l.T("migrate.where", place, where.Label, where.Offset, m.GiB(where.Bytes))))
		}
		for _, s := range m.Question.Systems {
			items = append(items, text(strings.TrimSpace(s.Directory+"  "+s.Name+" "+s.Version)))
		}
		return append(items,
			func(gtx C) D { return u.field(gtx, "question-typed", &m.QuestionTyped, l.T(kind+".typed"), false) },
			buttons([3]string{"question-cancel", l.T(kind + ".cancel"), ""}, [3]string{"question-accept", l.T(kind + ".continue"), "danger"}))
	case "card":
		// a root on the TF card (G9c-3): kept as it is, or erased (confirmed with ERASE on the plan)
		items := []layout.Widget{head("info", l.T("card.title"))}
		if where := m.Question.Container; where != nil {
			items = append(items, text(l.T("card.desc", where.Name, m.GiB(where.Bytes))))
		}
		for _, s := range m.Question.Systems {
			items = append(items, text(strings.TrimSpace(s.Directory+"  "+s.Name+" "+s.Version)))
		}
		return append(items, text(l.T("card.erase.note")),
			buttons([3]string{"question-cancel", l.T("card.cancel"), ""}, [3]string{"card-keep", l.T("card.keep"), "primary"},
				[3]string{"card-erase", l.T("card.erase"), "danger"}))
	case "decision":
		kind := "online"
		if m.DecisionKind() == "expand_reset" {
			kind = "expand"
		}
		u.focus(gtx, "decision-typed")
		return []layout.Widget{head("warning", l.T("decision."+kind+".title")), text(l.T("decision." + kind + ".desc")),
			func(gtx C) D { return u.alert(gtx, "warning", m.Offer().Reason) },
			func(gtx C) D { return u.field(gtx, "decision-typed", &m.DecisionTyped, l.T("decision.typed"), false) },
			buttons([3]string{"decision-later", l.T("decision." + kind + ".later"), ""},
				[3]string{"decision-accept", l.T("decision." + kind + ".accept"), "danger"})}
	case "delete":
		return []layout.Widget{head("warning", l.T("records.delete.title")), text(l.T("records.delete.desc", gui.ByteSize(m.Deleting.Bytes))),
			func(gtx C) D { return u.check(gtx, "delete-check", &m.DeleteChecked, l.T("records.delete.check")) },
			buttons([3]string{"delete-cancel", l.T("cancel"), ""}, [3]string{"delete-confirm", l.T("records.delete.confirm"), "danger"})}
	case "export":
		return []layout.Widget{head("records", l.T("records.export")),
			func(gtx C) D {
				return layout.Flex{Alignment: layout.End}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.field(gtx, "export-path", &m.ExportPath, l.T("records.export.path"), false) }),
					layout.Rigid(func(gtx C) D { return u.browse(gtx, "export-path", &m.ExportPath, pickSave, "*.zip") }))
			},
			buttons([3]string{"export-cancel", l.T("cancel"), ""}, [3]string{"export-confirm", l.T("records.export"), "primary"})}
	case "remote-key":
		r := &m.Remote
		return []layout.Widget{head("lock", l.T("remote.key.title")), text(l.T("remote.key.desc", r.Host, r.Key.Type, gui.HostKeyCommand(r.Key.Type))),
			func(gtx C) D {
				return u.box(gtx, colorBg, colorBorder, 12, func(gtx C) D {
					return column(gtx, 4,
						func(gtx C) D { return u.label(gtx, 15, r.Key.OpenSSH, colorText, font.SemiBold) },
						func(gtx C) D { return u.caption(gtx, r.Key.Fingerprint, colorMuted) })
				})
			},
			func(gtx C) D {
				return u.local(gtx, "copy-key", l.T("copy"), true, func() { m.Clipboard = r.Key.OpenSSH; m.Say("success", "copied") })
			},
			buttons([3]string{"remote-reject", l.T("remote.key.reject"), ""}, [3]string{"remote-trust", l.T("remote.key.trust"), "primary"})}
	case "remote-confirm":
		items := []layout.Widget{head("warning", l.T("remote.confirm.title"))}
		for _, line := range m.Remote.Lines {
			items = append(items, func(gtx C) D { return u.caption(gtx, line, colorText) })
		}
		u.focus(gtx, "remote-typed")
		return append(items,
			func(gtx C) D {
				return u.field(gtx, "remote-typed", &m.Remote.Typed, l.T("remote.confirm.typed"), false)
			},
			buttons([3]string{"remote-cancel", l.T("cancel"), ""}, [3]string{"remote-start", l.T("remote.confirm.start"), "danger"}))
	case "remote-password":
		u.focus(gtx, "remote-password-again")
		return []layout.Widget{head("lock", l.T("remote.password.again")),
			func(gtx C) D {
				return u.field(gtx, "remote-password-again", &m.Remote.Password, l.T("remote.password"), true)
			},
			buttons([3]string{"remote-password", l.T("remote.password.send"), "primary"})}
	}
	return nil
}
