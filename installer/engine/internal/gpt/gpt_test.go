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
