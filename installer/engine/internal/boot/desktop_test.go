package boot

import (
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

// testdata/desktop.json: the builder's CPIO and boot-control records and desktop/boot_image.py's segment,
// as Python makes them (installer/engine/vectors/generate.py desktop).
type desktopVectors struct {
	CPIO []struct {
		Name   string   `json:"name"`
		Dirs   []string `json:"dirs"`
		Files  []file   `json:"files"`
		Expect expect   `json:"expect"`
	} `json:"cpio"`
	BootloaderControl []struct {
		Name   string `json:"name"`
		Misc   string `json:"misc"`
		Expect expect `json:"expect"`
	} `json:"bootloader_control"`
	BootControl []struct {
		Name   string `json:"name"`
		Live   string `json:"live"`
		Slot   string `json:"slot"`
		Expect expect `json:"expect"`
	} `json:"boot_control"`
	DesktopInit []struct {
		Name   string `json:"name"`
		Text   string `json:"text"`
		Expect expect `json:"expect"`
	} `json:"desktop_init"`
	AppendSegment []struct {
		Name    string  `json:"name"`
		Payload payload `json:"payload"`
		Segment spec    `json:"segment"`
		Expect  expect  `json:"expect"`
	} `json:"append_segment"`
	Build []struct {
		Name     string  `json:"name"`
		Assets   string  `json:"assets"`
		Payload  payload `json:"payload"`
		Mode     string  `json:"mode"`
		Slot     string  `json:"slot"`
		Prepare  string  `json:"prepare"`
		Identity string  `json:"identity"`
		Live     string  `json:"live"`
		Expect   expect  `json:"expect"`
	} `json:"build"`
}

func loadDesktop(t *testing.T) *desktopVectors {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "desktop.json"))
	if err != nil {
		t.Fatal(err)
	}
	var wrapper struct {
		Vectors desktopVectors `json:"vectors"`
	}
	if err := json.Unmarshal(data, &wrapper); err != nil {
		t.Fatal(err)
	}
	return &wrapper.Vectors
}

func TestCPIOArchive(t *testing.T) {
	for _, v := range loadDesktop(t).CPIO {
		check(t, v.Name, v.Expect, CPIOArchive(v.Dirs, overlayFiles(t, v.Files)), nil, nil)
	}
}

func TestBootloaderControl(t *testing.T) {
	for _, v := range loadDesktop(t).BootloaderControl {
		head, _ := hex.DecodeString(v.Misc)
		bc, err := BootloaderControl(head)
		var records []string
		if err == nil {
			for _, r := range [][]byte{bc.AndroidA, bc.LinuxBTrial, bc.AndroidB, bc.LinuxATrial} {
				records = append(records, hex.EncodeToString(r))
			}
		}
		check(t, v.Name, v.Expect, nil, records, err)
	}
}

func TestDesktopBootControl(t *testing.T) {
	for _, v := range loadDesktop(t).BootControl {
		live, _ := hex.DecodeString(v.Live)
		out, err := DesktopBootControl(live, v.Slot)
		check(t, v.Name, v.Expect, out, nil, err)
	}
}

func TestDesktopInit(t *testing.T) {
	for _, v := range loadDesktop(t).DesktopInit {
		out, err := DesktopInit(v.Text)
		check(t, v.Name, v.Expect, out, nil, err)
	}
}

func TestAppendSegment(t *testing.T) {
	for _, v := range loadDesktop(t).AppendSegment {
		base, err := GenericImage(template(t, "generic-template.img.gz"), genericPayload(t, v.Payload), nil)
		if err != nil {
			t.Fatal(err)
		}
		out, err := AppendSegment(base, materialize(t, v.Segment))
		check(t, v.Name, v.Expect, out, nil, err)
	}
}

// describeBoot is what a boot holds once decoded (contract D23): the engine's LZ4 bytes differ from
// Python's, the content must not.
func describeBoot(image []byte) (map[string]any, error) {
	kernel, ramdisk := int(binary.LittleEndian.Uint32(image[8:])), int(binary.LittleEndian.Uint32(image[12:]))
	start := 4096 + align(kernel)
	header := append([]byte(nil), image[:4096]...)
	copy(header[12:16], make([]byte, 4))
	avb, avbSize := int(binary.BigEndian.Uint64(image[len(image)-44:])), int(binary.BigEndian.Uint64(image[len(image)-36:]))
	footer := append([]byte(nil), image[len(image)-64:]...)
	copy(footer[12:36], make([]byte, 24))
	archives, err := Archives(image[start : start+ramdisk])
	if err != nil {
		return nil, err
	}
	listed := [][][]any{}
	for _, a := range archives {
		entries, err := Entries(a)
		if err != nil {
			return nil, err
		}
		rows := [][]any{}
		for _, e := range entries {
			rows = append(rows, []any{e.Name, digest(e.Data), e.Mode})
		}
		listed = append(listed, rows)
	}
	zero := func(b []byte) bool {
		for _, c := range b {
			if c != 0 {
				return false
			}
		}
		return true
	}
	return map[string]any{"bytes": len(image), "header": digest(header), "kernel": digest(image[4096 : 4096+kernel]),
		"archives": listed, "avb": digest(image[avb : avb+avbSize]), "footer": digest(footer),
		"padding_zero": zero(image[start+ramdisk:avb]) && zero(image[avb+avbSize:len(image)-64])}, nil
}

func TestDesktopBuild(t *testing.T) {
	for _, v := range loadDesktop(t).Build {
		base, err := GenericImage(template(t, "generic-template.img.gz"), genericPayload(t, v.Payload), nil)
		if err != nil {
			t.Fatal(err)
		}
		live, _ := hex.DecodeString(v.Live)
		image, err := DesktopBuild(base, filepath.Join("testdata", v.Assets), v.Mode, live, v.Slot, v.Prepare, v.Identity)
		var described map[string]any
		if err == nil {
			described, err = describeBoot(image)
		}
		check(t, v.Name, v.Expect, nil, described, err)
	}
}
