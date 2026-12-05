package service

import (
	"encoding/json"
	"strings"
	"testing"
)

// The device settings a plan may carry (D28): R2's settings() rules, checked before the device is probed.
func TestInstallSettings(t *testing.T) {
	long := strings.Repeat("a", 100)
	for _, c := range []struct {
		name    string
		method  string
		choices map[string]any
		params  map[string]any
		key     string
		err     string
	}{
		{"nothing given", "boot", map[string]any{}, map[string]any{}, "", ""},
		{"empty values", "uninstall", map[string]any{"hotspot_ssid": "", "apn": ""}, map[string]any{}, "", ""},
		{"a hotspot", "part", map[string]any{"hotspot_ssid": "My AP"}, map[string]any{"hotspot_key": "password1"}, "password1", ""},
		{"an APN alone", "tf", map[string]any{"apn": "cmnet"}, map[string]any{}, "", ""},
		{"32 bytes of UTF-8", "reinstall", map[string]any{"hotspot_ssid": strings.Repeat("é", 16), "apn": long},
			map[string]any{"hotspot_key": strings.Repeat("k", 63)}, strings.Repeat("k", 63), ""},
		{"not an installation", "boot", map[string]any{"apn": "cmnet"}, map[string]any{}, "", "apply to installations only"},
		{"a key without a name", "part", map[string]any{}, map[string]any{"hotspot_key": "password1"}, "", "needs a hotspot name"},
		{"no key", "part", map[string]any{"hotspot_ssid": "My AP"}, map[string]any{}, "", "Wi-Fi key must be 8–63"},
		{"34 bytes", "part", map[string]any{"hotspot_ssid": strings.Repeat("é", 17)}, map[string]any{"hotspot_key": "password1"},
			"", "SSID must be 1–32 UTF-8 bytes"},
		{"a line break", "part", map[string]any{"hotspot_ssid": "My\nAP"}, map[string]any{"hotspot_key": "password1"},
			"", "SSID must be"},
		{"a short key", "part", map[string]any{"hotspot_ssid": "My AP"}, map[string]any{"hotspot_key": "1234567"}, "", "Wi-Fi key"},
		{"a long key", "part", map[string]any{"hotspot_ssid": "My AP"}, map[string]any{"hotspot_key": strings.Repeat("k", 64)},
			"", "Wi-Fi key"},
		{"a tab in the key", "part", map[string]any{"hotspot_ssid": "My AP"}, map[string]any{"hotspot_key": "pass\tword"}, "", "Wi-Fi key"},
		{"non-ASCII key", "part", map[string]any{"hotspot_ssid": "My AP"}, map[string]any{"hotspot_key": "pässword"}, "", "Wi-Fi key"},
		{"an APN starting with a dot", "part", map[string]any{"apn": ".cmnet"}, map[string]any{}, "", "Invalid APN"},
		{"an APN with an underscore", "part", map[string]any{"apn": "a_b"}, map[string]any{}, "", "Invalid APN"},
		{"a long APN", "part", map[string]any{"apn": long + "a"}, map[string]any{}, "", "Invalid APN"},
		{"a number for a name", "part", map[string]any{"hotspot_ssid": json.Number("5")}, map[string]any{}, "", "hotspot_ssid must be text"},
		{"a number for a key", "part", map[string]any{"hotspot_ssid": "My AP"}, map[string]any{"hotspot_key": json.Number("12345678")},
			"", "hotspot_key must be text"},
	} {
		choices, err := requestChoices(c.method, c.choices)
		key := ""
		var given *string
		if err == nil {
			given, err = hotspotKeyParam(c.params)
		}
		if err == nil {
			key, err = installSettings(choices, given)
		}
		if c.err == "" && (err != nil || key != c.key) || c.err != "" && (err == nil || !strings.Contains(err.Error(), c.err)) {
			t.Errorf("%s: %q %v", c.name, key, err)
		}
		if err != nil && strings.Contains(err.Error(), "password1") {
			t.Errorf("%s: the error shows the password: %v", c.name, err)
		}
	}
}
