package service

import (
	"crypto/rand"
	"fmt"
	"math/big"
	"regexp"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
)

// The default hotspot (desktop/installer.py): Android's own hotspot name and password when they can be
// read; otherwise <ModelName>-<last 4 hex digits of the wlan0 MAC> and a random 12-character password.

// HotspotKeyChars is hotspot-start's alphabet, without I O l 0 1.
var hotspotModels = map[string]string{"f50": "F50", "v50": "V50", "u30air": "U30Air", "u30pro": "U30Pro", "f50pro": "F50Pro"}

// androidSoftAP prints Android's hotspot name when the device-side import can use it (a name and a
// password of 8 or more characters). Only the name leaves the device.
// The same reading as in desktop/android-image.sh: &amp; is decoded last, so that "&lt;" in a name stays.
const androidSoftAP = `X=/data/misc/apexdata/com.android.wifi/WifiConfigStoreSoftAp.xml
xml_text() { sed "s/&lt;/</g; s/&gt;/>/g; s/&quot;/\"/g; s/&apos;/'/g; s/&amp;/\&/g"; }
ssid=$(sed -n 's/.*<string name="WifiSsid">&quot;\(.*\)&quot;<\/string>.*/\1/p; s/.*<string name="WifiSsid">\([^&<]*\)<\/string>.*/\1/p' $X 2>/dev/null | head -1 | xml_text)
psk=$(sed -n 's/.*<string name="Passphrase">\(.*\)<\/string>.*/\1/p' $X 2>/dev/null | head -1 | xml_text)
[ -n "$ssid" ] && [ ${#psk} -ge 8 ] && printf '%s' "$ssid"
true`

var (
	keyPattern = regexp.MustCompile(`^[` + HotspotKeyChars + `]{12}$`)
	macPattern = regexp.MustCompile(`^([0-9a-f]{2}:){5}[0-9a-f]{2}$`)
)

// Hotspot is the hotspot decision of one installation.
type Hotspot struct {
	Source      string // "user", "android" or "generated"
	SSID        string
	SSIDPattern string // generated only: how the first boot names it without a MAC
	Key         string
	Generated   bool
	Model       string
	Marker      string
}

func hotspotKey() string {
	var b strings.Builder
	limit := big.NewInt(int64(len(HotspotKeyChars)))
	for i := 0; i < 12; i++ {
		n, err := rand.Int(rand.Reader, limit)
		if err != nil {
			panic(err)
		}
		b.WriteByte(HotspotKeyChars[n.Int64()])
	}
	return b.String()
}

// hotspotModel is the device's model name and marker: M3 is the MU5352 variant of the U30 Air board, M3 Pro
// the MU5358E variant of the U30 Pro board (without a screen: its marker keeps the screen services off).
func hotspotModel(profile, model string) (string, string, error) {
	name, ok := hotspotModels[profile]
	if !ok {
		return "", "", fault.New(fault.Invalid, "%s", "No hotspot model name for profile "+profile)
	}
	variants := map[string][3]string{"u30air": {"MU5352", "M3", "m3"}, "u30pro": {"MU5358E", "M3Pro", "m3pro"}}
	if v, ok := variants[profile]; ok {
		for _, line := range sh.Lines(model) {
			if strings.ToUpper(strings.TrimSpace(line)) == v[0] {
				return v[1], v[2], nil
			}
		}
	}
	return name, "", nil
}

// hotspotPlan decides the hotspot (hotspot_plan): the name and password the user chose (D28), the
// imported Android hotspot, or a generated one. A generated password is the plan's when it has the
// right form, so a resumed installation keeps the one it showed.
func (a *Android) hotspotPlan() (Hotspot, error) {
	name, marker, err := hotspotModel(a.Profile, a.Model)
	if err != nil {
		return Hotspot{}, err
	}
	if a.Args.SSID != "" {
		return Hotspot{Source: "user", SSID: a.Args.SSID, Key: a.Args.WifiKey, Model: name, Marker: marker}, nil
	}
	imported, err := a.Shell(androidSoftAP, true)
	if err != nil {
		return Hotspot{}, err
	}
	if imported = strings.TrimSpace(imported); imported != "" {
		return Hotspot{Source: "android", SSID: imported, Model: name, Marker: marker}, nil
	}
	mac, err := a.Shell("cat /sys/class/net/wlan0/address 2>/dev/null; true", true)
	if err != nil {
		return Hotspot{}, err
	}
	mac, mac4 := strings.ToLower(strings.TrimSpace(mac)), ""
	if macPattern.MatchString(mac) {
		digits := strings.ReplaceAll(mac, ":", "")
		mac4 = strings.ToUpper(digits[len(digits)-4:])
	}
	key := a.Args.WifiKey
	if !keyPattern.MatchString(key) {
		key = hotspotKey()
	}
	ssid := ""
	if mac4 != "" {
		ssid = name + "-" + mac4
	}
	return Hotspot{Source: "generated", SSID: ssid, SSIDPattern: name + "-<MAC4>", Key: key, Generated: true,
		Model: name, Marker: marker}, nil
}

// env is KEY=VALUE lines, each value quoted for the device shell.
func env(pairs [][2]string) string {
	var b strings.Builder
	for _, p := range pairs {
		b.WriteString(p[0] + "=" + sh.Quote(p[1]) + "\n")
	}
	return b.String()
}

// settings is the desktop-settings.env of an installation (settings(), its answers from the plan): the
// image size, the boot mode and kernel, the hotspot (nothing sent when Android's is imported), the APN.
func (a *Android) settings(imageMiB int, mode, kernel string) (string, error) {
	plan, err := a.hotspotPlan()
	if err != nil {
		return "", err
	}
	if err := a.NoteHotspot(plan); err != nil {
		return "", err
	}
	ssid, key := plan.SSID, plan.Key
	if plan.Source == "android" {
		ssid, key = "", ""
	}
	grow := "0"
	if a.Args.GrowFS {
		grow = "1"
	}
	return env([][2]string{{"IMAGE_MIB", fmt.Sprint(imageMiB)}, {"DESKTOP_MODE", mode}, {"KERNEL", kernel},
		{"SSID", ssid}, {"WIFI_KEY", key}, {"DEVICE_MODEL", plan.Marker}, {"APN", a.Args.APN}, {"PWHASH", ""},
		{"GROW_FS", grow}}), nil
}
