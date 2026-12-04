package removal

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

type expectation struct {
	Value json.RawMessage `json:"value"`
	Error *string         `json:"error"`
	Exact bool            `json:"exact"`
}

func (want expectation) check(t *testing.T, name string, value any, err error) {
	t.Helper()
	if want.Error != nil {
		if err == nil {
			t.Errorf("%s: Python fails (%s), the port succeeds", name, *want.Error)
		} else if want.Exact && err.Error() != *want.Error {
			t.Errorf("%s: want %q, got %q", name, *want.Error, err.Error())
		}
		return
	}
	if err != nil {
		t.Errorf("%s: Python succeeds, the port says %v", name, err)
		return
	}
	var a, b any
	json.Unmarshal(want.Value, &a)
	data, _ := json.Marshal(value)
	json.Unmarshal(data, &b)
	if !reflect.DeepEqual(a, b) {
		t.Errorf("%s:\n port   %s\n Python %s", name, data, want.Value)
	}
}

func loadVectors(t *testing.T, into any) {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	if err := d.Decode(into); err != nil {
		t.Fatal(err)
	}
}

func unpack(t *testing.T, text string) []byte {
	raw, _ := base64.StdEncoding.DecodeString(text)
	r, err := zlib.NewReader(bytes.NewReader(raw))
	if err != nil {
		t.Fatal(err)
	}
	out, _ := io.ReadAll(r)
	return out
}

func TestDeviceLayout(t *testing.T) {
	var file struct {
		Vectors struct {
			Layouts []struct {
				Name     string      `json:"name"`
				First    string      `json:"first"`
				LastText string      `json:"last"`
				Sectors  int64       `json:"sectors"`
				Expect   expectation `json:"expect"`
			} `json:"device_layout"`
		} `json:"vectors"`
	}
	loadVectors(t, &file)
	if len(file.Vectors.Layouts) == 0 {
		t.Fatal("no device_layout vectors")
	}
	for _, v := range file.Vectors.Layouts {
		after, target, root, expands, err := DeviceLayout(unpack(t, v.First), unpack(t, v.LastText), v.Sectors, "mu300root")
		var value any
		if err == nil {
			value = map[string]any{"first": digest(after[0]), "last": digest(after[1]), "target": target, "root": root,
				"expands": expands}
		}
		v.Expect.check(t, v.Name, value, err)
	}
}

// ordered is a vector's JSON object as the probe would hold it: keys in sorted order, the storage
// inventory typed.
func ordered(m map[string]any) *omap.Map {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	out := omap.New()
	for _, k := range keys {
		value := m[k]
		if k == "storage" {
			inventory := storage.NewInventory()
			for name, v := range value.(map[string]any) {
				inventory.Set(name, v)
			}
			value = inventory
		}
		out.Set(k, value)
	}
	return out
}

// vectorDevice is a vector's device (its encryption, userdata size and storage node) as the probe types it.
func vectorDevice(t *testing.T, m map[string]any) *txn.Device {
	t.Helper()
	d := &txn.Device{Serial: "S", Readiness: "ready", Storage: storage.NewInventory()}
	var ok [4]bool
	d.Encrypted, ok[0] = m["encrypted"].(bool)
	d.EncryptionState, ok[1] = m["encryption_state"].(string)
	d.EncryptionType, ok[2] = m["encryption_type"].(string)
	size, isNumber := m["userdata_bytes"].(json.Number)
	n, err := size.Int64()
	d.UserdataBytes, ok[3] = n, isNumber && err == nil
	for name, value := range m["storage"].(map[string]any) {
		d.Storage.Set(name, value)
	}
	if ok != [4]bool{true, true, true, true} {
		t.Fatalf("vector device: %v", m)
	}
	return d
}

func TestEligibility(t *testing.T) {
	var file struct {
		Vectors struct {
			Eligibility []struct {
				Name   string         `json:"name"`
				Check  string         `json:"check"`
				Device map[string]any `json:"device"`
				Volume map[string]any `json:"volume"`
				Expect expectation    `json:"expect"`
			} `json:"eligibility"`
		} `json:"vectors"`
	}
	loadVectors(t, &file)
	if len(file.Vectors.Eligibility) == 0 {
		t.Fatal("no eligibility vectors")
	}
	for _, v := range file.Vectors.Eligibility {
		if v.Device["encrypted"] == nil {
			// a probe always reports encrypted as true or false: the unconfirmed state has no typed form
			continue
		}
		device, volume := vectorDevice(t, v.Device), ordered(v.Volume)
		var err error
		if v.Check == "eligible" {
			err = Eligible(device, volume)
		} else {
			err = AndroidEligible(device, volume)
		}
		v.Expect.check(t, v.Name, nil, err)
	}
}
