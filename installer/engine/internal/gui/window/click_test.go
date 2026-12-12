//go:build windows || cgo

package window

import (
	"image"
	"strings"
	"testing"

	"gioui.org/f32"
	"gioui.org/io/input"
	"gioui.org/io/pointer"
	"gioui.org/layout"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// The window's controls are clicked here as a mouse clicks them: the pointer moves onto the control, presses
// and releases, each in its own frame, the model pumped before every frame as the real window does. Controls
// are found in the last frame's semantic tree by the text they show.

func semanticText(n input.SemanticNode) string {
	var b strings.Builder
	b.WriteString(n.Desc.Label)
	b.WriteString(" ")
	for _, c := range n.Children {
		b.WriteString(semanticText(c))
	}
	return b.String()
}

// find is the smallest node of the last frame that shows TEXT; CLICKABLE asks for one that takes clicks.
func (s *screen) find(text string, clickable bool) (input.SemanticNode, bool) {
	var best input.SemanticNode
	found := false
	var walk func(n input.SemanticNode)
	walk = func(n input.SemanticNode) {
		takes := n.Desc.Gestures&input.ClickGesture != 0
		if (takes || !clickable) && strings.Contains(semanticText(n), text) {
			if area := n.Desc.Bounds.Dx() * n.Desc.Bounds.Dy(); !found || area < best.Desc.Bounds.Dx()*best.Desc.Bounds.Dy() {
				best, found = n, true
			}
		}
		for _, c := range n.Children {
			walk(c)
		}
	}
	for _, n := range s.router.AppendSemantics(nil) {
		walk(n)
	}
	return best, found
}

func (s *screen) step() {
	s.m.Pump()
	s.frame(nil)
}

// viewport is the scrolling area that holds R's top (the page, a dialog's list), the window when none does.
func (s *screen) viewport(r image.Rectangle) image.Rectangle {
	best := image.Rect(0, 0, int(float32(s.size.X)*s.scale), int(float32(s.size.Y)*s.scale))
	found := false
	var walk func(n input.SemanticNode)
	walk = func(n input.SemanticNode) {
		if b := n.Desc.Bounds; n.Desc.Gestures&input.ScrollGesture != 0 && r.Min.In(b) &&
			(!found || b.Dx()*b.Dy() < best.Dx()*best.Dy()) {
			best, found = b, true
		}
		for _, c := range n.Children {
			walk(c)
		}
	}
	for _, n := range s.router.AppendSemantics(nil) {
		walk(n)
	}
	return best
}

// locate is the area of the node that shows TEXT (CLICKABLE: the control itself), inside its scrolling area:
// a page laid out taller than the window (another system's fonts wrap the text differently: the Linux and
// macOS runners have no CJK font) makes the window taller, up to four times, also when the control is not
// laid out at all.
func (s *screen) locate(text string, clickable bool) image.Rectangle {
	s.t.Helper()
	for try := 0; ; try++ {
		// a list lays out only what is in view: a control further down is not in the tree at all
		n, ok := s.find(text, clickable)
		b := n.Desc.Bounds
		if ok && b.Max.Y <= s.viewport(b).Max.Y {
			return b
		}
		if try == 4 {
			if !ok {
				s.t.Fatalf("nothing on the screen shows %q", text)
			}
			s.t.Fatalf("%q lies at %v, below its scrolling area %v", text, b, s.viewport(b))
		}
		s.size.Y *= 2
		s.step()
		s.step()
	}
}

// pointIn is a point FY of the way down the control that shows TEXT, in its middle across.
func (s *screen) pointIn(text string, fy float32) f32.Point {
	s.t.Helper()
	b := s.locate(text, true)
	return f32.Pt(float32(b.Min.X+b.Dx()/2), float32(b.Min.Y)+fy*float32(b.Dy()))
}

func (s *screen) clickAt(p f32.Point) {
	for _, e := range []pointer.Event{
		{Kind: pointer.Move, Position: p, Source: pointer.Mouse},
		{Kind: pointer.Press, Position: p, Buttons: pointer.ButtonPrimary, Source: pointer.Mouse},
		{Kind: pointer.Release, Position: p, Source: pointer.Mouse},
	} {
		s.router.Queue(e)
		s.step()
	}
}

// clickOn clicks the middle of the control that shows TEXT.
func (s *screen) clickOn(text string) {
	s.t.Helper()
	s.clickAt(s.pointIn(text, 0.5))
}

// redrawAsked reports that the last frame asked for the next one at once (a caret's blink asks for one later).
func (s *screen) redrawAsked() bool {
	at, asked := s.router.WakeupTime()
	return asked && at.IsZero()
}

func (s *screen) shows(text string) bool {
	_, ok := s.find(text, false)
	return ok
}

// tall is a screen over M with the whole page in view, laid out twice (the editors exist after the first).
func tall(t *testing.T, m *gui.Model) *screen {
	s := newScreen(t, m)
	s.size = image.Pt(1180, 1700)
	s.step()
	s.step()
	return s
}

func clickModel(t *testing.T, edit func(m *gui.Model)) *gui.Model {
	m := demo(t, gui.Chinese)
	if edit != nil {
		edit(m)
	}
	return m
}

func otherOptions(m *gui.Model) {
	m.Screen, m.Mode, m.Method = gui.ScreenOptions, "other", "part"
	m.Package = &txn.Package{Profile: "mu300-family", ReleaseVersion: "fusion-1.2.0"}
}

func onOff(on bool) string { return map[bool]string{true: "on", false: "off"}[on] }

// TestOneClickTakesEffectAndIsDrawn: a control acts on the first click, and the frame that handled it asks
// for the next one. A control handles its click while the frame is laid out, after the sidebar, the header and
// the cards above it were drawn from the old state; only a button's press animation used to ask for another
// frame, so after a tile, a sidebar entry, a checkbox or a radio button the window showed half the change until
// the pointer crossed another control (a highlighted card that did not follow the radio button, the old
// section's header), and the next click undid or repeated the first.
func TestOneClickTakesEffectAndIsDrawn(t *testing.T) {
	cases := []struct {
		name  string
		edit  func(m *gui.Model)
		text  func(m *gui.Model) string
		state func(m *gui.Model) string
		drawn func(s *screen) bool // the frame after the click shows the change everywhere
	}{
		{"overview tile", nil, func(m *gui.Model) string { return m.Lang.T("purpose.install.desc") },
			func(m *gui.Model) string { return string(m.Screen) + m.Mode },
			func(s *screen) bool { return s.shows(s.m.Lang.T("purpose.install")) }},
		{"sidebar entry", nil, func(m *gui.Model) string { return m.Lang.T("nav.records") },
			func(m *gui.Model) string { return string(m.Screen) },
			func(s *screen) bool { return s.shows(s.m.Lang.T("purpose.records")) }},
		{"language button", nil, func(*gui.Model) string { return "English" },
			func(m *gui.Model) string { return string(m.Lang) },
			func(s *screen) bool { return s.shows("Overview") }},
		{"method radio button", otherOptions, func(m *gui.Model) string { return m.Lang.T("method.tf") },
			func(m *gui.Model) string { return m.Method },
			func(s *screen) bool { return s.m.Method == "tf" }},
		{"checkbox", func(m *gui.Model) { otherOptions(m); m.Method = "boot" },
			func(m *gui.Model) string { return m.Lang.T("options.repair") },
			func(m *gui.Model) string { return onOff(m.RepairBoot) },
			func(s *screen) bool { return s.m.RepairBoot }},
		{"extension checkbox", func(m *gui.Model) {
			otherOptions(m)
			m.Imported = []service.Imported{{Ext: &extension.Extension{ID: "alpha", Name: "Alpha", Version: "1", Path: "/a.zip"},
				Signer: "x"}}
			m.Selected = map[string]bool{}
		}, func(*gui.Model) string { return "alpha" },
			func(m *gui.Model) string { return onOff(m.Selected["alpha"]) },
			func(s *screen) bool { return s.m.Selected["alpha"] }},
		{"reconnect radio button", func(m *gui.Model) {
			m.Screen = gui.ScreenResume
			m.Records = []*gui.Snapshot{snapshot(t, "failed", "uninstall_offline", "uninstall", nil)}
		}, func(*gui.Model) string { return "SER0001234 ·" },
			func(m *gui.Model) string { return m.ReconnectSerial },
			func(s *screen) bool { return s.m.ReconnectSerial == "SER0001234" }},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			m := clickModel(t, c.edit)
			s := tall(t, m)
			if s.redrawAsked() {
				t.Fatal("an idle window asks for frames")
			}
			before := c.state(m)
			s.clickOn(c.text(m))
			if after := c.state(m); after == before {
				t.Fatalf("one click left %q unchanged", before)
			}
			if !s.redrawAsked() {
				t.Fatal("the frame that handled the click does not ask for the next one")
			}
			s.step()
			if !c.drawn(s) {
				t.Fatal("the next frame does not show the change")
			}
		})
	}
}

// TestMethodCardTakesClicksAnywhere: a method's card, highlighted as one choice, takes a click on its
// description too, not only on the radio button's line; the radio button clicked before keeps no keyboard
// focus (its halo stayed on the card that was not chosen).
func TestMethodCardTakesClicksAnywhere(t *testing.T) {
	m := clickModel(t, otherOptions)
	s := tall(t, m)
	s.clickOn(m.Lang.T("method.tf"))
	if m.Method != "tf" {
		t.Fatalf("the TF radio button left the method %q", m.Method)
	}
	tfCard := s.pointIn(m.Lang.T("method.tf.desc"), 0.8) // the description, below the radio button's line
	s.clickAt(s.pointIn(m.Lang.T("method.boot.desc"), 0.8))
	if m.Method != "boot" {
		t.Fatalf("a click on the boot card's description left the method %q", m.Method)
	}
	s.step()
	if key, focused := s.u.enum("method").Focused(); focused && key == "tf" {
		t.Fatal("the TF radio button keeps the keyboard after the boot card was chosen")
	}
	// a card whose method is not offered takes no click
	m.Busy = 1
	s.step()
	s.clickAt(tfCard)
	if m.Method != "boot" {
		t.Fatalf("a busy window changed the method to %q", m.Method)
	}
}

// TestRefusedControlTakesNoPress: a button or tile the model does not offer (here while a refresh runs) takes
// no press. It took the press and drew the press animation of a working control, and nothing happened.
func TestRefusedControlTakesNoPress(t *testing.T) {
	m := clickModel(t, nil)
	s := tall(t, m)
	// a refused control takes no input and is not in the tree as one: it is found while it is offered
	tile := s.pointIn(m.Lang.T("purpose.install.desc"), 0.5)
	m.Busy = 1
	s.step()
	s.clickAt(tile)
	if m.Screen != gui.ScreenHome || len(s.u.click("purpose:install").History()) != 0 {
		t.Fatalf("a refused tile: screen %s, presses %d", m.Screen, len(s.u.click("purpose:install").History()))
	}
	m.Busy = 0
	otherOptions(m)
	s.step()
	s.step()
	plan := s.pointIn(m.Lang.T("options.plan"), 0.5)
	m.Busy = 1
	s.step()
	s.clickAt(plan)
	if m.Screen != gui.ScreenOptions || len(s.u.click("plan").History()) != 0 {
		t.Fatalf("a refused button: screen %s, presses %d", m.Screen, len(s.u.click("plan").History()))
	}
}

// TestDialogFieldHasTheKeyboardWhenItOpens: a dialog's typed confirmation takes the keyboard the first time
// the dialog opens. Its field is created later in that frame than the focus request: the field had no caret,
// and what was typed went nowhere, until the user clicked into it.
func TestDialogFieldHasTheKeyboardWhenItOpens(t *testing.T) {
	m := clickModel(t, otherOptions)
	s := tall(t, m)
	m.ModelPrompt = &service.Confirmation{Kind: "model_mismatch", Warning: &profile.Warning{ExpectedModels: []string{"U30 Pro"}}}
	s.step()
	if !s.redrawAsked() {
		t.Fatal("the dialog's first frame does not ask for the frame that focuses its field")
	}
	s.step()
	b := s.u.editors["model-typed"]
	if b == nil || !s.router.Source().Focused(&b.ed) {
		t.Fatal("the typed confirmation does not have the keyboard")
	}
	s.step()
	if s.redrawAsked() {
		t.Fatal("an open dialog keeps asking for frames")
	}
}

// TestSectionOpensAtItsTop: a section opened from another one on the same page (the options page serves
// install, uninstall and other) starts at the top; it opened scrolled down, its first controls out of view.
func TestSectionOpensAtItsTop(t *testing.T) {
	m := clickModel(t, otherOptions)
	s := newScreen(t, m)
	s.step()
	s.u.page.Position = layout.Position{First: 2, Offset: 40}
	s.step()
	s.clickOn(m.Lang.T("nav.install"))
	if m.Mode != "install" {
		t.Fatalf("the sidebar entry opened %q", m.Mode)
	}
	if p := s.u.page.Position; p.First != 0 || p.Offset != 0 {
		t.Fatalf("the install section opened at %+v", p)
	}
}

// TestResultButtonKeepsItsOwnClickState: the migration result's "install Fusion next" acts as the sidebar's
// install entry does, but under its own click state: hovering it lit the sidebar entry, a press on either was
// drawn on both.
func TestResultButtonKeepsItsOwnClickState(t *testing.T) {
	m := clickModel(t, nil)
	m.Screen, m.Following = gui.ScreenProgress, "rec-0123456789"
	m.Tx = snapshot(t, "completed", "complete", "uninstall", func(r *txn.Record) {
		r.Uninstall = &txn.Uninstall{InstallationEvidence: &txn.InstallationProof{Version: 2, Source: "upstream"}}
		r.Result = map[string]any{"uninstalled": true, "filesystem_bytes": 20 << 30}
	})
	s := tall(t, m)
	p := s.pointIn(m.Lang.T("done.install.next"), 0.5)
	s.router.Queue(pointer.Event{Kind: pointer.Move, Position: p, Source: pointer.Mouse})
	s.step()
	if !s.u.click("done:install").Hovered() {
		t.Fatal("the result button is not hovered under the pointer")
	}
	if s.u.click("nav:install").Hovered() {
		t.Fatal("hovering the result button lights the sidebar's install entry")
	}
}
