package gpt

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"io"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/vectortest"
)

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

// TestRead runs the GPT vectors decided by installer/backend/gpt.py (stored with the storage vectors).
func TestRead(t *testing.T) {
	var v struct {
		GPT []struct {
			Name    string            `json:"name"`
			First   string            `json:"first"`
			Last    string            `json:"last"`
			Sectors int64             `json:"sectors"`
			Expect  vectortest.Expect `json:"expect"`
		} `json:"gpt"`
	}
	vectortest.Load(t, "../storage/testdata/vectors.json", &v)
	if len(v.GPT) == 0 {
		t.Fatal("no GPT vectors")
	}
	for _, c := range v.GPT {
		space, err := Read(unpack(t, c.First), unpack(t, c.Last), c.Sectors)
		var got any
		if err == nil {
			// gpt_space's keys; the installers add safe_gaps and gap_signatures after their own reads
			got = map[string]any{"sector_size": space.SectorSize, "front": space.Front, "tail": space.Tail,
				"parts": space.Parts, "empty": space.Empty, "gaps": space.Gaps, "largest": space.Largest}
		}
		vectortest.Check(t, c.Name, c.Expect, got, err)
	}
}

// TestAddRoot runs gpt_add_root's vectors with its random partition GUID fixed to the vector's.
func TestAddRoot(t *testing.T) {
	var v struct {
		AddRoot []struct {
			Name    string            `json:"name"`
			First   string            `json:"first"`
			Last    string            `json:"last"`
			Sectors int64             `json:"sectors"`
			Offset  int64             `json:"offset"`
			Need    int64             `json:"need"`
			GUID    string            `json:"guid"`
			Expect  vectortest.Expect `json:"expect"`
		} `json:"add_root"`
	}
	vectortest.Load(t, "../storage/testdata/vectors.json", &v)
	if len(v.AddRoot) == 0 {
		t.Fatal("no add_root vectors")
	}
	for _, c := range v.AddRoot {
		guid, _ := hex.DecodeString(c.GUID)
		first, last, err := AddRoot(unpack(t, c.First), unpack(t, c.Last), c.Sectors, c.Offset, c.Need, "mu300root", guid)
		var got any
		if err == nil {
			a, b := sha256.Sum256(first), sha256.Sum256(last)
			got = []string{hex.EncodeToString(a[:]), hex.EncodeToString(b[:])}
		}
		vectortest.Check(t, c.Name, c.Expect, got, err)
	}
	guid := NewGUID()
	if len(guid) != 16 || guid[7]>>4 != 4 || guid[8]&0xc0 != 0x80 {
		t.Errorf("NewGUID %x is not a version 4 GUID in its on-disk form", guid)
	}
}

// RootAdded accepts exactly the tables AddRoot writes (any GUID) and nothing else: another range, another
// size, another change of the tables, or tables without the root.
func TestRootAdded(t *testing.T) {
	var v struct {
		AddRoot []struct {
			First   string            `json:"first"`
			Last    string            `json:"last"`
			Sectors int64             `json:"sectors"`
			Offset  int64             `json:"offset"`
			Need    int64             `json:"need"`
			Expect  vectortest.Expect `json:"expect"`
		} `json:"add_root"`
	}
	vectortest.Load(t, "../storage/testdata/vectors.json", &v)
	checked := 0
	for _, c := range v.AddRoot {
		if c.Expect.Error != nil {
			continue
		}
		before, beforeLast := unpack(t, c.First), unpack(t, c.Last)
		first, last, err := AddRoot(before, beforeLast, c.Sectors, c.Offset, c.Need, "mu300root", NewGUID())
		if err != nil {
			t.Fatal(err)
		}
		if err := RootAdded(before, beforeLast, first, last, c.Sectors, c.Offset, c.Need, "mu300root"); err != nil {
			t.Errorf("the written tables: %v", err)
		}
		space, err := Read(first, last, c.Sectors)
		if err != nil {
			t.Fatal(err)
		}
		root, _ := space.Partition("mu300root")
		if len(root.GUID) != 16 {
			t.Errorf("the root's GUID was not read: %x", root.GUID)
		}
		for name, bad := range map[string]error{
			"another offset": RootAdded(before, beforeLast, first, last, c.Sectors, c.Offset+2048, c.Need, "mu300root"),
			"another size":   RootAdded(before, beforeLast, first, last, c.Sectors, c.Offset, c.Need-2048, "mu300root"),
			"no root":        RootAdded(before, beforeLast, before, beforeLast, c.Sectors, c.Offset, c.Need, "mu300root"),
		} {
			if bad == nil {
				t.Errorf("%s accepted", name)
			}
		}
		// any other change of the tables (here: the protective MBR's first byte)
		changed := append([]byte(nil), first...)
		changed[0] ^= 1
		if err := RootAdded(before, beforeLast, changed, last, c.Sectors, c.Offset, c.Need, "mu300root"); err == nil {
			t.Error("a changed protective MBR accepted")
		}
		checked++
	}
	if checked == 0 {
		t.Fatal("no successful add_root vector")
	}
}
