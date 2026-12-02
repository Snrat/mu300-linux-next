package online

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/vectortest"
)

// TestHelperMatchesDevice keeps the embedded helper the one installer/device builds: the same binary and
// build record, whose source checksum is that of installer/device/f2fs-online.c (as helper_files reads it).
func TestHelperMatchesDevice(t *testing.T) {
	for name, embedded := range map[string][]byte{"f2fs-online-arm64": helper, "build.json": buildRecord} {
		device, err := os.ReadFile("../../../device/" + name)
		if err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(device, embedded) {
			t.Errorf("helper/%s differs from installer/device/%s: copy it again after rebuilding the helper", name, name)
		}
	}
	source, err := os.ReadFile("../../../device/f2fs-online.c")
	if err != nil {
		t.Fatal(err)
	}
	var info struct {
		Source string `json:"source"`
	}
	if err := json.Unmarshal(buildRecord, &info); err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(bytes.ReplaceAll(source, []byte("\r\n"), []byte("\n")))
	if hex.EncodeToString(sum[:]) != info.Source {
		t.Error("the helper is stale: installer/device/f2fs-online.c changed since build.json; rebuild with installer/build-online-helper.py")
	}
	binary, err := Helper()
	if err != nil || !bytes.Equal(binary, helper) {
		t.Fatalf("Helper: %v", err)
	}
	saved := helper
	defer func() { helper = saved }()
	helper = append(append([]byte(nil), saved...), 0)
	if _, err := Helper(); err == nil {
		t.Error("a changed helper passes its checks")
	}
}

func unpack(t *testing.T, text string) []byte {
	t.Helper()
	raw, err := base64.StdEncoding.DecodeString(text)
	if err != nil {
		t.Fatal(err)
	}
	r, err := zlib.NewReader(bytes.NewReader(raw))
	if err != nil {
		t.Fatal(err)
	}
	data, err := io.ReadAll(r)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

// TestCandidate runs online_shrink.candidate's vectors (stored with the storage vectors).
func TestCandidate(t *testing.T) {
	var v struct {
		Candidates []struct {
			Name    string            `json:"name"`
			First   string            `json:"first"`
			Last    string            `json:"last"`
			Sectors int64             `json:"sectors"`
			Node    string            `json:"node"`
			Old     int64             `json:"old"`
			New     int64             `json:"new"`
			Expect  vectortest.Expect `json:"expect"`
		} `json:"online_candidate"`
	}
	vectortest.Load(t, "../storage/testdata/vectors.json", &v)
	if len(v.Candidates) == 0 {
		t.Fatal("no online_candidate vectors")
	}
	for _, c := range v.Candidates {
		first, last, err := Candidate(unpack(t, c.First), unpack(t, c.Last), c.Sectors, c.Node, c.Old, c.New)
		var got any
		if err == nil {
			a, b := sha256.Sum256(first), sha256.Sum256(last)
			got = []string{hex.EncodeToString(a[:]), hex.EncodeToString(b[:])}
		}
		vectortest.Check(t, c.Name, c.Expect, got, err)
	}
}

func TestValues(t *testing.T) {
	got := Values("phase=complete\nbusy=0\r\nnoise\nerrno=22=x\n")
	want := map[string]string{"phase": "complete", "busy": "0", "errno": "22=x"}
	if len(got) != len(want) {
		t.Fatalf("Values: %v", got)
	}
	for k, v := range want {
		if got[k] != v {
			t.Errorf("Values[%q] = %q, want %q", k, got[k], v)
		}
	}
}
