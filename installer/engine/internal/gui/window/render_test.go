//go:build windows || cgo

package window

import (
	"fmt"
	"image"
	"image/png"
	"os"
	"path/filepath"
	"regexp"
	"testing"
	"time"

	"gioui.org/gpu/headless"
	"gioui.org/io/input"
	"gioui.org/io/key"
	"gioui.org/layout"
	"gioui.org/op"
	"gioui.org/unit"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// screen is a window over a model with an input router: frames are laid out as the real window lays them
// out, without a window on the desktop.
type screen struct {
	t      *testing.T
	m      *gui.Model
	u      *window
	router input.Router
	size   image.Point
	scale  float32
}

func newScreen(t *testing.T, m *gui.Model) *screen {
	return &screen{t: t, m: m, u: newWindow(nil, m), size: image.Pt(1180, 780), scale: 1.25}
}

// frame lays one frame out (running BEFORE with its context first) and lets the router take its input
// handlers and commands.
func (s *screen) frame(before func(gtx C)) *op.Ops {
	s.t.Helper()
	gtx := layout.Context{Ops: new(op.Ops), Source: s.router.Source(), Now: time.Now(),
		Constraints: layout.Exact(image.Pt(int(float32(s.size.X)*s.scale), int(float32(s.size.Y)*s.scale))),
		Metric:      unit.Metric{PxPerDp: s.scale, PxPerSp: s.scale}}
	if before != nil {
		before(gtx)
	}
	func() {
		defer func() {
			if failure := recover(); failure != nil {
				s.t.Fatalf("layout panicked: %v", failure)
			}
		}()
		s.u.frame(gtx)
	}()
	s.router.Frame(gtx.Ops)
	return gtx.Ops
}

// demo is the model with a device, a package and records, as the pictures show it.
func demo(t *testing.T, lang gui.Lang) *gui.Model {
	m := gui.NewModel(&stub{}, lang, gui.Config{})
	m.Info = gui.BundleInfo{Path: `D:\Fusion\fusion-1.2.0`, Bundle: true, Signer: "MU300 Fusion release", Version: "fusion-1.2.0",
		Products: []string{"mu300", "u30pro", "f50pro"}}
	m.Devices = []adb.Device{{Serial: "SER0001234", State: "device", Label: "U30_Air"},
		{Serial: "192.168.0.1:5555", State: "unauthorized", Wireless: true, Label: "U30_Air"}}
	m.DevicesLoaded, m.Serial = true, "SER0001234"
	m.Records = []*gui.Snapshot{snapshot(t, "cancelled", "transfer_install", "part", nil)}
	return m
}

// TestRenderScreens draws every section to PNG files in FUSION_GUI_RENDER (a folder) with the GPU's
// offscreen renderer, for looking at the window without opening it.
func TestRenderScreens(t *testing.T) {
	dir := os.Getenv("FUSION_GUI_RENDER")
	if dir == "" {
		t.Skip("set FUSION_GUI_RENDER to a folder to draw the screens")
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}
	for _, lang := range []gui.Lang{gui.Chinese, gui.English} {
		n := 0
		// drawAt draws the page scrolled to its item FIRST, to its last item for -1
		drawAt := func(name string, m *gui.Model, first int) {
			t.Helper()
			n++
			s := newScreen(t, m)
			s.frame(nil)
			if first < 0 {
				first = len(s.u.pageItems()) - 1
			}
			s.u.page.Position.First = first
			ops := s.frame(nil) // the editors exist from the first frame
			w, err := headless.NewWindow(int(float32(s.size.X)*s.scale), int(float32(s.size.Y)*s.scale))
			if err != nil {
				t.Skipf("no offscreen GPU renderer: %v", err)
			}
			defer w.Release()
			if err := w.Frame(ops); err != nil {
				t.Fatal(err)
			}
			img := image.NewRGBA(image.Rectangle{Max: w.Size()})
			if err := w.Screenshot(img); err != nil {
				t.Fatal(err)
			}
			f, err := os.Create(filepath.Join(dir, fmt.Sprintf("%s-%02d-%s.png", lang, n, name)))
			if err != nil {
				t.Fatal(err)
			}
			defer f.Close()
			if err := png.Encode(f, img); err != nil {
				t.Fatal(err)
			}
		}
		draw := func(name string, m *gui.Model) { t.Helper(); drawAt(name, m, 0) }
		m := demo(t, lang)
		m.Banner = &gui.Banner{Kind: "success", Key: "devices.refreshed"}
		draw("home", m)
		drawAt("home-credits", m, -1)

		m = demo(t, lang)
		m.Screen, m.Mode, m.Method = gui.ScreenOptions, "install", "part"
		draw("install", m)

		m = demo(t, lang)
		m.Screen, m.Mode, m.Method = gui.ScreenOptions, "other", "part"
		m.SSID, m.Key, m.APN, m.Format = "我的热点", "Fusion2026!", "cmnet", ""
		m.Imported = []service.Imported{
			{Ext: &extension.Extension{ID: "proxy-a", Name: "Proxy A", Version: "1.0", Group: "proxy"}, Signer: "MU300 Fusion release",
				File: "/downloads/fusion-extensions-bundle.zip", Member: "proxy-a-1.0.fusion-ext.zip"},
			{Ext: &extension.Extension{ID: "proxy-b", Name: "Proxy B", Version: "2.1", Group: "proxy"}, Signer: "MU300 Fusion release",
				File: "/downloads/fusion-extensions-bundle.zip", Member: "proxy-b-2.1.fusion-ext.zip"},
			{Ext: &extension.Extension{ID: "tool", Name: "Tool", Version: "0.3", Path: "/c.zip"}, File: "/c.zip"}}
		m.Selected = map[string]bool{"proxy-b": true}
		draw("other", m)
		drawAt("other-extensions", m, 3)

		m = demo(t, lang)
		m.Screen, m.Mode = gui.ScreenPlan, "install"
		m.Tx = snapshot(t, "ready", "plan", "part", nil)
		m.Device = &txn.Device{Model: "U30 Air", Profile: "mu300-family", Slot: "a", UserdataBytes: 20 << 30}
		m.Word = "yes"
		m.Lines = []string{m.Lang.T("plan.install.new", "4.00 GiB"), m.Lang.T("plan.install.online", "20.00 GiB", "16.00 GiB"),
			m.Lang.T("plan.install.restart")}
		m.Typed = "ye"
		draw("plan", m)

		m = demo(t, lang)
		m.Screen, m.Mode, m.Method = gui.ScreenOptions, "uninstall", "uninstall"
		m.Question = &service.Confirmation{Kind: "erase_systems", Systems: []txn.SystemProof{
			{Directory: "/openwrt", Name: "OpenWrt", ID: "openwrt", Version: "25.12.6"},
			{Directory: "/ubuntu", Name: "Ubuntu", ID: "ubuntu", Version: "24.04"}}}
		m.QuestionTyped = "ERA"
		draw("systems", m)
		m.Question = &service.Confirmation{Kind: "migrate_third_party", Container: &removal.Container{Kind: "region",
			Label: "openf50root", Offset: 26637004800, Bytes: 4 << 30}, Systems: m.Question.Systems}
		m.QuestionTyped = "MIG"
		draw("migrate", m)
		m.Question = &service.Confirmation{Kind: "tf_card", Container: &removal.Container{Kind: "tf",
			Name: "/dev/block/mmcblk1p1", Bytes: 8 << 30}, Systems: m.Question.Systems[:1]}
		m.QuestionTyped = ""
		draw("card", m)

		m = demo(t, lang)
		m.B = &stub{running: true}
		m.Screen, m.Mode, m.Following = gui.ScreenProgress, "install", "rec-0123456789"
		m.Tx = snapshot(t, "running", "transfer_install", "part", nil)
		m.Transfer = &gui.Transfer{Name: "mu300-openwrt.img", Bytes: 412 << 20, Total: 1024 << 20, BytesPerSec: 18 << 20}
		m.Log = []string{"15:01:02  " + m.Lang.T("stage.backup"), "15:03:40  " + m.Lang.T("stage.transfer_install")}
		draw("progress", m)

		m.Tx = snapshot(t, "waiting_user", "openwrt_boot", "part", func(r *txn.Record) {
			r.Details = map[string]any{"host": "192.168.77.1", "reboot_manually": true}
		})
		m.VerifyHost = "192.168.77.1"
		draw("openwrt", m)

		m.CloseDialog = "operation"
		draw("close", m)
		m.CloseDialog = ""

		m = demo(t, lang)
		m.Screen, m.Mode, m.Following = gui.ScreenProgress, "install", "rec-0123456789"
		m.Tx = snapshot(t, "completed", "complete", "part", func(r *txn.Record) {
			r.Result = map[string]any{"filesystem_bytes": int64(4 << 30), "url": "http://192.168.77.1",
				"backup_directory": `D:\Fusion\fusion-state\rec\backup`,
				"hotspot":          map[string]any{"source": "generated", "ssid": "Fusion-1A2B"}}
		})
		m.Revealed = "Kq7mR2xV9pLs"
		draw("done", m)

		m = demo(t, lang)
		m.Screen = gui.ScreenRemote
		m.Remote = gui.RemoteState{Mode: "update", Host: "192.168.77.1", Phase: "key",
			Key: gui.HostKey{Type: "ssh-ed25519", Fingerprint: "6f1c0e5b2a9d4c7e8f30b1a2c3d4e5f60718293a4b5c6d7e8f9a0b1c2d3e4f50",
				OpenSSH: "SHA256:bxwOWyqdTH6PMLGiw9Tl9gcYKTpLXG1+j5oLHC09T1A"}}
		draw("update-key", m)

		m = demo(t, lang)
		m.Screen = gui.ScreenRecords
		e := m.Records[0]
		m.Entries = []gui.RecordEntry{{Record: e, Bytes: 38 << 20, Files: 19}}
		m.EntriesLoaded = true
		draw("records", m)
	}
}

// typeIME plays an input method into the focused editor ID: the composition (pinyin), then the chosen
// characters replacing it, as Gio's platform layer reports an IME's work (key.EditEvent).
func (s *screen) typeIME(id, composing, chosen string) {
	s.t.Helper()
	ed := &s.u.editors[id].ed
	s.frame(func(gtx C) { gtx.Execute(key.FocusCmd{Tag: ed}) })
	s.frame(nil)
	if !s.router.Source().Focused(ed) {
		s.t.Fatalf("%s is not focused", id)
	}
	start := ed.Len()
	s.router.Queue(key.EditEvent{Range: key.Range{Start: start, End: start}, Text: composing})
	s.frame(nil)
	s.router.Queue(key.EditEvent{Range: key.Range{Start: start, End: start + len([]rune(composing))}, Text: chosen})
	s.frame(nil)
}

// The input method's text reaches the hotspot name, which may be Chinese: the toolkit's editor takes the
// composition and its replacement, and the model's field follows. The fields that take only ASCII (G5 issue 4:
// the hotspot key, the APN, the SSH password) turn the input method off while they have the keyboard (on Windows)
// and keep only ASCII whatever arrives: full-width forms become ASCII, the rest is dropped with a notice.
func TestInputMethodAndASCIIOnlyFields(t *testing.T) {
	m := demo(t, gui.Chinese)
	m.Screen, m.Mode, m.Method = gui.ScreenOptions, "other", "tf"
	s := newScreen(t, m)
	s.frame(nil)
	s.typeIME("ssid", "ce'shi", "测试")
	if m.SSID != "测试" || s.u.imeOff {
		t.Fatalf("hotspot name %q, input method off %v", m.SSID, s.u.imeOff)
	}
	m.Banner = nil
	s.typeIME("key", "mi'ma", "密码")
	if m.Key != "" || !s.u.imeOff {
		t.Fatalf("hotspot key %q, input method off %v", m.Key, s.u.imeOff)
	}
	if m.Banner == nil || m.Banner.Key != "input.ascii" {
		t.Fatalf("no notice for the dropped characters: %+v", m.Banner)
	}
	s.typeIME("key", "", "ｐａｓｓ　ｗｏｒｄ１２")
	if m.Key != "pass word12" {
		t.Fatalf("full-width forms become ASCII: %q", m.Key)
	}
	s.typeIME("apn", "", "ｃｍｎｅｔ")
	if m.APN != "cmnet" {
		t.Fatalf("APN %q", m.APN)
	}
	s.typeIME("ssid", "", "Fusion")
	if m.SSID != "测试Fusion" || s.u.imeOff {
		t.Fatalf("back in the hotspot name: %q, input method off %v", m.SSID, s.u.imeOff)
	}

	m.Screen, m.Remote = gui.ScreenRemote, gui.RemoteState{Mode: "update", Host: "192.168.77.1"}
	s.frame(nil)
	s.typeIME("remote-password", "mi'ma", "密码")
	if m.Remote.Password != "" || !s.u.imeOff {
		t.Fatalf("SSH password %q, input method off %v", m.Remote.Password, s.u.imeOff)
	}
	s.typeIME("remote-password", "", "ｒｏｏｔ")
	if m.Remote.Password != "root" {
		t.Fatalf("SSH password %q", m.Remote.Password)
	}
	if ed := &s.u.editors["remote-password"].ed; ed.Mask != '•' {
		t.Fatal("the SSH password is masked")
	}

	// the plan's typed confirmation (yes, ERASE): the input method was left on there (U30 Air, rc3-pre reinstall)
	m.Screen, m.Mode = gui.ScreenPlan, "install"
	m.Tx = snapshot(t, "ready", "plan", "part", nil)
	m.Device = &txn.Device{Model: "U30 Air", Profile: "mu300-family", Slot: "a", UserdataBytes: 20 << 30}
	m.Word, m.Lines, m.Banner = "yes", []string{m.Lang.T("plan.install.restart")}, nil
	s.frame(nil)
	s.typeIME("typed", "", "ｙｅｓ")
	if m.Typed != "yes" || !s.u.imeOff {
		t.Fatalf("plan confirmation %q, input method off %v", m.Typed, s.u.imeOff)
	}
	s.typeIME("typed", "shi", "是")
	if m.Typed != "yes" || m.Banner == nil || m.Banner.Key != "input.ascii" {
		t.Fatalf("plan confirmation %q, notice %+v", m.Typed, m.Banner)
	}

	// the removal question's typed word (MIGRATE, ERASE) before another installation is removed
	m.Screen, m.Mode, m.Method, m.Banner = gui.ScreenOptions, "uninstall", "uninstall", nil
	m.Question = &service.Confirmation{Kind: "erase_systems", Systems: []txn.SystemProof{
		{Directory: "/openwrt", Name: "OpenWrt", ID: "openwrt", Version: "25.12.6"},
		{Directory: "/ubuntu", Name: "Ubuntu", ID: "ubuntu", Version: "24.04"}}}
	s.frame(nil)
	s.typeIME("question-typed", "", "ＥＲＡＳＥ")
	if m.QuestionTyped != "ERASE" || !s.u.imeOff {
		t.Fatalf("removal confirmation %q, input method off %v", m.QuestionTyped, s.u.imeOff)
	}
}

// Every field the pages draw is classified: ASCII-only (the input method off) or one that may hold Chinese (the
// hotspot name, file paths), which keeps it. A new field has to be put on one side; the plan's and the removal
// question's typed confirmations were once on neither and kept the input method.
func TestASCIIOnlyFieldsAreFieldsOfThePages(t *testing.T) {
	source, err := os.ReadFile("pages.go")
	if err != nil {
		t.Fatal(err)
	}
	mayHoldChinese := map[string]bool{"ssid": true, "export-path": true, "extpath": true, "import": true, "remote-ext": true}
	drawn := map[string]bool{}
	for _, match := range regexp.MustCompile(`u\.field\(gtx, "([a-z-]+)"`).FindAllStringSubmatch(string(source), -1) {
		drawn[match[1]] = true
	}
	if len(drawn) < len(asciiFields)+len(mayHoldChinese) {
		t.Errorf("found only %d fields in pages.go", len(drawn))
	}
	for id := range drawn {
		if asciiFields[id] == mayHoldChinese[id] {
			t.Errorf("%s: ASCII-only %v, may hold Chinese %v", id, asciiFields[id], mayHoldChinese[id])
		}
	}
	for id := range asciiFields {
		if !drawn[id] {
			t.Errorf("%s is not a field of the pages", id)
		}
	}
}
