package service

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
)

// testdata/vectors.json: device_payload.checked_archive over tars Python's tarfile wrote
// (installer/engine/vectors/generate.py mu300).
func TestCheckedArchive(t *testing.T) {
	data, err := os.ReadFile(filepath.Join("testdata", "device-vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var stored struct {
		Vectors struct {
			CheckedArchive []struct {
				Name   string `json:"name"`
				Tar    string `json:"tar"`
				Expect struct {
					Value *struct {
						Dirs  []string `json:"dirs"`
						Files [][]any  `json:"files"`
					} `json:"value"`
					Error *string `json:"error"`
					Exact bool    `json:"exact"`
				} `json:"expect"`
			} `json:"checked_archive"`
		} `json:"vectors"`
	}
	if err := json.Unmarshal(data, &stored); err != nil {
		t.Fatal(err)
	}
	for _, v := range stored.Vectors.CheckedArchive {
		raw, _ := hex.DecodeString(v.Tar)
		dirs, files, err := CheckedArchive(raw)
		if v.Expect.Error != nil {
			if err == nil {
				t.Errorf("%s: want error %q", v.Name, *v.Expect.Error)
			} else if v.Expect.Exact && err.Error() != *v.Expect.Error {
				t.Errorf("%s: want error %q, got %q", v.Name, *v.Expect.Error, err.Error())
			}
			continue
		}
		if err != nil {
			t.Errorf("%s: %v", v.Name, err)
			continue
		}
		sort.Strings(dirs)
		if !reflect.DeepEqual(dirs, v.Expect.Value.Dirs) {
			t.Errorf("%s: directories %v, Python %v", v.Name, dirs, v.Expect.Value.Dirs)
		}
		var rows [][]any
		for _, f := range files {
			sum := sha256.Sum256(f.Data)
			rows = append(rows, []any{f.Name, hex.EncodeToString(sum[:]), float64(f.Mode)})
		}
		if !reflect.DeepEqual(rows, v.Expect.Value.Files) {
			t.Errorf("%s:\n files  %v\n Python %v", v.Name, rows, v.Expect.Value.Files)
		}
	}
}

// rglobFiles walks like Python 3.12's rglob: every file of a directory together, the directories in the
// order a top-down walk reaches them, each listing in file-system order.
func TestRglobFiles(t *testing.T) {
	root := t.TempDir()
	for _, name := range []string{"manifest.json", "lib/b.so", "lib/a.so", "usr/sbin/e2fsck", "usr/bin/ucode",
		"usr/lib/ucode/fs.so", "sbin/fsck.f2fs"} {
		path := filepath.Join(root, filepath.FromSlash(name))
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(name), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	files, err := rglobFiles(root)
	if err != nil {
		t.Fatal(err)
	}
	got := append([]string(nil), files...)
	sort.Strings(got)
	want := []string{"lib/a.so", "lib/b.so", "manifest.json", "sbin/fsck.f2fs", "usr/bin/ucode", "usr/lib/ucode/fs.so", "usr/sbin/e2fsck"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("files %v", files)
	}
	// independent of the listing order: the root's files come first, a directory's files stay together,
	// and usr/lib/ucode (two levels down) comes after every directory one level down
	if files[0] != "manifest.json" || !strings.HasPrefix(files[len(files)-1], "usr/lib/ucode/") {
		t.Errorf("order %v", files)
	}
	position := map[string]int{}
	for i, f := range files {
		position[f] = i
	}
	if d := position["lib/a.so"] - position["lib/b.so"]; d != 1 && d != -1 {
		t.Errorf("lib's files are apart: %v", files)
	}
}

func TestHotspotModel(t *testing.T) {
	for _, c := range []struct{ profile, model, name, marker, err string }{
		{"u30air", "ZTE U30 Air\nU30Air", "U30Air", "", ""},
		{"u30air", "MU5352\nMU5352", "M3", "m3", ""},
		{"u30pro", "U30 Pro\nMU5358", "U30Pro", "", ""},
		{"u30pro", "MU5358E\nMU5358E", "M3Pro", "m3pro", ""},
		{"u30pro", "MU5352\nMU5352", "U30Pro", "", ""},
		{"u30air", "MU5358E", "U30Air", "", ""},
		{"f50", "MU300\nF50", "F50", "", ""},
		{"unknown", "x", "", "", "No hotspot model name for profile unknown"},
	} {
		name, marker, err := hotspotModel(c.profile, c.model)
		if c.err != "" {
			if err == nil || err.Error() != c.err {
				t.Errorf("%s: error %v", c.profile, err)
			}
			continue
		}
		if err != nil || name != c.name || marker != c.marker {
			t.Errorf("%s %q: %q %q %v", c.profile, c.model, name, marker, err)
		}
	}
	key := hotspotKey()
	if !keyPattern.MatchString(key) {
		t.Errorf("generated key %q", key)
	}
}

func TestEnv(t *testing.T) {
	got := env([][2]string{{"IMAGE_MIB", "2048"}, {"SSID", ""}, {"WIFI_KEY", "a'b c"}, {"KERNEL", "6.18.54"}})
	want := "IMAGE_MIB=2048\nSSID=''\nWIFI_KEY='a'\"'\"'b c'\nKERNEL=6.18.54\n"
	if got != want {
		t.Errorf("env %q", got)
	}
}

// testdata/vectors.json: image_size, free_root_range and env_args of desktop/installer.py.
func TestFreeSpaceHelpers(t *testing.T) {
	data, err := os.ReadFile(filepath.Join("testdata", "device-vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	type expect struct {
		Value json.RawMessage `json:"value"`
		Error *string         `json:"error"`
	}
	var stored struct {
		Vectors struct {
			ImageSize []struct {
				Name    string `json:"name"`
				Text    string `json:"text"`
				Maximum int64  `json:"maximum"`
				Expect  expect `json:"expect"`
			} `json:"image_size"`
			FreeRootRange []struct {
				Name     string     `json:"name"`
				Empty    []int      `json:"empty"`
				SafeGaps [][2]int64 `json:"safe_gaps"`
				Need     int64      `json:"need"`
				Expect   expect     `json:"expect"`
			} `json:"free_root_range"`
			EnvArgs []struct {
				Name   string `json:"name"`
				Values []any  `json:"values"`
				Expect expect `json:"expect"`
			} `json:"env_args"`
		} `json:"vectors"`
	}
	if err := json.Unmarshal(data, &stored); err != nil {
		t.Fatal(err)
	}
	same := func(name string, want expect, got any, err error) {
		if want.Error != nil {
			if err == nil || err.Error() != *want.Error {
				t.Errorf("%s: want error %q, got %v", name, *want.Error, err)
			}
			return
		}
		text, _ := json.Marshal(got)
		if err != nil || string(text) != string(want.Value) {
			t.Errorf("%s: %s (%v), Python %s", name, text, err, want.Value)
		}
	}
	for _, v := range stored.Vectors.ImageSize {
		size, _ := strconv.ParseFloat(v.Text, 64)
		got, err := imageSize(size, v.Maximum)
		same(v.Name, v.Expect, got, err)
	}
	for _, v := range stored.Vectors.FreeRootRange {
		got := any(freeRootRange(&gpt.Space{Empty: v.Empty, SafeGaps: v.SafeGaps}, v.Need))
		if got == int64(-1) {
			got = nil
		}
		same(v.Name, v.Expect, got, nil)
	}
	for _, v := range stored.Vectors.EnvArgs {
		values := make([]any, len(v.Values))
		for i, value := range v.Values {
			if n, ok := value.(float64); ok {
				value = int64(n)
			}
			values[i] = value
		}
		same(v.Name, v.Expect, envArgs(values...), nil)
	}
}

// tfPayload rewrites only whole checksum lines of the named files (as the installer's re.sub with
// re.M), the generic boot payload's line first renamed to the card's boot image.
func TestTFPayload(t *testing.T) {
	a, b, c, d := strings.Repeat("a", 64), strings.Repeat("b", 64), strings.Repeat("c", 64), strings.Repeat("d", 64)
	in := a + "  mu300-openwrt.tar.gz\n" + b + "  boot-components.bin\n" + a + " *bootchain.sh\n" +
		a + "  android-bootchain.sh\n" + a + "  bootchain.sh.old\n"
	got := tfPayload(in, [][2]string{{"boot-linux.img", c}, {"bootchain.sh", d}})
	want := a + "  mu300-openwrt.tar.gz\n" + c + "  boot-linux.img\n" + d + " *bootchain.sh\n" +
		a + "  android-bootchain.sh\n" + a + "  bootchain.sh.old\n"
	if got != want {
		t.Errorf("payload:\n%s", got)
	}
}
