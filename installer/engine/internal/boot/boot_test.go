package boot

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// The vectors and templates were made by installer/engine/vectors/generate.py with the Python codec.

type spec struct {
	Kind  string `json:"kind"`
	Seed  uint32 `json:"seed"`
	Size  int    `json:"size"`
	Hex   string `json:"hex"`
	Count int    `json:"count"`
}

// xorshift is the generator the vector script uses for test bytes.
func xorshift(seed uint32, size int) []byte {
	x := seed
	if x == 0 {
		x = 1
	}
	out := make([]byte, size)
	for i := range out {
		x ^= x << 13
		x ^= x >> 17
		x ^= x << 5
		out[i] = byte(x)
	}
	return out
}

func materialize(t *testing.T, s spec) []byte {
	t.Helper()
	switch s.Kind {
	case "xorshift":
		return xorshift(s.Seed, s.Size)
	case "repeat":
		b, err := hex.DecodeString(s.Hex)
		if err != nil {
			t.Fatal(err)
		}
		return bytes.Repeat(b, s.Count)
	case "hex":
		b, err := hex.DecodeString(s.Hex)
		if err != nil {
			t.Fatal(err)
		}
		return b
	}
	t.Fatalf("unknown spec %v", s)
	return nil
}

type file struct {
	Name string `json:"name"`
	Data spec   `json:"data"`
	Mode int    `json:"mode"`
}

type expect struct {
	SHA256 string          `json:"sha256"`
	Bytes  int             `json:"bytes"`
	Value  json.RawMessage `json:"value"`
	Error  *string         `json:"error"`
	Exact  bool            `json:"exact"`
}

type payload struct {
	Kernel spec   `json:"kernel"`
	Files  []file `json:"files"`
}

type vectors struct {
	LZ4 []struct {
		Name   string `json:"name"`
		Block  string `json:"block"`
		Expect expect `json:"expect"`
	} `json:"lz4"`
	Overlay []struct {
		Name   string `json:"name"`
		Files  []file `json:"files"`
		Expect expect `json:"expect"`
	} `json:"overlay"`
	CPIO []struct {
		Name   string `json:"name"`
		Data   string `json:"data"`
		Expect expect `json:"expect"`
	} `json:"cpio"`
	Archives []struct {
		Name   string `json:"name"`
		RAM    string `json:"ram"`
		Expect expect `json:"expect"`
	} `json:"archives"`
	Generic []struct {
		Name     string  `json:"name"`
		Payload  payload `json:"payload"`
		Extra    bool    `json:"extra"`
		Template string  `json:"template"`
		Expect   expect  `json:"expect"`
	} `json:"generic"`
	Native []struct {
		Name      string            `json:"name"`
		Templates map[string]string `json:"templates"`
		Payload   payload           `json:"payload"`
		Container string            `json:"container"`
		Expect    expect            `json:"expect"`
	} `json:"native"`
}

func load(t *testing.T) *vectors {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	return &v
}

var templates = map[string][]byte{}

func template(t *testing.T, name string) []byte {
	t.Helper()
	if b, ok := templates[name]; ok {
		return b
	}
	f, err := os.Open(filepath.Join("testdata", name))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	z, err := gzip.NewReader(f)
	if err != nil {
		t.Fatal(err)
	}
	b, err := io.ReadAll(z)
	if err != nil {
		t.Fatal(err)
	}
	templates[name] = b
	return b
}

func digest(b []byte) string { s := sha256.Sum256(b); return hex.EncodeToString(s[:]) }

// check compares a result with the Python outcome: bytes by hash, structured values as JSON.
func check(t *testing.T, name string, want expect, got []byte, value any, err error) {
	t.Helper()
	if want.Error != nil {
		if err == nil {
			t.Errorf("%s: want error %q, the port succeeded", name, *want.Error)
		} else if want.Exact && err.Error() != *want.Error {
			t.Errorf("%s: want error %q, got %q", name, *want.Error, err.Error())
		}
		return
	}
	if err != nil {
		t.Errorf("%s: Python succeeds, the port says %v", name, err)
		return
	}
	if want.SHA256 != "" {
		if digest(got) != want.SHA256 || len(got) != want.Bytes {
			t.Errorf("%s: %d bytes %s, Python %d bytes %s", name, len(got), digest(got), want.Bytes, want.SHA256)
		}
		return
	}
	var wantValue, gotValue any
	json.Unmarshal(want.Value, &wantValue)
	b, _ := json.Marshal(value)
	json.Unmarshal(b, &gotValue)
	if !reflect.DeepEqual(wantValue, gotValue) {
		t.Errorf("%s:\n port   %s\n Python %s", name, b, want.Value)
	}
}

func overlayFiles(t *testing.T, files []file) []OverlayFile {
	var out []OverlayFile
	for _, f := range files {
		out = append(out, OverlayFile{Name: f.Name, Data: materialize(t, f.Data), Mode: f.Mode})
	}
	return out
}

func TestLZ4(t *testing.T) {
	for _, v := range load(t).LZ4 {
		block, _ := hex.DecodeString(v.Block)
		out, err := BlockDecode(block)
		check(t, v.Name, v.Expect, out, nil, err)
	}
}

func TestOverlay(t *testing.T) {
	for _, v := range load(t).Overlay {
		check(t, v.Name, v.Expect, Overlay(overlayFiles(t, v.Files)), nil, nil)
	}
}

func TestCPIO(t *testing.T) {
	for _, v := range load(t).CPIO {
		data, _ := hex.DecodeString(v.Data)
		entries, err := Entries(data)
		rows := [][]any{}
		for _, e := range entries {
			rows = append(rows, []any{e.Name, digest(e.Data), e.Mode})
		}
		check(t, v.Name, v.Expect, nil, rows, err)
	}
}

func TestArchives(t *testing.T) {
	for _, v := range load(t).Archives {
		ram, _ := hex.DecodeString(v.RAM)
		archives, err := Archives(ram)
		sums := []string{}
		for _, a := range archives {
			sums = append(sums, digest(a))
		}
		check(t, v.Name, v.Expect, nil, sums, err)
	}
}

func genericPayload(t *testing.T, p payload) []byte {
	out, err := GenericPayload(materialize(t, p.Kernel), Overlay(overlayFiles(t, p.Files)))
	if err != nil {
		t.Fatal(err)
	}
	return out
}

var runtimeSegment = []OverlayFile{{Name: "android/extra/runtime.so", Data: xorshift(61, 2000), Mode: 0o100644}}

func wanted(name string) bool {
	return strings.HasPrefix(name, "android/") || name == "etc/mu300-model"
}

func TestGenericImage(t *testing.T) {
	for _, v := range load(t).Generic {
		var extra []byte
		if v.Extra {
			extra = Overlay(runtimeSegment)
		}
		image, err := GenericImage(template(t, v.Template), genericPayload(t, v.Payload), extra)
		if err != nil {
			check(t, v.Name, v.Expect, nil, nil, err)
			continue
		}
		layout, err := ImageLayout(image, "mu300")
		if err != nil {
			check(t, v.Name, v.Expect, nil, nil, err)
			continue
		}
		found, err := Metadata(image, "mu300", wanted)
		meta := map[string][]any{}
		for name, f := range found {
			meta[name] = []any{digest(f.Data), f.Mode}
		}
		value := map[string]any{"sha256": digest(image), "metadata": meta,
			"layout": []int{layout.Start, layout.Size, layout.AVB, layout.AVBSize, layout.Limit}}
		check(t, v.Name, v.Expect, nil, value, err)
	}
}

func TestNativeImage(t *testing.T) {
	canonical := map[string][]byte{}
	for _, v := range load(t).Native {
		key, _ := json.Marshal(v.Payload)
		image, ok := canonical[string(key)]
		if !ok {
			var err error
			image, err = GenericImage(template(t, "generic-template.img.gz"), genericPayload(t, v.Payload), nil)
			if err != nil {
				t.Fatal(err)
			}
			canonical[string(key)] = image
		}
		chosen := map[string][]byte{}
		for container, name := range v.Templates {
			chosen[container] = template(t, name)
		}
		out, err := NativeImage(image, chosen, v.Container)
		check(t, v.Name, v.Expect, out, nil, err)
	}
}

// With a device's stock boot (FUSION_TEST_BOOT_TEMPLATE), a release's boot-components.bin
// (FUSION_TEST_BOOT_PAYLOAD) and the hashes the Python codec gives for them (FUSION_TEST_BOOT_EXPECT:
// "<image sha256> <metadata sha256>", see tests/test_engine.py), the port must build the same generic
// boot and read the same ramdisk files. Device data never enters the repository.
func TestRealGenericImage(t *testing.T) {
	templatePath, payloadPath := os.Getenv("FUSION_TEST_BOOT_TEMPLATE"), os.Getenv("FUSION_TEST_BOOT_PAYLOAD")
	want := strings.Fields(os.Getenv("FUSION_TEST_BOOT_EXPECT"))
	if templatePath == "" || payloadPath == "" || len(want) != 2 {
		t.Skip("FUSION_TEST_BOOT_TEMPLATE, FUSION_TEST_BOOT_PAYLOAD and FUSION_TEST_BOOT_EXPECT are not set")
	}
	tpl, err := os.ReadFile(templatePath)
	if err != nil {
		t.Fatal(err)
	}
	payload, err := os.ReadFile(payloadPath)
	if err != nil {
		t.Fatal(err)
	}
	image, err := GenericImage(tpl, payload, nil)
	if err != nil {
		t.Fatal(err)
	}
	found, err := Metadata(image, "mu300", func(string) bool { return true })
	if err != nil {
		t.Fatal(err)
	}
	meta := map[string][]any{}
	for name, f := range found {
		meta[name] = []any{digest(f.Data), f.Mode}
	}
	text, _ := json.Marshal(meta)
	if got := []string{digest(image), digest(text)}; !reflect.DeepEqual(got, want) {
		t.Fatalf("port %v, Python %v (%d ramdisk files)", got, want, len(found))
	}
	t.Logf("generic boot %s, %d ramdisk files agree with the Python codec", want[0], len(found))
}

func TestNativeImagesCoverEveryContainer(t *testing.T) {
	seen := map[string]bool{}
	for _, v := range load(t).Native {
		seen[v.Container] = true
	}
	var got []string
	for c := range seen {
		got = append(got, c)
	}
	sort.Strings(got)
	if !reflect.DeepEqual(got, []string{"boot", "init_boot", "vendor_boot"}) {
		t.Fatal(got)
	}
}
