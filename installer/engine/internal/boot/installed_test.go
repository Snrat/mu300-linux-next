package boot

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

// blob is a fake device read in the vectors: hex without trailing zeros, and the length.
type blob struct {
	Hex  string `json:"hex"`
	Size int    `json:"size"`
}

func (b blob) bytes(t *testing.T) []byte {
	data, err := hex.DecodeString(b.Hex)
	if err != nil || len(data) > b.Size {
		t.Fatalf("bad blob: %v", err)
	}
	return append(data, make([]byte, b.Size-len(data))...)
}

type readExpect struct {
	expect
	Commands []string `json:"commands"`
}

// testdata/desktop.json's installed-boot vectors (generate.py installed_vectors).
type installedVectors struct {
	InspectLinux []struct {
		Name           string     `json:"name"`
		Header         blob       `json:"header"`
		Tail           blob       `json:"tail"`
		Size           int64      `json:"size"`
		Family         string     `json:"family"`
		Slot           string     `json:"slot"`
		AllowUninstall bool       `json:"allow_uninstall"`
		Expect         readExpect `json:"expect"`
	} `json:"inspect_linux"`
	TrialControl []struct {
		Name   string `json:"name"`
		Live   string `json:"live"`
		Slot   string `json:"slot"`
		Expect expect `json:"expect"`
	} `json:"trial_control"`
	InstalledFiles []struct {
		Name   string     `json:"name"`
		Header blob       `json:"header"`
		Tail   blob       `json:"tail"`
		Ram    blob       `json:"ram"`
		Expect readExpect `json:"expect"`
	} `json:"installed_files"`
}

func loadInstalled(t *testing.T) installedVectors {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "desktop.json"))
	if err != nil {
		t.Fatal(err)
	}
	var wrapper struct {
		Vectors installedVectors `json:"vectors"`
	}
	if err := json.Unmarshal(data, &wrapper); err != nil {
		t.Fatal(err)
	}
	if len(wrapper.Vectors.InspectLinux) == 0 || len(wrapper.Vectors.TrialControl) == 0 || len(wrapper.Vectors.InstalledFiles) == 0 {
		t.Fatal("desktop.json lacks the installed-boot vectors")
	}
	return wrapper.Vectors
}

// fakeReader answers as the vector script's reader does, recording each command.
func fakeReader(header, tail, ram []byte) (Reader, *[]string) {
	var commands []string
	return func(command string) ([]byte, error) {
		commands = append(commands, command)
		switch {
		case strings.Contains(command, " bs=4096 "):
			return ram, nil
		case strings.Contains(command, " count=8 "):
			return header, nil
		}
		return tail, nil
	}, &commands
}

func sameCommands(t *testing.T, name string, want, got []string) {
	t.Helper()
	if !reflect.DeepEqual(want, got) && (len(want) != 0 || len(got) != 0) {
		t.Errorf("%s: commands\n port   %q\n Python %q", name, got, want)
	}
}

// pythonOnlyWhitespace are the vectors whose command line Python's str.split() breaks at U+001C to U+001F.
// The kernel does not, and neither does the engine (contract D43): such a boot is still refused.
var pythonOnlyWhitespace = map[string]bool{"file separator splits": true}

func TestInspectLinux(t *testing.T) {
	for _, v := range loadInstalled(t).InspectLinux {
		read, commands := fakeReader(v.Header.bytes(t), v.Tail.bytes(t), nil)
		info, err := InspectLinux(read, v.Size, v.Family, v.Slot, v.AllowUninstall)
		if pythonOnlyWhitespace[v.Name] {
			if err == nil {
				t.Errorf("%s: accepted %+v", v.Name, info)
			}
			continue
		}
		check(t, v.Name, v.Expect.expect, nil, info, err)
		sameCommands(t, v.Name, v.Expect.Commands, *commands)
	}
}

func TestTrialControl(t *testing.T) {
	for _, v := range loadInstalled(t).TrialControl {
		live, _ := hex.DecodeString(v.Live)
		result, err := TrialControl(live, v.Slot)
		check(t, v.Name, v.Expect, nil, hex.EncodeToString(result), err)
	}
}

func TestInstalledFiles(t *testing.T) {
	for _, v := range loadInstalled(t).InstalledFiles {
		read, commands := fakeReader(v.Header.bytes(t), v.Tail.bytes(t), v.Ram.bytes(t))
		files, err := InstalledFiles(read, 64<<20, "mu300", "b")
		digests := map[string]string{}
		for name, data := range files {
			sum := sha256.Sum256(data)
			digests[name] = hex.EncodeToString(sum[:])
		}
		check(t, v.Name, v.Expect.expect, nil, digests, err)
		sameCommands(t, v.Name, v.Expect.Commands, *commands)
	}
}
