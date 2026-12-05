//go:build windows || cgo

package window

import (
	"fmt"
	"strings"
	"time"

	"gioui.org/font"
	"gioui.org/layout"
	"gioui.org/unit"
	"gioui.org/widget/material"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
)

// The pages: each is a list of blocks (pageItems) and the footer's buttons.

func (u *window) pageItems() []layout.Widget {
	m := u.m
	title := func(gtx C) D { return u.heading(gtx, m.Title()) }
	switch m.Screen {
	case gui.ScreenOptions:
		return u.optionsPage(title)
	case gui.ScreenPlan:
		return u.planPage(title)
	case gui.ScreenProgress:
		return u.progressPage(title)
	case gui.ScreenResume:
		return u.resumePage(title)
	case gui.ScreenRemote:
		return u.remotePage(title)
	case gui.ScreenRecords:
		return u.recordsPage(title)
	}
	return u.homePage(title)
}

func (u *window) footerButtons() []layout.FlexChild {
	m := u.m
	l := m.Lang
	var children []layout.FlexChild
	add := func(action, label string, style int) {
		if len(children) > 0 {
			children = append(children, layout.Rigid(layout.Spacer{Width: unit.Dp(10)}.Layout))
		}
		children = append(children, layout.Rigid(func(gtx C) D { return u.button(gtx, action, label, style) }))
	}
	switch m.Screen {
	case gui.ScreenOptions:
		add("back", l.T("back"), secondary)
		label := l.T("options.plan")
		if m.Method == "uninstall" {
			label = l.T("options.plan.uninstall")
		}
		add("plan", label, primary)
	case gui.ScreenPlan:
		add("back", l.T("back"), secondary)
		style, label := primary, l.T("plan.start")
		if m.Word == "ERASE" || (m.Tx != nil && m.Tx.Choices.Method == "uninstall") {
			style = danger
		}
		if m.Tx != nil && m.Tx.Choices.Method == "uninstall" {
			label = l.T("plan.start.uninstall")
		}
		add("start", label, style)
	case gui.ScreenProgress:
		if m.Can("home") {
			add("home", l.T("home"), secondary)
		}
		if m.Can("decision-reopen") {
			add("decision-reopen", l.T("decision.reopen"), secondary)
		}
		if m.OperationActive() {
			add("pause", l.T("progress.pause"), secondary)
		} else if m.Tx != nil && m.Tx.Status != "completed" && m.Offer() == nil {
			add("retry", l.T("progress.retry"), primary)
		}
	case gui.ScreenResume, gui.ScreenRemote, gui.ScreenRecords:
		add("home", l.T("home"), secondary)
	}
	return children
}

// home

func (u *window) homePage(title layout.Widget) []layout.Widget {
	m := u.m
	l := m.Lang
	items := []layout.Widget{
		func(gtx C) D {
			return column(gtx, 4, title, func(gtx C) D { return u.caption(gtx, l.T("home.intro"), colorMuted) })
		},
		u.packageCard,
		u.devicesCard,
		u.unfinishedCard,
	}
	for _, p := range gui.Purposes {
		items = append(items, func(gtx C) D { return u.purpose(gtx, p) })
	}
	return items
}

func (u *window) purpose(gtx C, p string) D {
	m := u.m
	action := "purpose:" + p
	c := u.click(action)
	if c.Clicked(gtx) {
		m.Act(action)
	}
	if !m.Can(action) {
		gtx = gtx.Disabled()
	}
	return c.Layout(gtx, func(gtx C) D {
		border := colorBorder
		if c.Hovered() && gtx.Enabled() {
			border = colorAccent
		}
		return u.box(gtx, colorCard, border, func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			return column(gtx, 3,
				func(gtx C) D { return u.subheading(gtx, m.Lang.T("purpose."+p)) },
				func(gtx C) D { return u.caption(gtx, m.Lang.T("purpose."+p+".desc"), colorMuted) })
		})
	})
}

func (u *window) packageCard(gtx C) D {
	m := u.m
	l := m.Lang
	info := m.Info
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		kind := l.T("package.extracted")
		if info.Bundle {
			kind = l.T("package.bundle")
		}
		blocks := []layout.Widget{
			func(gtx C) D { return u.subheading(gtx, l.T("package.title")) },
			func(gtx C) D { return u.caption(gtx, kind+" · "+info.Path, colorMuted) },
		}
		if info.Version != "" {
			blocks = append(blocks, func(gtx C) D { return u.body(gtx, l.T("package.version", info.Version)) })
		}
		if len(info.Products) > 0 {
			blocks = append(blocks, func(gtx C) D { return u.body(gtx, l.T("package.products", strings.Join(info.Products, ", "))) })
		}
		switch {
		case info.Err != "":
			blocks = append(blocks, func(gtx C) D { return u.alert(gtx, "error", info.Err) })
		case info.Signer != "":
			blocks = append(blocks, func(gtx C) D { return u.label(gtx, 14, l.T("package.signed", info.Signer), colorSuccess, font.Medium) })
		case info.Path != "":
			blocks = append(blocks, func(gtx C) D { return u.alert(gtx, "warning", l.T("package.unsigned")) })
		}
		return column(gtx, 6, blocks...)
	})
}

func maskSerial(serial string, wireless bool) string {
	if wireless || len(serial) <= 4 {
		return serial
	}
	return "••••" + serial[len(serial)-4:]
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
			return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
				layout.Flexed(1, func(gtx C) D {
					return u.body(gtx, fmt.Sprintf("%s · %s · %s · %s", name, maskSerial(d.Serial, d.Wireless), state, kind))
				}),
				layout.Rigid(func(gtx C) D {
					if d.Serial == m.Serial {
						return u.label(gtx, 14, l.T("devices.selected"), colorSuccess, font.Medium)
					}
					return u.button(gtx, "select:"+d.Serial, l.T("devices.select"), secondary)
				}),
			)
		})
	}
	return column(gtx, 6, rows...)
}

func (u *window) wirelessControls(gtx C, disconnect bool) D {
	m := u.m
	l := m.Lang
	return column(gtx, 6,
		func(gtx C) D { return u.label(gtx, 14, l.T("wireless.title"), colorText, font.Medium) },
		func(gtx C) D {
			return layout.Flex{Alignment: layout.End}.Layout(gtx,
				layout.Flexed(1, func(gtx C) D { return u.field(gtx, "address", &m.Address, l.T("wireless.address"), false) }),
				layout.Rigid(layout.Spacer{Width: unit.Dp(8)}.Layout),
				layout.Rigid(func(gtx C) D { return u.button(gtx, "connect", l.T("wireless.connect"), secondary) }),
				layout.Rigid(func(gtx C) D {
					if !disconnect {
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
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		return column(gtx, 10,
			func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.subheading(gtx, l.T("devices.title")) }),
					layout.Rigid(func(gtx C) D { return u.button(gtx, "refresh", l.T("devices.refresh"), secondary) }))
			},
			u.deviceRows,
			func(gtx C) D { return u.wirelessControls(gtx, m.Screen == gui.ScreenHome) },
		)
	})
}

func (u *window) unfinishedCard(gtx C) D {
	m := u.m
	l := m.Lang
	pending := m.Unfinished()
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		blocks := []layout.Widget{func(gtx C) D { return u.subheading(gtx, l.T("unfinished.title")) }}
		if len(pending) == 0 {
			blocks = append(blocks, func(gtx C) D { return u.caption(gtx, l.T("unfinished.none"), colorMuted) })
		}
		for _, r := range pending {
			blocks = append(blocks, func(gtx C) D { return u.recordRow(gtx, r, "continue:"+r.ID, l.T("unfinished.continue")) })
		}
		return column(gtx, 8, blocks...)
	})
}

func (u *window) recordRow(gtx C, r *gui.Snapshot, action, label string) D {
	m := u.m
	when := time.Unix(int64(r.Updated), 0).Format("2006-01-02 15:04")
	return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
		layout.Flexed(1, func(gtx C) D {
			return column(gtx, 2,
				func(gtx C) D { return u.body(gtx, m.RecordLine(r)) },
				func(gtx C) D { return u.caption(gtx, when+" · "+r.Short()+" · "+r.Device.Serial, colorMuted) })
		}),
		layout.Rigid(func(gtx C) D { return u.button(gtx, action, label, primary) }),
	)
}

// options

func (u *window) optionsPage(title layout.Widget) []layout.Widget {
	m := u.m
	l := m.Lang
	items := []layout.Widget{
		func(gtx C) D {
			return column(gtx, 4, title, func(gtx C) D { return u.caption(gtx, l.T("purpose."+m.Mode+".desc"), colorMuted) })
		},
		u.devicesCard,
	}
	if m.Package != nil {
		items = append(items, func(gtx C) D {
			return u.packageLine(gtx, m.Package.Profile, m.Package.ReleaseVersion, m.Package.Signer)
		})
	}
	if m.Mode == "other" {
		items = append(items, u.methodCard)
	}
	if m.SizeOffered() || m.FormatOffered() || m.Method == "boot" {
		items = append(items, func(gtx C) D {
			return u.card(gtx, func(gtx C) D {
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
				return column(gtx, 10, blocks...)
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
	line := l.T("package.selected", profile, version)
	return column(gtx, 4,
		func(gtx C) D { return u.body(gtx, line) },
		func(gtx C) D {
			if signer != "" {
				return u.label(gtx, 14, l.T("package.signed", signer), colorSuccess, font.Medium)
			}
			return u.alert(gtx, "warning", l.T("package.unsigned"))
		})
}

func (u *window) methodCard(gtx C) D {
	m := u.m
	l := m.Lang
	e := u.enum("method")
	e.Value = m.Method
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		blocks := []layout.Widget{func(gtx C) D { return u.subheading(gtx, l.T("method.title")) }}
		for _, method := range gui.OtherMethods {
			blocks = append(blocks, func(gtx C) D {
				g := gtx
				if !m.Can("method:" + method) {
					g = gtx.Disabled()
				}
				return column(g, 2,
					func(gtx C) D {
						r := material.RadioButton(u.th, e, method, l.T("method."+method))
						r.TextSize = unit.Sp(14)
						return r.Layout(gtx)
					},
					func(gtx C) D {
						return layout.Inset{Left: unit.Dp(32)}.Layout(gtx, func(gtx C) D {
							return u.caption(gtx, l.T("method."+method+".desc"), colorMuted)
						})
					})
			})
		}
		d := column(gtx, 8, blocks...)
		if e.Value != m.Method {
			m.Act("method:" + e.Value)
		}
		return d
	})
}

func (u *window) settingsCard(gtx C) D {
	m := u.m
	l := m.Lang
	return u.card(gtx, func(gtx C) D {
		return column(gtx, 10,
			func(gtx C) D { return u.subheading(gtx, l.T("settings.title")) },
			func(gtx C) D { return u.field(gtx, "ssid", &m.SSID, l.T("settings.ssid"), false) },
			func(gtx C) D { return u.field(gtx, "key", &m.Key, l.T("settings.key"), false) },
			func(gtx C) D { return u.field(gtx, "apn", &m.APN, l.T("settings.apn"), false) },
		)
	})
}

func (u *window) extensionsCard(gtx C) D {
	m := u.m
	l := m.Lang
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		blocks := []layout.Widget{
			func(gtx C) D { return u.subheading(gtx, l.T("ext.title")) },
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
		return column(gtx, 8, blocks...)
	})
}

func (u *window) extensionGroup(gtx C, group string, members []service.Imported) D {
	m := u.m
	l := m.Lang
	var blocks []layout.Widget
	if group != "" {
		blocks = append(blocks, func(gtx C) D {
			return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
				layout.Flexed(1, func(gtx C) D { return u.label(gtx, 14, l.T("ext.group", group), colorText, font.Medium) }),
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
			d := column(gtx, 2,
				func(gtx C) D { return u.check(gtx, "ext:"+id, &selected, id+" — "+i.Label()) },
				func(gtx C) D {
					return layout.Inset{Left: unit.Dp(32)}.Layout(gtx, func(gtx C) D { return u.caption(gtx, origin, colorMuted) })
				})
			if selected != was {
				m.Act("ext:" + id)
			}
			return d
		})
	}
	return column(gtx, 6, blocks...)
}

// plan

func (u *window) planPage(title layout.Widget) []layout.Widget {
	m := u.m
	l := m.Lang
	s := m.Tx
	if s == nil {
		return nil
	}
	items := []layout.Widget{title}
	if m.Device != nil {
		items = append(items, func(gtx C) D {
			return u.body(gtx, l.T("plan.device", m.Device.Model, m.Device.Profile, m.Device.Slot))
		})
	} else {
		items = append(items, func(gtx C) D { return u.body(gtx, s.Device.Model+" · "+s.Device.Serial) })
	}
	version := s.Package.ReleaseVersion
	if version == "" {
		version = s.Package.Name
	}
	items = append(items, func(gtx C) D { return u.packageLine(gtx, s.Package.Profile, version, s.Package.Signer) })
	items = append(items, func(gtx C) D {
		return u.card(gtx, func(gtx C) D {
			gtx.Constraints.Min.X = gtx.Constraints.Max.X
			var blocks []layout.Widget
			for _, line := range m.Lines {
				blocks = append(blocks, func(gtx C) D { return u.body(gtx, "•  "+line) })
			}
			return column(gtx, 8, blocks...)
		})
	})
	if s.ModelOverride != nil {
		items = append(items, func(gtx C) D { return u.alert(gtx, "error", l.T("plan.model")) })
	}
	if m.Word == "ERASE" {
		items = append(items, func(gtx C) D { return u.alert(gtx, "error", strings.Join(m.Lines[:min(2, len(m.Lines))], "\n")) })
	}
	items = append(items, func(gtx C) D {
		return u.card(gtx, func(gtx C) D {
			return u.field(gtx, "typed", &m.Typed, l.T("plan.confirm", m.Word), false)
		})
	})
	return items
}

// progress

func (u *window) progressPage(title layout.Widget) []layout.Widget {
	m := u.m
	l := m.Lang
	s := m.Tx
	if s == nil {
		return nil
	}
	items := []layout.Widget{func(gtx C) D {
		return column(gtx, 4,
			func(gtx C) D { return u.caption(gtx, l.T("progress.eyebrow", s.Device.Model), colorMuted) },
			title,
			func(gtx C) D {
				return u.caption(gtx, m.StatusLabel(s.Status)+" · "+l.T("progress.elapsed", m.Elapsed(time.Now())), colorMuted)
			})
	}, u.steps}
	if s.Status == "completed" {
		items = append(items, u.result)
	} else {
		items = append(items, u.activity)
		if help := m.WaitingHelp(); help != "" {
			items = append(items, func(gtx C) D { return u.alert(gtx, "info", help) })
		}
		if m.WaitingForAndroid() {
			items = append(items, func(gtx C) D {
				return u.card(gtx, func(gtx C) D {
					return column(gtx, 6,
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
				return column(gtx, 6,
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
	items = append(items, u.logPanel)
	return items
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

func (u *window) steps(gtx C) D {
	m := u.m
	current := gui.Phase(m.Tx.Stage)
	if m.Tx.Status == "completed" {
		current = 5
	}
	names := m.Steps()
	var children []layout.FlexChild
	for i, name := range names {
		children = append(children, layout.Flexed(1, func(gtx C) D {
			c, weight := colorMuted, font.Normal
			switch {
			case i < current:
				c = colorSuccess
			case i == current:
				c, weight = colorAccent, font.SemiBold
			}
			mark := fmt.Sprintf("%d", i+1)
			if i < current {
				mark = "✓"
			}
			return layout.Inset{Right: unit.Dp(6)}.Layout(gtx, func(gtx C) D {
				return u.label(gtx, 13, mark+"  "+name, c, weight)
			})
		}))
	}
	return u.card(gtx, func(gtx C) D { return layout.Flex{}.Layout(gtx, children...) })
}

func (u *window) activity(gtx C) D {
	m := u.m
	l := m.Lang
	s := m.Tx
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		blocks := []layout.Widget{
			func(gtx C) D {
				tool := s.Package.ReleaseVersion
				if tool == "" {
					tool = s.Package.Name
				}
				if s.Details.Tool != "" {
					tool += " · " + s.Details.Tool
				}
				return u.caption(gtx, tool, colorMuted)
			},
			func(gtx C) D {
				return u.caption(gtx, l.T("progress.phase", min(5, gui.Phase(s.Stage)+1), m.StatusLabel(s.Status)), colorMuted)
			},
		}
		if t := m.Transfer; t != nil && s.Status == "running" && t.Total > 0 {
			blocks = append(blocks,
				func(gtx C) D {
					return u.body(gtx, fmt.Sprintf("%s  %d%%", t.Name, t.Bytes*100/t.Total))
				},
				func(gtx C) D { return material.ProgressBar(u.th, float32(t.Bytes)/float32(t.Total)).Layout(gtx) },
				func(gtx C) D { return u.caption(gtx, m.TransferLine(), colorMuted) })
		} else if s.Status == "running" {
			blocks = append(blocks, func(gtx C) D {
				return row(gtx,
					func(gtx C) D {
						gtx.Constraints.Max.X, gtx.Constraints.Max.Y = gtx.Dp(20), gtx.Dp(20)
						return material.Loader(u.th).Layout(gtx)
					},
					func(gtx C) D { return u.caption(gtx, l.T("progress.working"), colorMuted) })
			})
		}
		return column(gtx, 8, blocks...)
	})
}

func (u *window) verification(gtx C) D {
	m := u.m
	l := m.Lang
	s := m.Tx
	return u.card(gtx, func(gtx C) D {
		blocks := []layout.Widget{
			func(gtx C) D {
				return layout.Flex{}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.field(gtx, "verify-host", &m.VerifyHost, l.T("progress.verify.host"), false) }),
					layout.Rigid(layout.Spacer{Width: unit.Dp(10)}.Layout),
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
		return column(gtx, 10, blocks...)
	})
}

func (u *window) result(gtx C) D {
	m := u.m
	l := m.Lang
	s := m.Tx
	r := s.Result
	method := s.Choices.Method
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		var blocks []layout.Widget
		fact := func(name, value string) {
			blocks = append(blocks, func(gtx C) D {
				return layout.Flex{}.Layout(gtx,
					layout.Rigid(func(gtx C) D {
						gtx.Constraints.Min.X = gtx.Dp(220)
						return u.caption(gtx, name, colorMuted)
					}),
					layout.Flexed(1, func(gtx C) D { return u.label(gtx, 14, value, colorText, font.Medium) }))
			})
		}
		if r != nil {
			if method == "uninstall" || method == "expand" {
				fact(l.T("done.android"), m.GiB(r.FilesystemBytes))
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
				fact(l.T("done.password"), m.Revealed)
				blocks = append(blocks, func(gtx C) D {
					return u.local(gtx, "copy-password", l.T("copy"), true, func() {
						m.Clipboard = m.Revealed
						m.Say("success", "copied")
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
		switch method {
		case "uninstall":
			next = l.T("done.next.uninstall")
		case "expand":
			next = l.T("done.next.expand")
		}
		blocks = append(blocks,
			func(gtx C) D { return u.subheading(gtx, l.T("done.next")) },
			func(gtx C) D { return u.body(gtx, next) })
		if method != "uninstall" && method != "expand" {
			login := l.T("done.login.default")
			if method == "boot" {
				login = l.T("done.login.existing")
			}
			blocks = append(blocks, func(gtx C) D { return u.caption(gtx, login, colorMuted) })
		}
		return column(gtx, 8, blocks...)
	})
}

func (u *window) logPanel(gtx C) D {
	m := u.m
	l := m.Lang
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		lines := m.Log
		return column(gtx, 6,
			func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.subheading(gtx, l.T("progress.log")) }),
					layout.Rigid(func(gtx C) D {
						return u.local(gtx, "copy-log", l.T("copy"), len(lines) > 0, func() {
							m.Clipboard = strings.Join(lines, "\n")
							m.Say("success", "copied")
						})
					}))
			},
			func(gtx C) D {
				if len(lines) == 0 {
					return u.caption(gtx, l.T("progress.log.empty"), colorMuted)
				}
				gtx.Constraints.Max.Y = gtx.Dp(260)
				list := material.List(u.th, &u.log)
				return list.Layout(gtx, len(lines), func(gtx C, i int) D {
					return u.caption(gtx, lines[len(lines)-1-i], colorText)
				})
			})
	})
}

// resume

func (u *window) resumePage(title layout.Widget) []layout.Widget {
	m := u.m
	l := m.Lang
	items := []layout.Widget{func(gtx C) D {
		return column(gtx, 4, title, func(gtx C) D { return u.caption(gtx, l.T("resume.intro"), colorMuted) })
	}}
	records := m.Resumable()
	maintenance := false
	for _, r := range records {
		maintenance = maintenance || r.Choices.Method == "uninstall" || r.Choices.Method == "expand"
	}
	if maintenance {
		items = append(items, u.reconnectCard)
	}
	items = append(items, func(gtx C) D {
		return u.card(gtx, func(gtx C) D { return u.field(gtx, "resume-password", &m.ResumePassword, l.T("resume.password"), true) })
	})
	if len(records) == 0 {
		items = append(items, func(gtx C) D { return u.caption(gtx, l.T("resume.none"), colorMuted) })
	}
	for _, r := range records {
		items = append(items, func(gtx C) D {
			label := l.T("resume.continue")
			if kind, _ := r.PendingOffer(); kind != "" {
				label = l.T("resume.decision")
			}
			return u.card(gtx, func(gtx C) D { return u.recordRow(gtx, r, "continue:"+r.ID, label) })
		})
	}
	return items
}

func (u *window) reconnectCard(gtx C) D {
	m := u.m
	l := m.Lang
	e := u.enum("reconnect")
	e.Value = m.ReconnectSerial
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
		blocks := []layout.Widget{
			func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.subheading(gtx, l.T("resume.reconnect")) }),
					layout.Rigid(func(gtx C) D { return u.button(gtx, "refresh", l.T("devices.refresh"), secondary) }))
			},
			func(gtx C) D { return u.caption(gtx, l.T("resume.reconnect.help"), colorMuted) },
			func(gtx C) D { return material.RadioButton(u.th, e, "", l.T("resume.keep")).Layout(gtx) },
		}
		for _, d := range m.Devices {
			blocks = append(blocks, func(gtx C) D {
				return material.RadioButton(u.th, e, d.Serial, d.Label+" · "+d.Serial+" · "+d.State).Layout(gtx)
			})
		}
		blocks = append(blocks, func(gtx C) D { return u.wirelessControls(gtx, false) })
		d := column(gtx, 6, blocks...)
		m.ReconnectSerial = e.Value
		return d
	})
}

// remote

func (u *window) remotePage(title layout.Widget) []layout.Widget {
	m := u.m
	l := m.Lang
	r := &m.Remote
	items := []layout.Widget{
		func(gtx C) D {
			return column(gtx, 4, title, func(gtx C) D { return u.caption(gtx, l.T("remote.intro"), colorMuted) })
		},
		func(gtx C) D {
			return u.card(gtx, func(gtx C) D {
				blocks := []layout.Widget{
					func(gtx C) D {
						return layout.Flex{}.Layout(gtx,
							layout.Flexed(1, func(gtx C) D { return u.field(gtx, "remote-host", &r.Host, l.T("remote.host"), false) }),
							layout.Rigid(layout.Spacer{Width: unit.Dp(10)}.Layout),
							layout.Flexed(1, func(gtx C) D {
								return u.field(gtx, "remote-password", &r.Password, l.T("remote.password"), true)
							}))
					},
					func(gtx C) D { return u.caption(gtx, l.T("done.login.existing"), colorMuted) },
				}
				if r.Mode == "update" {
					blocks = append(blocks,
						func(gtx C) D {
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
				return column(gtx, 10, blocks...)
			})
		},
	}
	switch r.Phase {
	case "reading":
		items = append(items, func(gtx C) D { return u.caption(gtx, l.T("remote.reading"), colorMuted) })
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
			return u.card(gtx, func(gtx C) D {
				gtx.Constraints.Min.X = gtx.Constraints.Max.X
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

func (u *window) recordsPage(title layout.Widget) []layout.Widget {
	m := u.m
	l := m.Lang
	items := []layout.Widget{
		func(gtx C) D {
			return column(gtx, 4, title, func(gtx C) D { return u.caption(gtx, l.T("records.intro"), colorMuted) })
		},
		func(gtx C) D {
			return u.card(gtx, func(gtx C) D {
				return column(gtx, 8,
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
		func(gtx C) D {
			return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
				layout.Flexed(1, func(gtx C) D {
					return u.body(gtx, l.T("records.summary", len(m.Entries), gui.ByteSize(m.TotalBytes())))
				}),
				layout.Rigid(func(gtx C) D { return u.button(gtx, "records-refresh", l.T("records.refresh"), secondary) }))
		},
	}
	if m.EntriesLoaded && len(m.Entries) == 0 {
		items = append(items, func(gtx C) D { return u.caption(gtx, l.T("records.none"), colorMuted) })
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
	return u.card(gtx, func(gtx C) D {
		gtx.Constraints.Min.X = gtx.Constraints.Max.X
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
			model = r.Package.Profile
		}
		id := r.ID
		return column(gtx, 6,
			func(gtx C) D {
				return layout.Flex{Alignment: layout.Middle}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.subheading(gtx, model) }),
					layout.Rigid(func(gtx C) D { return u.label(gtx, 13, state, colorAccent, font.Medium) }))
			},
			func(gtx C) D {
				when := time.Unix(int64(r.Updated), 0).Format("2006-01-02 15:04")
				return u.caption(gtx, m.MethodLabel(r.Choices.Method)+" · "+when+" · "+version, colorMuted)
			},
			func(gtx C) D { return u.caption(gtx, l.T("records.files", gui.ByteSize(e.Bytes), e.Files), colorMuted) },
			func(gtx C) D {
				return u.caption(gtx, l.T("records.details", r.ID, r.Device.Serial, strings.ToUpper(r.Package.Adapter)+" · "+r.Package.Profile,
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
	head := func(t string) layout.Widget { return func(gtx C) D { return u.subheading(gtx, t) } }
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
		items := []layout.Widget{head(l.T("close.title")), text(l.T("close.desc"))}
		if m.Tx != nil && m.Tx.Unsafe {
			items = append(items, func(gtx C) D { return u.alert(gtx, "warning", l.T("progress.unsafe")) })
		}
		return append(items, buttons([3]string{"close-keep", l.T("close.keep"), ""}, [3]string{"close-safe", l.T("close.safe"), "danger"}))
	case "close-remote":
		return []layout.Widget{head(l.T("close.title")), text(l.T("close.remote.desc")),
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
		return []layout.Widget{head(l.T("model.title")), text(desc + " ••••" + m.ModelPrompt.SerialHint),
			func(gtx C) D { return u.alert(gtx, "error", l.T("model.risk")) },
			func(gtx C) D { return u.field(gtx, "model-typed", &m.ModelTyped, l.T("model.typed"), false) },
			buttons([3]string{"model-cancel", l.T("model.cancel"), ""}, [3]string{"model-accept", l.T("model.continue"), "danger"})}
	case "decision":
		kind := "online"
		if m.DecisionKind() == "expand_reset" {
			kind = "expand"
		}
		u.focus(gtx, "decision-typed")
		return []layout.Widget{head(l.T("decision." + kind + ".title")), text(l.T("decision." + kind + ".desc")),
			func(gtx C) D { return u.alert(gtx, "warning", m.Offer().Reason) },
			func(gtx C) D { return u.field(gtx, "decision-typed", &m.DecisionTyped, l.T("decision.typed"), false) },
			buttons([3]string{"decision-later", l.T("decision." + kind + ".later"), ""},
				[3]string{"decision-accept", l.T("decision." + kind + ".accept"), "danger"})}
	case "delete":
		return []layout.Widget{head(l.T("records.delete.title")), text(l.T("records.delete.desc", gui.ByteSize(m.Deleting.Bytes))),
			func(gtx C) D { return u.check(gtx, "delete-check", &m.DeleteChecked, l.T("records.delete.check")) },
			buttons([3]string{"delete-cancel", l.T("cancel"), ""}, [3]string{"delete-confirm", l.T("records.delete.confirm"), "danger"})}
	case "export":
		return []layout.Widget{head(l.T("records.export")),
			func(gtx C) D {
				return layout.Flex{Alignment: layout.End}.Layout(gtx,
					layout.Flexed(1, func(gtx C) D { return u.field(gtx, "export-path", &m.ExportPath, l.T("records.export.path"), false) }),
					layout.Rigid(func(gtx C) D { return u.browse(gtx, "export-path", &m.ExportPath, pickSave, "*.zip") }))
			},
			buttons([3]string{"export-cancel", l.T("cancel"), ""}, [3]string{"export-confirm", l.T("records.export"), "primary"})}
	case "remote-key":
		r := &m.Remote
		return []layout.Widget{head(l.T("remote.key.title")), text(l.T("remote.key.desc", r.Host, r.Key.Type)),
			func(gtx C) D { return u.label(gtx, 15, r.Key.OpenSSH, colorText, font.SemiBold) },
			func(gtx C) D { return u.caption(gtx, r.Key.Fingerprint, colorMuted) },
			func(gtx C) D {
				return u.local(gtx, "copy-key", l.T("copy"), true, func() { m.Clipboard = r.Key.OpenSSH; m.Say("success", "copied") })
			},
			buttons([3]string{"remote-reject", l.T("remote.key.reject"), ""}, [3]string{"remote-trust", l.T("remote.key.trust"), "primary"})}
	case "remote-confirm":
		items := []layout.Widget{head(l.T("remote.confirm.title"))}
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
		return []layout.Widget{head(l.T("remote.password.again")),
			func(gtx C) D {
				return u.field(gtx, "remote-password-again", &m.Remote.Password, l.T("remote.password"), true)
			},
			buttons([3]string{"remote-password", l.T("remote.password.send"), "primary"})}
	}
	return nil
}
