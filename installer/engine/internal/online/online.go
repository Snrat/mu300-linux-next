// Package online holds what the online F2FS shrink (installer/backend/online_shrink.py) needs besides the
// device: the f2fs-online helper Android runs to shrink its mounted F2FS through the kernel and commit the
// smaller userdata entry (installer/device, built by installer/build-online-helper.py; this package embeds
// a committed copy that a test keeps identical), the partition table candidate of the shrink, and the
// helper's key=value reports.
package online

import (
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

//go:embed helper/f2fs-online-arm64
var helper []byte

//go:embed helper/build.json
var buildRecord []byte

// Helper is helper_files: the embedded helper after its build record's checks (protocol 1, a static
// aarch64 Linux ELF, the recorded SHA-256).
func Helper() ([]byte, error) {
	var info struct {
		Protocol     json.Number `json:"protocol"`
		Architecture string      `json:"architecture"`
		Binary       string      `json:"binary"`
	}
	d := json.NewDecoder(bytes.NewReader(buildRecord))
	d.UseNumber()
	if err := d.Decode(&info); err != nil {
		return nil, err
	}
	sum := sha256.Sum256(helper)
	if info.Protocol != "1" || info.Architecture != "aarch64-static-linux" || hex.EncodeToString(sum[:]) != info.Binary ||
		len(helper) < 20 || !bytes.Equal(helper[:7], []byte{0x7f, 'E', 'L', 'F', 2, 1, 1}) ||
		!bytes.Equal(helper[16:20], []byte{2, 0, 0xb7, 0}) {
		return nil, fault.New(fault.Invalid, "Online resize helper checksum/architecture differs / 在线缩容工具校验或架构不符")
	}
	return helper, nil
}

// Candidate is online_shrink.candidate: the GPT copies FIRST and LAST of a disk of SECTORS with userdata
// (partition NODE of OLDSIZE sectors) ending NEWSIZE sectors after its start; nothing else changes.
func Candidate(first, last []byte, sectors int64, node string, oldSize, newSize int64) ([]byte, []byte, error) {
	info, err := gpt.Read(first, last, sectors)
	if err != nil {
		return nil, nil, err
	}
	data, err := info.Partition("userdata")
	if err != nil {
		return nil, nil, err
	}
	disk, err := storage.DiskNode(node)
	if err != nil {
		return nil, nil, err
	}
	part, err := storage.PartNode(disk, data.N)
	if err != nil {
		return nil, nil, err
	}
	if part != node || data.End-data.Start+1 != oldSize || newSize <= 0 || newSize >= oldSize || newSize%2048 != 0 {
		return nil, nil, fault.New(fault.Recovery, "Userdata GPT geometry changed / userdata GPT 几何已变化")
	}
	table, err := gpt.Table(first)
	if err != nil {
		return nil, nil, err
	}
	scale := int64(info.SectorSize / 512)
	if (data.Start+newSize)%scale != 0 {
		return nil, nil, fault.New(fault.Invalid, "Target is not aligned to the logical block size")
	}
	binary.LittleEndian.PutUint64(table[(data.N-1)*128+40:], uint64((data.Start+newSize)/scale-1))
	newFirst, newLast, err := gpt.WithTable(first, last, table, sectors)
	if err != nil {
		return nil, nil, err
	}
	after, err := gpt.Read(newFirst, newLast, sectors)
	if err != nil {
		return nil, nil, err
	}
	resized, err := after.Partition("userdata")
	if err != nil {
		return nil, nil, err
	}
	if resized.End+1 != data.Start+newSize {
		return nil, nil, fault.New(fault.Invalid, "GPT candidate size differs")
	}
	return newFirst, newLast, nil
}

// Values is online_shrink.values: the key=value lines of the helper's reports.
func Values(text string) map[string]string {
	out := map[string]string{}
	for _, line := range pystr.SplitLines(text) {
		if key, value, ok := strings.Cut(line, "="); ok {
			out[key] = value
		}
	}
	return out
}
