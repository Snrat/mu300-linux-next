package gui

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/update"
)

func ref[T any](v T) *T { return &v }

func TestHomeShowsPackageDevicesAndUnfinished(t *testing.T) {
	f := newFake()
	f.records = []*txn.Record{record("r1", "waiting_device", "android_boot", "part"), record("r2", "completed", "complete", "part")}
	h := newHarness(t, f)
	h.screen(ScreenHome)
	if h.m.Info.Version != "fusion-1.2.0" || h.m.Info.Signer == "" {
		t.Fatalf("package info %+v", h.m.Info)
	}
	if h.m.Serial != "SER0001234" {
		t.Fatalf("the only device is selected: %q", h.m.Serial)
	}
	if got := h.m.Unfinished(); len(got) != 1 || got[0].ID != "r1" {
		t.Fatalf("unfinished %v", got)
	}
	h.can("purpose:install", "purpose:uninstall", "purpose:update", "purpose:rollback", "purpose:other",
		"purpose:resume", "purpose:records", "refresh", "connect", "continue:r1", "lang")
	// a USB device cannot be disconnected; nothing runs, so there is no home, pause or retry
	h.cannot("disconnect", "home", "pause", "retry", "start", "plan")
}

func TestDevicesRefreshWirelessConnectAndDisconnect(t *testing.T) {
	f := newFake()
	f.devices = nil
	h := newHarness(t, f)
	h.banner("info", "No devices found")
	if h.m.Serial != "" {
		t.Fatal("no device, no selection")
	}
	f.devices = []adb.Device{{Serial: "SER0001234", State: "device", Label: "U30_Air"},
		{Serial: "192.168.0.1:5555", State: "device", Wireless: true, Label: "U30_Air"}}
	h.act("refresh")
	h.banner("info", "Multiple devices")
	if h.m.Serial != "" {
		t.Fatal("two devices: the user selects one")
	}
	h.act("select:192.168.0.1:5555")
	h.can("disconnect")
	h.m.Address = "192.168.0.1"
	h.act("connect")
	if got := f.called("ConnectADB"); len(got) != 1 || got[0] != "ConnectADB 192.168.0.1" {
		t.Fatalf("connect calls %v", got)
	}
	h.act("select:192.168.0.1:5555")
	h.act("disconnect")
	if got := f.called("DisconnectADB"); len(got) != 1 || !strings.HasSuffix(got[0], "192.168.0.1:5555") {
		t.Fatalf("disconnect calls %v", got)
	}
	if h.m.Serial != "" {
		t.Fatal("the disconnected device is no longer selected")
	}
	h.m.Address = ""
	h.cannot("connect")
}

// installPlan is an online-shrink installation plan.
func installPlan(id string) *txn.Record {
	return planRecord(id, "part", &txn.Plan{Target: "/dev/block/mmcblk0p40", OpenWrtBytes: 4 << 30, AndroidBytes: 16 << 30,
		Grow: true, ShrinkStrategy: "online-f2fs"})
}

func TestInstallFlowFromPlanToCompletion(t *testing.T) {
	f := newFake()
	plan := installPlan("rec1")
	plan.Extensions = []txn.Extension{{ID: "proxy-a", Version: "1.0"}}
	f.planned = []*service.Planned{{Record: plan}}
	h := newHarness(t, f)
	h.act("purpose:install")
	h.screen(ScreenOptions)
	if h.m.Method != "part" || h.m.SettingsOffered() || h.m.FormatOffered() {
		t.Fatalf("the main installation asks the size and extensions only: method %s", h.m.Method)
	}
	h.m.Size = "abc"
	h.cannot("plan")
	h.m.Size = "6"
	h.act("plan")
	if got := f.called("SelectPackage"); len(got) != 1 || got[0] != "SelectPackage SER0001234 false" {
		t.Fatalf("package selection %v", got)
	}
	if got := f.called("Probe"); len(got) != 1 || got[0] != "Probe SER0001234 part" {
		t.Fatalf("probe %v", got)
	}
	req := f.planReqs[0]
	if req.Serial != "SER0001234" || req.Choices.Method != "part" || req.Choices.SizeGiB.String() != "6" || req.Choices.Wipe ||
		req.HotspotKey != nil {
		t.Fatalf("plan request %+v", req)
	}
	h.screen(ScreenPlan)
	if h.m.Word != "yes" {
		t.Fatalf("a plan keeping Android's data is confirmed with yes, not %q", h.m.Word)
	}
	lines := strings.Join(h.m.Lines, "\n")
	for _, want := range []string{"Install OpenWrt into a new 4.00 GiB partition", "shrinks its data partition 20.00 GiB → 16.00 GiB",
		"Extension placed in the image; OpenWrt installs it at first boot: proxy-a 1.0"} {
		if !strings.Contains(lines, want) {
			t.Errorf("plan lines lack %q:\n%s", want, lines)
		}
	}
	h.cannot("start")
	h.m.Typed = "ye"
	h.cannot("start")
	h.m.Typed = " yes "
	h.can("start", "back")
	h.act("start")
	if r := f.runReqs[0]; r.ID != "rec1" || !r.Start || !r.Confirmed {
		t.Fatalf("run request %+v", r)
	}
	h.screen(ScreenProgress)
	h.can("pause")
	h.cannot("home", "retry", "reboot", "verify", "purpose:install")

	run := installPlan("rec1")
	run.Status, run.Stage = "running", "backup"
	h.emit(run)
	if h.m.Title() != "Backing up GPT, misc and boot chain" {
		t.Fatalf("title %q", h.m.Title())
	}
	f.events("transfer", map[string]any{"name": "misc", "bytes": int64(1 << 20), "total": int64(4 << 20), "bytes_per_second": 2097152.0})
	h.settle()
	if line := h.m.TransferLine(); !strings.Contains(line, "1.0 MiB / 4.0 MiB") || !strings.Contains(line, "2.0 MiB/s") {
		t.Fatalf("transfer line %q", line)
	}
	f.events("log", map[string]any{"level": "debug", "message": "adb shell secret"})
	f.events("log", map[string]any{"level": "warning", "message": "slow USB"})
	h.settle()
	log := strings.Join(h.m.Log, "\n")
	if strings.Contains(log, "adb shell secret") || !strings.Contains(log, "[WARNING] slow USB") {
		t.Fatalf("debug lines stay out of the log:\n%s", log)
	}
	run.Stage = "transfer_install"
	h.emit(run)
	if h.m.Transfer != nil {
		t.Fatal("a new stage clears the transfer")
	}
	if Phase(run.Stage) != 3 {
		t.Fatalf("phase %d", Phase(run.Stage))
	}
	run.Status, run.Stage = "waiting_user", "openwrt_boot"
	run.Details = map[string]any{"host": "192.168.77.1", "reboot_manually": true, "boot_confirmed": false}
	h.emit(run)
	if h.m.VerifyHost != "192.168.77.1" {
		t.Fatalf("verification host %q", h.m.VerifyHost)
	}
	h.can("reboot", "verify", "pause")
	if !strings.Contains(h.m.WaitingHelp(), "Restart device") {
		t.Fatalf("waiting help %q", h.m.WaitingHelp())
	}
	h.act("reboot")
	if got := f.called("RebootDevice"); len(got) != 1 {
		t.Fatalf("reboot calls %v", got)
	}
	h.cannot("reboot")
	run.Details = map[string]any{"host": "192.168.77.1", "reboot_manually": false, "verification_error": "SSH refused"}
	h.emit(run)
	h.m.VerifyPassword = "root"
	h.act("verify")
	if got := f.called("VerifyOpenWrt"); len(got) != 1 || got[0] != "VerifyOpenWrt rec1 192.168.77.1 root" {
		t.Fatalf("verify calls %v", got)
	}

	done := installPlan("rec1")
	done.Status, done.Stage = "completed", "complete"
	done.Result = map[string]any{"filesystem_bytes": int64(4 << 30), "url": "http://192.168.77.1",
		"hotspot": map[string]any{"source": "generated", "ssid": "Fusion-1A2B", "password": "Gen3rated!"}}
	done.Revision = run.Revision
	f.setAlive(false)
	h.emit(done)
	if h.m.Title() != "OpenWrt installed and verified" || h.m.Revealed != "Gen3rated!" {
		t.Fatalf("completion: title %q, password %q", h.m.Title(), h.m.Revealed)
	}
	h.banner("success", "installed")
	h.can("home")
	h.cannot("pause", "retry", "reboot", "verify")
	// the generated password is shown once: leaving the page forgets it
	h.act("home")
	if h.m.Revealed != "" {
		t.Fatal("the generated password stays only on the final page")
	}
	if got := h.m.record("rec1"); got == nil || got.Result == nil || got.Result.Hotspot.Password != "Gen3rated!" {
		// the list keeps the completion snapshot until the records are read again
		t.Logf("record list: %+v", got)
	}
}

func TestOlderSnapshotNeverReplacesNewer(t *testing.T) {
	f := newFake()
	f.planned = []*service.Planned{{Record: installPlan("rec1")}}
	h := newHarness(t, f)
	h.act("purpose:install")
	h.act("plan")
	h.m.Typed = "yes"
	h.act("start")
	run := installPlan("rec1")
	run.Status, run.Stage, run.Revision = "running", "transfer_install", 10
	f.events("transaction", txn.Public(run))
	old := installPlan("rec1")
	old.Status, old.Stage, old.Revision = "running", "backup", 3
	f.events("transaction", txn.Public(old))
	h.settle()
	if h.m.Tx.Stage != "transfer_install" {
		t.Fatalf("stage %s: an older answer replaced a newer checkpoint", h.m.Tx.Stage)
	}
}

func TestModelMismatchNeedsTypedYes(t *testing.T) {
	f := newFake()
	warning := &profile.Warning{ExpectedProfile: "u30pro", ExpectedModels: []string{"U30 Pro"}, ActualModel: "U30 Air",
		ActualBoard: "board", ActualPlatform: "ums9230"}
	f.planned = []*service.Planned{{Confirm: &service.Confirmation{Kind: "model_mismatch", Token: "tok", Warning: warning,
		SerialHint: "1234"}}, {Record: installPlan("rec1")}}
	h := newHarness(t, f)
	h.act("purpose:install")
	h.act("plan")
	if h.m.Dialog() != "model" {
		t.Fatalf("dialog %q", h.m.Dialog())
	}
	h.cannot("model-accept", "plan", "back", "home")
	h.m.ModelTyped = "YES"
	h.cannot("model-accept")
	h.m.ModelTyped = "yes"
	h.act("model-accept")
	if len(f.planReqs) != 2 || !f.planReqs[1].ModelConfirmed || f.planReqs[1].ModelToken != "tok" {
		t.Fatalf("second plan request %+v", f.planReqs)
	}
	h.screen(ScreenPlan)

	// declined: nothing planned, nothing written
	f.planned = []*service.Planned{{Confirm: &service.Confirmation{Kind: "model_mismatch", Token: "tok", Warning: warning}}}
	h.act("back")
	h.act("plan")
	h.act("model-cancel")
	h.banner("info", "nothing was written")
	if h.m.Dialog() != "" || len(f.planReqs) != 3 {
		t.Fatalf("dialog %q, plans %d", h.m.Dialog(), len(f.planReqs))
	}
}

// A removal whose root holds systems other than OpenWrt lists them and needs a typed ERASE; the question's
// token goes back with the same plan request (INSTALLER-MIGRATION 7.6).
func TestRemovalErasesSystemsOnlyWithTypedErase(t *testing.T) {
	f := newFake()
	systems := []txn.SystemProof{{Directory: "/openwrt", Name: "OpenWrt", ID: "openwrt", Version: "25.12.6"},
		{Directory: "/ubuntu", Name: "Ubuntu", ID: "ubuntu", Version: "24.04"}}
	removal := planRecord("rec1", "uninstall", &txn.Plan{Method: "uninstall"})
	f.planned = []*service.Planned{{Confirm: &service.Confirmation{Kind: "erase_systems", Token: "sys", Systems: systems,
		SerialHint: "1234"}}, {Record: removal}}
	h := newHarness(t, f)
	h.act("purpose:uninstall")
	h.act("plan")
	if h.m.Dialog() != "systems" || len(h.m.Question.Systems) != 2 {
		t.Fatalf("dialog %q", h.m.Dialog())
	}
	h.cannot("question-accept", "plan", "back", "home")
	for _, typed := range []string{"erase", "yes", "ERASE!"} {
		h.m.QuestionTyped = typed
		h.cannot("question-accept")
	}
	h.m.QuestionTyped = "ERASE"
	h.act("question-accept")
	if len(f.planReqs) != 2 || f.planReqs[1].SystemsToken != "sys" || f.planReqs[0].SystemsToken != "" {
		t.Fatalf("plan requests %+v", f.planReqs)
	}
	h.screen(ScreenPlan)

	// declined: nothing planned, nothing written
	f.planned = []*service.Planned{{Confirm: &service.Confirmation{Kind: "erase_systems", Token: "sys", Systems: systems}}}
	h.act("back")
	h.act("plan")
	h.act("question-cancel")
	h.banner("info", "nothing was written")
	if h.m.Dialog() != "" || len(f.planReqs) != 3 {
		t.Fatalf("dialog %q, plans %d", h.m.Dialog(), len(f.planReqs))
	}

	// the question asked again after its answer is a refusal, never a loop
	f.planned = []*service.Planned{{Confirm: &service.Confirmation{Kind: "erase_systems", Token: "sys", Systems: systems}},
		{Confirm: &service.Confirmation{Kind: "erase_systems", Token: "sys2", Systems: systems}}}
	h.act("plan")
	h.m.QuestionTyped = "ERASE"
	h.act("question-accept")
	if h.m.Dialog() != "" || len(f.planReqs) != 5 {
		t.Fatalf("dialog %q, plans %d", h.m.Dialog(), len(f.planReqs))
	}
}

// A third-party installation is removed only after a typed MIGRATE, then its systems other than OpenWrt
// after a typed ERASE; each token goes back with the same plan request (INSTALLER-MIGRATION 7.6).
func TestThirdPartyRemovalNeedsMigrateThenErase(t *testing.T) {
	f := newFake()
	systems := []txn.SystemProof{{Directory: "/openwrt", Name: "OpenWrt", ID: "openwrt", Version: "23.05"},
		{Directory: "/ubuntu", Name: "Ubuntu", ID: "ubuntu", Version: "22.04"}}
	where := &removal.Container{Kind: "region", Label: "openf50root", Offset: 26637004800, Bytes: 4 << 30}
	f.planned = []*service.Planned{
		{Confirm: &service.Confirmation{Kind: "migrate_third_party", Token: "mig", Container: where, Systems: systems}},
		{Confirm: &service.Confirmation{Kind: "erase_systems", Token: "sys", Systems: systems}},
		{Record: planRecord("rec1", "uninstall", &txn.Plan{Method: "uninstall"})}}
	h := newHarness(t, f)
	h.act("purpose:uninstall")
	h.act("plan")
	if h.m.Dialog() != "migrate" || h.m.QuestionWord() != "MIGRATE" {
		t.Fatalf("dialog %q", h.m.Dialog())
	}
	for _, typed := range []string{"ERASE", "migrate", "yes"} {
		h.m.QuestionTyped = typed
		h.cannot("question-accept")
	}
	h.m.QuestionTyped = "MIGRATE"
	h.act("question-accept")
	if h.m.Dialog() != "systems" || h.m.QuestionWord() != "ERASE" || h.m.QuestionTyped != "" {
		t.Fatalf("dialog %q, typed %q", h.m.Dialog(), h.m.QuestionTyped)
	}
	h.m.QuestionTyped = "MIGRATE"
	h.cannot("question-accept")
	h.m.QuestionTyped = "ERASE"
	h.act("question-accept")
	if len(f.planReqs) != 3 || f.planReqs[1].MigrateToken != "mig" || f.planReqs[1].SystemsToken != "" ||
		f.planReqs[2].MigrateToken != "mig" || f.planReqs[2].SystemsToken != "sys" {
		t.Fatalf("plan requests %+v", f.planReqs)
	}
	h.screen(ScreenPlan)
}

// A removal whose root is on the TF card asks whether the card is kept or erased; the choice goes back with
// the same plan request, and an erase is confirmed with ERASE on the plan (G9c-3, D3).
func TestTFRemovalKeepsOrErasesTheCard(t *testing.T) {
	where := &removal.Container{Kind: "tf", Name: "/dev/block/mmcblk1p1", Bytes: 8 << 30}
	systems := []txn.SystemProof{{Directory: "/openwrt", Name: "OpenWrt", ID: "openwrt", Version: "25.12.6"}}
	for _, erase := range []bool{false, true} {
		f := newFake()
		plan := &txn.Plan{Method: "uninstall", Target: where.Name, OpenWrtBytes: where.Bytes, AndroidBytes: 20 << 30,
			Container: "tf", EraseCard: erase}
		f.planned = []*service.Planned{{Confirm: &service.Confirmation{Kind: "tf_card", Container: where, Systems: systems}},
			{Record: planRecord("rec1", "uninstall", plan)}}
		h := newHarness(t, f)
		h.act("purpose:uninstall")
		h.act("plan")
		if h.m.Dialog() != "card" {
			t.Fatalf("dialog %q", h.m.Dialog())
		}
		h.cannot("question-accept", "plan", "back", "home")
		action := "card-keep"
		if erase {
			action = "card-erase"
		}
		h.act(action)
		if len(f.planReqs) != 2 || f.planReqs[0].Choices.EraseCard != nil || f.planReqs[1].Choices.EraseCard == nil ||
			*f.planReqs[1].Choices.EraseCard != erase {
			t.Fatalf("plan requests %+v", f.planReqs)
		}
		h.screen(ScreenPlan)
		want := map[bool]string{false: "yes", true: "ERASE"}[erase]
		if h.m.Word != want || len(h.m.Lines) != 3 || !strings.Contains(h.m.Lines[0], "/dev/block/mmcblk1p1") {
			t.Fatalf("erase %v: word %q, lines %q", erase, h.m.Word, h.m.Lines)
		}
	}
	// cancelled: nothing planned again, nothing written
	f := newFake()
	f.planned = []*service.Planned{{Confirm: &service.Confirmation{Kind: "tf_card", Container: where, Systems: systems}}}
	h := newHarness(t, f)
	h.act("purpose:uninstall")
	h.act("plan")
	h.act("question-cancel")
	h.banner("info", "nothing was written")
	if h.m.Dialog() != "" || len(f.planReqs) != 1 {
		t.Fatalf("dialog %q, plans %d", h.m.Dialog(), len(f.planReqs))
	}
}

// A removal of the userdata image says the image is deleted and nothing restarts (G9c-3).
func TestImageRemovalPlan(t *testing.T) {
	f := newFake()
	plan := &txn.Plan{Method: "uninstall", Target: "/data/mu300linux/openwrt.ext4", OpenWrtBytes: 2 << 30,
		AndroidBytes: 20 << 30, Container: "image", Leftovers: []txn.Leftover{{Kind: "module", Path: "mu300_linux_switch"}}}
	f.planned = []*service.Planned{{Record: planRecord("rec1", "uninstall", plan)}}
	h := newHarness(t, f)
	h.act("purpose:uninstall")
	h.act("plan")
	h.screen(ScreenPlan)
	text := strings.Join(h.m.Lines, " | ")
	if h.m.Word != "yes" || len(h.m.Lines) != 4 || !strings.Contains(text, "openwrt.ext4") ||
		strings.Contains(text, h.m.Lang.T("plan.restarts")) || !strings.Contains(text, "mu300_linux_switch") {
		t.Fatalf("word %q, lines %q", h.m.Word, h.m.Lines)
	}
}

func TestMainEntriesNeverFormatAndroid(t *testing.T) {
	f := newFake()
	f.planned = []*service.Planned{{Confirm: &service.Confirmation{Kind: "format_android", Reason: "encrypted userdata"}}}
	h := newHarness(t, f)
	h.act("purpose:uninstall")
	h.act("plan")
	h.screen(ScreenOptions)
	h.banner("error", "never formats it")
	h.banner("error", "encrypted userdata")

	wipe := installPlan("rec2")
	wipe.Plan.Wipe = true
	f.planned = []*service.Planned{{Record: wipe}}
	h.act("back")
	h.act("purpose:install")
	h.act("plan")
	h.screen(ScreenOptions)
	h.banner("error", "would format Android data")
}

func TestOtherPartialFormatNeedsEraseTwice(t *testing.T) {
	f := newFake()
	wipe := installPlan("rec3")
	wipe.Plan.Wipe, wipe.Plan.ShrinkStrategy = true, "format"
	f.planned = []*service.Planned{{Record: wipe}}
	h := newHarness(t, f)
	h.act("purpose:other")
	if h.m.Method != "tf" {
		t.Fatalf("the Other page starts at the TF card, as the menu does: %s", h.m.Method)
	}
	h.act("method:part")
	if !h.m.FormatOffered() || !h.m.SettingsOffered() {
		t.Fatal("the Other partition asks the format choice and the settings")
	}
	h.m.Format = "erase"
	h.cannot("plan")
	if !strings.Contains(h.m.OptionsProblem(), "ERASE") {
		t.Fatalf("problem %q", h.m.OptionsProblem())
	}
	h.m.Format = "ERASE"
	h.act("plan")
	if !f.planReqs[0].Choices.Wipe {
		t.Fatal("ERASE asks for the formatting plan")
	}
	if h.m.Word != "ERASE" {
		t.Fatalf("a formatting plan is confirmed with ERASE, not %q", h.m.Word)
	}
	h.m.Typed = "yes"
	h.cannot("start")
	h.m.Typed = "ERASE"
	h.can("start")
}

func TestOtherSettingsAreCheckedAndSent(t *testing.T) {
	f := newFake()
	f.planned = []*service.Planned{{Record: planRecord("rec4", "tf", &txn.Plan{Target: "/dev/block/mmcblk1p1"})}}
	h := newHarness(t, f)
	h.act("purpose:other")
	h.m.SSID = "我的热点"
	h.cannot("plan")
	if !strings.Contains(h.m.OptionsProblem(), "needs its key") {
		t.Fatalf("problem %q", h.m.OptionsProblem())
	}
	h.m.Key = "short"
	h.cannot("plan")
	h.m.Key = "long enough key"
	h.m.APN = "bad apn!"
	h.cannot("plan")
	h.m.APN = "cmnet"
	h.act("plan")
	req := f.planReqs[0]
	if req.Choices.HotspotSSID != "我的热点" || req.HotspotKey == nil || *req.HotspotKey != "long enough key" ||
		req.Choices.APN != "cmnet" {
		t.Fatalf("plan request %+v", req)
	}
	if strings.Contains(req.Choices.HotspotSSID+req.Choices.APN, "long enough key") {
		t.Fatal("the hotspot key is never a choice (D28)")
	}
	if h.m.Word != "ERASE" {
		t.Fatalf("a TF card is confirmed with ERASE, not %q", h.m.Word)
	}
}

func TestExtensionsOneOfEachGroupAndNoNameBeforeImport(t *testing.T) {
	f := newFake()
	f.imported = []service.Imported{imported("proxy-a", "proxy"), imported("proxy-b", "proxy"), imported("tool", "")}
	f.planned = []*service.Planned{{Record: installPlan("rec5")}}
	h := newHarness(t, f)
	h.act("purpose:install")
	if groups, _ := h.m.ExtensionGroups(); len(groups) != 0 {
		t.Fatal("no extension before an import")
	}
	h.cannot("import-ext", "clear-ext")
	h.m.ExtPath = "/downloads/fusion-extensions-bundle.zip"
	h.m.AllowUnsignedExt = true
	h.act("import-ext")
	if got := f.called("ImportExtensions"); len(got) != 1 || got[0] != "ImportExtensions /downloads/fusion-extensions-bundle.zip true" {
		t.Fatalf("import %v", got)
	}
	if got := f.called("SelectPackage"); len(got) != 1 {
		t.Fatalf("the import checks against the package selected for the device: %v", got)
	}
	groups, members := h.m.ExtensionGroups()
	if len(groups) != 2 || len(members["proxy"]) != 2 {
		t.Fatalf("groups %v", groups)
	}
	h.act("ext:proxy-a")
	h.act("ext:proxy-b")
	h.act("ext:tool")
	if h.m.Selected["proxy-a"] || !h.m.Selected["proxy-b"] || !h.m.Selected["tool"] {
		t.Fatalf("one of each group: %v", h.m.Selected)
	}
	h.act("ext-none:proxy")
	h.act("ext:proxy-a")
	h.act("plan")
	got := f.planReqs[0].Choices
	if strings.Join(got.Extensions, ",") != "/ext/proxy-a.zip,/ext/tool.zip" || len(got.ExtensionIDs) != 0 || !got.AllowUnsignedExtensions {
		t.Fatalf("plan extensions %+v", got)
	}
	// texts name no extension: names come only from imported packages
	for _, table := range []map[string]string{zh, en} {
		for key, text := range table {
			for _, name := range []string{"PassWall", "OpenClash", "Nikki", "HomeProxy", "sing-box", "mihomo"} {
				if strings.Contains(strings.ToLower(text), strings.ToLower(name)) {
					t.Errorf("text %s names the extension %s", key, name)
				}
			}
		}
	}
}

// A bundle's packages are offered like package files (D66); the plan names the bundle once and the ids
// chosen from it, and a later import sends the bundle again, not each of its packages.
func TestBundlePackagesAreChosenByID(t *testing.T) {
	const bundle = "/downloads/fusion-extensions-bundle.zip"
	f := newFake()
	f.imported = []service.Imported{bundled("proxy-a", "proxy", bundle), bundled("proxy-b", "proxy", bundle)}
	f.planned = []*service.Planned{{Record: installPlan("rec6")}}
	h := newHarness(t, f)
	h.act("purpose:install")
	h.m.ExtPath = bundle
	h.act("import-ext")
	f.imported = append(f.imported, imported("tool", ""))
	h.m.ExtPath = "/ext/tool.zip"
	h.act("import-ext")
	if got := f.called("ImportExtensions"); len(got) != 2 || got[1] != "ImportExtensions "+bundle+",/ext/tool.zip false" {
		t.Fatalf("import %v", got)
	}
	h.act("ext:proxy-b")
	h.act("ext:tool")
	h.act("plan")
	got := f.planReqs[0].Choices
	if strings.Join(got.Extensions, ",") != bundle+",/ext/tool.zip" || strings.Join(got.ExtensionIDs, ",") != "proxy-b" ||
		got.AllowUnsignedExtensions {
		t.Fatalf("plan extensions %+v", got)
	}
}

func TestUnfinishedOperationBlocksANewOne(t *testing.T) {
	f := newFake()
	f.records = []*txn.Record{record("r1", "cancelled", "backup", "part"), record("r2", "waiting_user", "magisk", "part")}
	h := newHarness(t, f)
	h.act("purpose:install")
	h.act("plan")
	h.banner("error", "not finished")
	h.banner("error", "r2")
	if len(f.called("Plan")) != 0 || len(f.called("SelectPackage")) != 0 {
		t.Fatal("nothing is planned while an operation is unfinished")
	}
}

func TestNotReadyAndroidAndUnauthorizedDeviceAreRefused(t *testing.T) {
	f := newFake()
	f.probe = &txn.Device{Serial: "SER0001234", Readiness: "magisk"}
	h := newHarness(t, f)
	h.act("purpose:install")
	h.act("plan")
	h.banner("error", "Android is not ready (magisk)")
	if len(f.called("Plan")) != 0 {
		t.Fatal("no plan before Android is ready")
	}
	f.devices = []adb.Device{{Serial: "SER0001234", State: "unauthorized"}}
	h.act("refresh")
	h.act("plan")
	h.banner("error", "not an authorized Android device")
}

func TestUninstallFollowsOfflineRemovalAndReconnectsWireless(t *testing.T) {
	f := newFake()
	f.devices = []adb.Device{{Serial: "192.168.0.1:5555", State: "device", Wireless: true}}
	f.probe.UserdataBytes = 16 << 30
	removal := planRecord("rm1", "uninstall", &txn.Plan{Target: "/dev/block/mmcblk0p40", OpenWrtBytes: 4 << 30,
		AndroidBytes: 20 << 30, PreviousAndroidBytes: ref(int64(16 << 30)), DataAction: "grow-android-f2fs"})
	f.planned = []*service.Planned{{Record: removal}}
	h := newHarness(t, f)
	h.act("purpose:uninstall")
	h.act("plan")
	h.screen(ScreenPlan)
	if h.m.Title() != "Confirm the removal plan" || h.m.Word != "yes" {
		t.Fatalf("title %q, word %q", h.m.Title(), h.m.Word)
	}
	if !strings.Contains(strings.Join(h.m.Lines, "\n"), "grows 16.00 GiB → 20.00 GiB") {
		t.Fatalf("lines %v", h.m.Lines)
	}
	h.m.Typed = "yes"
	h.act("start")
	run := planRecord("rm1", "uninstall", removal.Plan)
	run.Status, run.Stage = "waiting_device", "uninstall_offline"
	run.Uninstall = &txn.Uninstall{Armed: true}
	h.emit(run)
	if h.m.Title() != "Waiting for offline removal and Android" || !h.m.WaitingForAndroid() {
		t.Fatalf("title %q", h.m.Title())
	}
	h.can("connect", "pause")
	if !strings.Contains(h.m.WaitingHelp(), "offline removal") {
		t.Fatalf("help %q", h.m.WaitingHelp())
	}
	before := len(f.called("ConnectADB"))
	h.advance(21 * time.Second)
	h.settle()
	if got := f.called("ConnectADB"); len(got) != before+1 || got[len(got)-1] != "ConnectADB 192.168.0.1:5555" {
		t.Fatalf("the wireless device is reconnected every 20 s while the device restarts: %v", got)
	}
	h.settle()
	if got := f.called("ConnectADB"); len(got) != before+1 {
		t.Fatalf("not again before 20 s: %v", got)
	}
	done := planRecord("rm1", "uninstall", removal.Plan)
	done.Status, done.Stage, done.Revision = "completed", "complete", run.Revision
	done.Result = map[string]any{"filesystem_bytes": int64(20 << 30)}
	f.setAlive(false)
	h.emit(done)
	if h.m.Title() != "OpenWrt removed and capacity verified" {
		t.Fatalf("title %q", h.m.Title())
	}
}

func TestPauseAndRetryAfterCancellation(t *testing.T) {
	f := newFake()
	f.planned = []*service.Planned{{Record: installPlan("rec6")}}
	h := newHarness(t, f)
	h.act("purpose:install")
	h.act("plan")
	h.m.Typed = "yes"
	h.act("start")
	h.act("pause")
	h.banner("info", "next safe point")
	cancelled := installPlan("rec6")
	cancelled.Status, cancelled.Stage = "cancelled", "backup"
	f.setAlive(false)
	h.emit(cancelled)
	h.banner("info", "Stopped at a safe point")
	h.can("retry", "home")
	h.cannot("pause")
	h.act("retry")
	if r := f.runReqs[len(f.runReqs)-1]; r.ID != "rec6" || r.Start || r.Path != "/cache/mu300" {
		t.Fatalf("retry request %+v", r)
	}
	h.can("pause")
}

func TestWorkerEndingWithoutFinalStateOffersRetry(t *testing.T) {
	f := newFake()
	f.planned = []*service.Planned{{Record: installPlan("rec7")}}
	h := newHarness(t, f)
	h.act("purpose:install")
	h.act("plan")
	h.m.Typed = "yes"
	h.act("start")
	run := installPlan("rec7")
	run.Status, run.Stage = "running", "backup"
	h.emit(run)
	f.setAlive(false)
	h.settle()
	if !h.m.Stopped {
		t.Fatal("the stopped worker is noticed")
	}
	h.can("retry", "home")
}

func TestFailedRecordRetryRules(t *testing.T) {
	f := newFake()
	failed := record("f1", "failed", "transfer_install", "part")
	failed.Error = map[string]any{"code": "operation_failed", "message": "write failed", "retryable": true}
	fatal := record("f2", "failed", "transfer_install", "part")
	fatal.Error = map[string]any{"code": "recovery_required", "message": "GPT damaged", "retryable": false}
	plan := installPlan("p1")
	f.records = []*txn.Record{failed, fatal, plan}
	h := newHarness(t, f)
	h.act("purpose:resume")
	h.screen(ScreenResume)
	var ids []string
	for _, r := range h.m.Resumable() {
		ids = append(ids, r.ID)
	}
	if strings.Join(ids, ",") != "f1,f2" {
		t.Fatalf("resumable %v: a plan never confirmed is not continued", ids)
	}
	h.act("continue:f2")
	h.banner("error", "cannot be retried")
	if len(f.runReqs) != 0 {
		t.Fatal("a failure that cannot be retried is not run")
	}
	h.m.ReconnectSerial = "SER0001234"
	h.act("continue:f1")
	r := f.runReqs[0]
	if r.ID != "f1" || r.Start || r.Path != "/cache/mu300" || r.Serial != "SER0001234" {
		t.Fatalf("resume request %+v", r)
	}
	h.screen(ScreenProgress)
	h.can("pause")
	if !strings.Contains(strings.Join(h.m.Log, "\n"), "Continuing: f1") {
		t.Fatalf("log %v", h.m.Log)
	}
}

func TestOnlineFallbackDecisionLeadsToEraseReview(t *testing.T) {
	f := newFake()
	waiting := installPlan("of1")
	waiting.Status, waiting.Stage = "waiting_user", "online_fallback"
	waiting.OnlineFallback = &txn.Offer{State: "awaiting", Nonce: "n1", Reason: "the kernel cannot shrink F2FS"}
	f.records = []*txn.Record{waiting}
	replanned := installPlan("of1")
	replanned.Plan.Wipe, replanned.Plan.ShrinkStrategy = true, "format"
	replanned.Choices.Wipe = true
	replanned.OnlineFallback = &txn.Offer{State: "confirmed", Nonce: "n1", Reason: "the kernel cannot shrink F2FS"}
	replanned.Revision = 5
	f.fallback = replanned
	h := newHarness(t, f)
	h.act("purpose:resume")
	h.act("continue:of1")
	if len(f.runReqs) != 0 {
		t.Fatal("a pending decision is answered, not run")
	}
	h.screen(ScreenProgress)
	if h.m.Dialog() != "decision" || h.m.DecisionKind() != "online_fallback" {
		t.Fatalf("dialog %q kind %q", h.m.Dialog(), h.m.DecisionKind())
	}
	h.cannot("decision-accept", "retry", "home")
	h.act("decision-later")
	h.can("decision-reopen", "home")
	h.act("decision-reopen")
	h.m.DecisionTyped = "yes"
	h.act("decision-accept")
	if got := f.called("OnlineFallback"); len(got) != 1 || got[0] != "OnlineFallback of1 n1" {
		t.Fatalf("fallback calls %v", got)
	}
	h.screen(ScreenPlan)
	if h.m.Word != "ERASE" {
		t.Fatalf("the erase-data plan is confirmed with ERASE, not %q", h.m.Word)
	}
	h.m.Typed = "ERASE"
	h.act("start")
	if r := f.runReqs[0]; !r.Start || !r.Confirmed || r.ID != "of1" {
		t.Fatalf("run %+v", r)
	}
}

func TestExpandResetDecisionAfterTheWorkerStops(t *testing.T) {
	f := newFake()
	expansion := planRecord("ex1", "expand", &txn.Plan{Target: "userdata", AndroidBytes: 24 << 30,
		PreviousAndroidBytes: ref(int64(20 << 30))})
	expansion.Status, expansion.Stage = "failed", "expand_offline"
	expansion.Error = map[string]any{"message": "device restarted", "retryable": true}
	f.records = []*txn.Record{expansion}
	reset := planRecord("ex1", "expand", &txn.Plan{Target: "userdata", Wipe: true, AndroidBytes: 24 << 30,
		PreviousAndroidBytes: ref(int64(20 << 30))})
	reset.Revision = 9
	f.fallback = reset
	h := newHarness(t, f)
	h.act("purpose:resume")
	h.act("continue:ex1")
	h.screen(ScreenProgress)
	offered := planRecord("ex1", "expand", expansion.Plan)
	offered.Status, offered.Stage, offered.Revision = "waiting_user", "expand_format", 3
	offered.Expand = &txn.Expand{Committed: true, ResetOffer: &txn.Offer{State: "awaiting", Nonce: "x1", Reason: "growth unconfirmed"}}
	h.emit(offered)
	if h.m.Dialog() != "" {
		t.Fatal("no dialog while the worker runs")
	}
	f.setAlive(false)
	h.settle()
	if h.m.Dialog() != "decision" || h.m.DecisionKind() != "expand_reset" {
		t.Fatalf("dialog %q kind %q", h.m.Dialog(), h.m.DecisionKind())
	}
	h.m.DecisionTyped = "yes"
	h.act("decision-accept")
	if got := f.called("ExpandReset"); len(got) != 1 || got[0] != "ExpandReset ex1 x1" {
		t.Fatalf("reset calls %v", got)
	}
	h.screen(ScreenPlan)
	if h.m.Word != "ERASE" || !strings.Contains(strings.Join(h.m.Lines, "\n"), "erases Android's data") {
		t.Fatalf("word %q lines %v", h.m.Word, h.m.Lines)
	}
}

func TestCloseDuringOperationWaitsForTheSafePoint(t *testing.T) {
	f := newFake()
	f.planned = []*service.Planned{{Record: installPlan("rec8")}}
	h := newHarness(t, f)
	if !h.m.RequestClose() {
		t.Fatal("nothing runs: the window closes at once")
	}
	h.act("purpose:install")
	h.act("plan")
	h.m.Typed = "yes"
	h.act("start")
	if h.m.RequestClose() {
		t.Fatal("an operation runs: the window asks first")
	}
	if h.m.Dialog() != "close-operation" {
		t.Fatalf("dialog %q", h.m.Dialog())
	}
	h.cannot("pause", "home")
	h.act("close-keep")
	if h.m.Dialog() != "" || h.m.Closing {
		t.Fatal("keep running")
	}
	h.m.RequestClose()
	h.act("close-safe")
	if len(f.called("Cancel")) != 1 {
		t.Fatal("closing asks the engine to stop at its next safe point")
	}
	if h.m.ShouldClose || h.m.RequestClose() {
		t.Fatal("the window stays until the engine reaches the safe point")
	}
	f.setAlive(false)
	h.settle()
	if !h.m.ShouldClose || !h.m.RequestClose() {
		t.Fatal("the safe point was reached: the window closes")
	}
	if h.m.ExitCode != 3 {
		t.Fatalf("exit code %d: a paused operation is the command line's 3", h.m.ExitCode)
	}
}

func TestUpdateOverSSHWithHostKeyAndTypedYes(t *testing.T) {
	f := newFake()
	f.remote = func(req RemoteRequest, ui RemoteUI) error {
		password, _ := ui.Password("SSH password")
		if password != "wrong" {
			return errors.New("first password " + password)
		}
		ui.Say("Wrong password, try again / 密码错误，请重试")
		password, _ = ui.Password("SSH password")
		if password != "right" {
			return errors.New("second password " + password)
		}
		ui.Say("Installed / 当前版本: fusion-1.1.0")
		ui.Say("Update to / 升级到: fusion-1.2.0")
		if answer, _ := ui.Confirm("Type yes"); answer != "yes" {
			return update.ErrDeclined
		}
		ui.Say("Updated to fusion-1.2.0 / 已升级到 fusion-1.2.0")
		return nil
	}
	h := newHarness(t, f)
	h.act("purpose:update")
	h.screen(ScreenRemote)
	if h.m.Remote.Host != "192.168.77.1" {
		t.Fatalf("host %q", h.m.Remote.Host)
	}
	h.cannot("remote-connect")
	h.m.Remote.Password = "wrong"
	h.m.Remote.ExtPath = "/ext/proxy-a.zip"
	h.act("remote-ext-add")
	h.act("remote-connect")
	if h.m.Dialog() != "remote-key" {
		t.Fatalf("dialog %q", h.m.Dialog())
	}
	if len(f.called("Remote")) != 0 {
		t.Fatal("nothing logs in before the host key is accepted")
	}
	h.act("remote-trust")
	if h.m.Dialog() != "remote-password" || h.m.Remote.Password != "" {
		t.Fatalf("dialog %q: a wrong password is asked again", h.m.Dialog())
	}
	h.cannot("remote-password", "home")
	h.m.Remote.Password = "right"
	h.act("remote-password")
	if h.m.Dialog() != "remote-confirm" {
		t.Fatalf("dialog %q", h.m.Dialog())
	}
	if req := f.remoteReq; req.Fingerprint != "ab12" || req.Host != "192.168.77.1" || req.Mode != "update" ||
		strings.Join(req.Extensions, ",") != "/ext/proxy-a.zip" {
		t.Fatalf("remote request %+v", req)
	}
	if h.m.RequestClose() != true {
		t.Fatal("before the typed yes nothing changed: the window may close")
	}
	h.cannot("remote-start")
	h.m.Remote.Typed = "yes"
	h.act("remote-start")
	h.screen(ScreenRemote)
	if h.m.Remote.Phase != "done" || h.m.Remote.Password != "" {
		t.Fatalf("phase %q (the password is not kept)", h.m.Remote.Phase)
	}
	if !strings.Contains(strings.Join(h.m.Remote.Lines, "\n"), "Updated to fusion-1.2.0") {
		t.Fatalf("lines %v", h.m.Remote.Lines)
	}
	h.can("home")
}

func TestRollbackDeclinedAndHostKeyRejected(t *testing.T) {
	f := newFake()
	f.remote = func(req RemoteRequest, ui RemoteUI) error {
		ui.Password("p")
		if answer, _ := ui.Confirm("Type yes"); answer != "yes" {
			return update.ErrDeclined
		}
		return nil
	}
	h := newHarness(t, f)
	h.act("purpose:rollback")
	h.m.Remote.Password = "pw"
	h.cannot("remote-ext-add")
	h.act("remote-connect")
	h.act("remote-reject")
	h.banner("info", "host key was not confirmed")
	if len(f.called("Remote")) != 0 {
		t.Fatal("a rejected key logs in nowhere")
	}
	h.m.Remote.Password = "pw"
	h.act("remote-connect")
	h.act("remote-trust")
	h.act("remote-cancel")
	if h.m.Remote.Phase != "declined" {
		t.Fatalf("phase %q", h.m.Remote.Phase)
	}
	h.banner("info", "nothing was changed")
}

func TestCloseDuringConfirmedRemoteSession(t *testing.T) {
	f := newFake()
	release := make(chan struct{})
	f.remote = func(req RemoteRequest, ui RemoteUI) error {
		ui.Password("p")
		ui.Confirm("Type yes")
		<-release
		return nil
	}
	h := newHarness(t, f)
	h.act("purpose:update")
	h.m.Remote.Password = "pw"
	h.act("remote-connect")
	h.act("remote-trust")
	h.m.Remote.Typed = "yes"
	h.m.Act("remote-start")
	h.m.Pump()
	if h.m.RequestClose() {
		t.Fatal("a confirmed update runs on the device: the window asks")
	}
	if h.m.Dialog() != "close-remote" {
		t.Fatalf("dialog %q", h.m.Dialog())
	}
	h.m.Act("close-remote")
	if !h.m.ShouldClose {
		t.Fatal("closing anyway is the user's choice")
	}
	close(release)
	h.settle()
}

func TestRecordManager(t *testing.T) {
	f := newFake()
	idle, _ := DecodeSnapshot(txn.Public(record("e1", "completed", "complete", "part")))
	busy, _ := DecodeSnapshot(txn.Public(record("e2", "running", "backup", "part")))
	f.entries = []RecordEntry{{Record: idle, Bytes: 3 << 20, Files: 4}, {Record: busy, Bytes: 1 << 20, Files: 1, Running: true}}
	h := newHarness(t, f)
	h.act("purpose:records")
	h.screen(ScreenRecords)
	if len(h.m.Entries) != 2 || h.m.TotalBytes() != 4<<20 {
		t.Fatalf("entries %d, %d bytes", len(h.m.Entries), h.m.TotalBytes())
	}
	h.can("export:e1", "delete:e1", "diagnostics:e1", "diagnostics:e2", "records-refresh", "home")
	h.cannot("export:e2", "delete:e2", "records-import")

	h.act("export:e1")
	if h.m.Dialog() != "export" || !strings.HasSuffix(h.m.ExportPath, "Fusion-record-U30 Air-e1.zip") {
		t.Fatalf("dialog %q path %q", h.m.Dialog(), h.m.ExportPath)
	}
	h.m.ExportPath = "/tmp/out.zip"
	h.act("export-confirm")
	if got := f.called("Export"); len(got) != 1 || got[0] != "Export e1 /tmp/out.zip" {
		t.Fatalf("export %v", got)
	}
	h.banner("success", "/tmp/out.zip")

	h.act("delete:e1")
	h.cannot("delete-confirm")
	h.m.DeleteChecked = true
	h.act("delete-confirm")
	if got := f.called("Delete"); len(got) != 1 || got[0] != "Delete e1" {
		t.Fatalf("delete %v", got)
	}
	if len(h.m.Entries) != 1 || h.m.Entries[0].Record.ID != "e2" {
		t.Fatalf("entries after delete %v", h.m.Entries)
	}

	h.act("diagnostics:e2")
	if h.m.Clipboard != "diagnostics of e2" {
		t.Fatalf("clipboard %q", h.m.Clipboard)
	}
	h.m.ImportPath = "/backups/extracted"
	h.act("records-import")
	if got := f.called("Import"); len(got) != 1 || got[0] != "Import /backups/extracted" {
		t.Fatalf("import %v", got)
	}
	if h.m.record("imported") == nil {
		t.Fatal("the imported record is listed")
	}
}

func TestLanguageSwitchAndSystemLocales(t *testing.T) {
	f := newFake()
	h := newHarness(t, f)
	if h.m.Title() != "What would you like to do?" {
		t.Fatalf("title %q", h.m.Title())
	}
	if got := h.m.Banner.In(h.m.Lang); got != "Device list refreshed" {
		t.Fatalf("banner %q", got)
	}
	h.act("lang")
	if h.m.Title() != "你想做什么？" || h.m.Lang != Chinese {
		t.Fatalf("title %q", h.m.Title())
	}
	if got := h.m.Banner.In(h.m.Lang); got != "设备列表已刷新" {
		t.Fatalf("the installer's own message follows the language: %q", got)
	}
	engine := &Banner{Kind: "error", Text: "Incompatible package / 安装包不兼容"}
	if engine.In(English) != engine.Text {
		t.Fatal("an engine message stays as the engine wrote it")
	}
	for locale, want := range map[string]Lang{"zh-CN": Chinese, "zh_TW.UTF-8": Chinese, "en-US": English, "de_DE": English, "": English} {
		if got := languageOf(locale); got != want {
			t.Errorf("%q: %s, want %s", locale, got, want)
		}
	}
}

func TestEngineErrorsAreShownNotHidden(t *testing.T) {
	f := newFake()
	f.err["SelectPackage"] = errors.New("Incompatible package / 安装包不兼容")
	h := newHarness(t, f)
	h.act("purpose:install")
	h.act("plan")
	h.banner("error", "Incompatible package")
	h.screen(ScreenOptions)
	h.act("dismiss")
	if h.m.Banner != nil {
		t.Fatal("dismissed")
	}
}

func TestDurations(t *testing.T) {
	m := NewModel(newFake(), Chinese, Config{})
	for seconds, want := range map[int]string{5: "5 秒", 75: "1 分 15 秒", 3720: "1 小时 2 分"} {
		if got := m.Duration(seconds); got != want {
			t.Errorf("%d: %q, want %q", seconds, got, want)
		}
	}
}

// A removal's plan lists what earlier installers left on Android, cleared once Android is verified
// (INSTALLER-MIGRATION 7.4, G9c-1).
func TestRemovalPlanListsLeftovers(t *testing.T) {
	f := newFake()
	plan := &txn.Plan{Method: "uninstall", Target: "mmcblk0p76", OpenWrtBytes: 4 << 30, AndroidBytes: 20 << 30,
		Leftovers: []txn.Leftover{{Kind: "module", Path: "mu300_linux_switch"},
			{Kind: "file", Path: "/data/adb/mu300-linux-password.txt"}}}
	f.planned = []*service.Planned{{Record: planRecord("rec1", "uninstall", plan)}}
	h := newHarness(t, f)
	h.act("purpose:uninstall")
	h.act("plan")
	h.screen(ScreenPlan)
	text := strings.Join(h.m.Lines, "\n")
	if !strings.Contains(text, "mu300_linux_switch") || !strings.Contains(text, "/data/adb/mu300-linux-password.txt") ||
		len(h.m.Lines) != 5 {
		t.Fatalf("plan lines %q", h.m.Lines)
	}
}

// Upstream's root lies after userdata outside any partition, so the plan's target is the whole disk: the plan
// names the area and where it starts, not "partition mmcblk0" (U30 Air with the upstream mu300-linux).
func TestRemovalPlanNamesAnUpstreamArea(t *testing.T) {
	offset := int64(26638024704)
	for _, region := range []bool{true, false} {
		f := newFake()
		plan := &txn.Plan{Method: "uninstall", Target: "mmcblk0p76", OpenWrtBytes: 4 << 30, AndroidBytes: 20 << 30}
		if region {
			plan.Target, plan.RootLayout, plan.RootOffsetBytes = "mmcblk0", "mu300-upstream-region-v1", &offset
		}
		f.planned = []*service.Planned{{Record: planRecord("rec1", "uninstall", plan)}}
		h := newHarness(t, f)
		h.act("purpose:uninstall")
		h.act("plan")
		h.screen(ScreenPlan)
		first := h.m.Lines[0]
		want := "Remove OpenWrt partition mmcblk0p76 (4.00 GiB)"
		if region {
			want = "Remove the OpenWrt area an earlier installer put on mmcblk0 at 24.81 GiB (4.00 GiB)"
		}
		if first != want {
			t.Errorf("region %v: %q, want %q", region, first, want)
		}
	}
}

// A completed removal of upstream's or a third party's installation is the first half of a migration:
// its snapshot says so, and the install page is one step away; this project's own removal is not one.
func TestMigrationRemovalLeadsToInstall(t *testing.T) {
	for source, migrated := range map[string]bool{"upstream": true, "third-party": true, "fusion": false} {
		r := record("rec1", "completed", "complete", "uninstall")
		r.Uninstall = &txn.Uninstall{InstallationEvidence: &txn.InstallationProof{Version: 2, Source: source}}
		s, err := DecodeSnapshot(txn.Public(r))
		if err != nil {
			t.Fatal(err)
		}
		if s.Migrated() != migrated {
			t.Errorf("%s: migrated %v", source, s.Migrated())
		}
	}
	if (&Snapshot{}).Migrated() {
		t.Error("a snapshot without a removal migrated")
	}
}

// TestPanickingTaskEndsItsBusy: a backend call that panics in a task of the user's leaves an error, not a
// window that refuses every action until it is restarted (Busy stayed raised after the panic was reported).
func TestPanickingTaskEndsItsBusy(t *testing.T) {
	f := newFake()
	h := newHarness(t, f)
	f.mu.Lock()
	f.panics = map[string]any{"Devices": "boom"}
	f.mu.Unlock()
	h.act("refresh")
	if h.m.Busy != 0 {
		t.Fatalf("Busy is %d after a refresh that panicked", h.m.Busy)
	}
	if h.m.Banner == nil || h.m.Banner.Kind != "error" || !strings.Contains(h.m.Banner.Text, "boom") {
		t.Fatalf("banner %+v", h.m.Banner)
	}
	f.mu.Lock()
	f.panics = nil
	f.mu.Unlock()
	h.can("refresh", "purpose:install", "purpose:records")
}
