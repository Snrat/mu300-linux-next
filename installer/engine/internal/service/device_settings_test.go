package service

import (
	"reflect"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// settingsContext is an operation on a fresh record, for settings(), which notes the hotspot decision there.
func settingsContext(t *testing.T) *txn.Context {
	t.Helper()
	store, err := txn.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	r, err := store.Create(txn.Package{Adapter: "mu300"}, txn.Device{Serial: "S1", Readiness: "android_boot"}, txn.Choices{Method: "tf"}, map[string]any{})
	if err != nil {
		t.Fatal(err)
	}
	return &txn.Context{Store: store, Record: r}
}

// A hotspot the user named and an APN go into the settings file as given (D28), with no device query:
// hotspot_plan's user branch.
func TestSettingsOfAUserHotspot(t *testing.T) {
	ctx := settingsContext(t)
	a := &Android{ctx: ctx, Profile: "u30air", Model: "MU300",
		Args: Args{SSID: "Café net", WifiKey: "it's a key", APN: "cmnet", GrowFS: true}}
	got, err := a.settings(2048, "sd", "6.18.54")
	if err != nil {
		t.Fatal(err)
	}
	want := "IMAGE_MIB=2048\nDESKTOP_MODE=sd\nKERNEL=6.18.54\nSSID='Café net'\nWIFI_KEY='it'\"'\"'s a key'\n" +
		"DEVICE_MODEL=''\nAPN=cmnet\nPWHASH=''\nGROW_FS=1\n"
	if got != want {
		t.Fatalf("%q", got)
	}
	noted := map[string]any{"source": "user", "ssid": "Café net", "model": "U30Air"}
	if !reflect.DeepEqual(ctx.Record.Data["hotspot"], noted) || ctx.Record.Data["secrets"] != nil {
		t.Fatalf("%+v %+v", ctx.Record.Data["hotspot"], ctx.Record.Data["secrets"])
	}
	// the M3 variant keeps its marker with a named hotspot
	a.Model, a.Args.APN, a.Args.GrowFS = "MU5352", "", false
	if got, err = a.settings(2048, "part", "6.18.54"); err != nil {
		t.Fatal(err)
	}
	want = "IMAGE_MIB=2048\nDESKTOP_MODE=part\nKERNEL=6.18.54\nSSID='Café net'\nWIFI_KEY='it'\"'\"'s a key'\n" +
		"DEVICE_MODEL=m3\nAPN=''\nPWHASH=''\nGROW_FS=0\n"
	if hotspot := ctx.Record.Data["hotspot"].(map[string]any); got != want || hotspot["model"] != "M3" ||
		ctx.Record.Data["secrets"] != nil {
		t.Fatalf("%q %+v", got, hotspot)
	}
}
