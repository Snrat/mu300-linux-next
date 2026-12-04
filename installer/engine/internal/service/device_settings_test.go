package service

import (
	"reflect"
	"testing"
)

// hotspotHost records the hotspot decisions; nothing else of Host is used by settings().
type hotspotHost struct {
	Host
	noted []Hotspot
}

func (h *hotspotHost) NoteHotspot(p Hotspot) error {
	h.noted = append(h.noted, p)
	return nil
}

// A hotspot the user named and an APN go into the settings file as given (D28), with no device query:
// hotspot_plan's user branch.
func TestSettingsOfAUserHotspot(t *testing.T) {
	host := &hotspotHost{}
	a := &Android{Host: host, Profile: "u30air", Model: "MU300",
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
	noted := []Hotspot{{Source: "user", SSID: "Café net", Key: "it's a key", Model: "U30Air"}}
	if !reflect.DeepEqual(host.noted, noted) {
		t.Fatalf("%+v", host.noted)
	}
	// the M3 variant keeps its marker with a named hotspot
	a.Model, a.Args.APN, a.Args.GrowFS = "MU5352", "", false
	if got, err = a.settings(2048, "part", "6.18.54"); err != nil {
		t.Fatal(err)
	}
	want = "IMAGE_MIB=2048\nDESKTOP_MODE=part\nKERNEL=6.18.54\nSSID='Café net'\nWIFI_KEY='it'\"'\"'s a key'\n" +
		"DEVICE_MODEL=m3\nAPN=''\nPWHASH=''\nGROW_FS=0\n"
	if got != want || host.noted[1].Model != "M3" || host.noted[1].Generated {
		t.Fatalf("%q %+v", got, host.noted[1])
	}
}
