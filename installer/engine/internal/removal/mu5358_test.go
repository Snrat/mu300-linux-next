package removal

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"hash/crc32"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"unicode/utf16"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// fakeADB in the environment makes this test binary adb for a device whose serial is the JSON file of its
// fakeDisk: the tests run in parallel, each with its own.
const fakeADB = "FUSION_REMOVAL_TEST_ADB"

// fakeDisk is a device's storage by what the tests put there: bytes at byte offsets of mmcblk0 (decimal keys)
// and the first bytes of other nodes; everything else reads as zeros.
type fakeDisk struct {
	Disk  map[string][]byte
	Nodes map[string][]byte
}

func (d fakeDisk) read(node string, off, n int64) []byte {
	out := make([]byte, n)
	segments := map[string][]byte{"0": d.Nodes[node]}
	if node == "mmcblk0" {
		segments = d.Disk
	}
	for key, data := range segments {
		at, _ := strconv.ParseInt(key, 10, 64)
		if from, to := max(at, off), min(at+int64(len(data)), off+n); from < to {
			copy(out[from-off:], data[from-at:to-at])
		}
	}
	return out
}

var ddRead = regexp.MustCompile(`dd if=/dev/block/(?:by-name/)?(\S+) bs=(\d+)(?: skip=(\d+))?(?: count=(\d+))?`)

// answerADB is adb for the storage reads of a removal plan (adb.Client's PullBinary and Shell).
func answerADB(args []string) int {
	if len(args) < 4 || args[0] != "-s" {
		fmt.Fprintln(os.Stderr, "no serial")
		return 1
	}
	state, args := args[1], args[2:]
	var disk fakeDisk
	raw, err := os.ReadFile(state)
	if err == nil {
		err = json.Unmarshal(raw, &disk)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	if args[0] == "pull" {
		data, _ := os.ReadFile(state + ".pull")
		if os.WriteFile(args[2], data, 0o600) != nil {
			return 1
		}
		return 0
	}
	script := strings.Join(args[1:], " ")
	var data []byte
	if m := ddRead.FindStringSubmatch(script); m != nil {
		number := func(text string, absent int64) int64 {
			if n, err := strconv.ParseInt(text, 10, 64); err == nil {
				return n
			}
			return absent
		}
		size := number(m[2], 512)
		data = disk.read(m[1], number(m[3], 0)*size, number(m[4], 1)*size)
		log, _ := os.OpenFile(state+".reads", os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
		fmt.Fprintln(log, m[0])
		log.Close()
	}
	switch {
	case strings.Contains(script, "df -Pk"):
		fmt.Println("99999999")
	case strings.Contains(script, "sha256sum") && strings.Contains(script, "/data.bin"):
		os.WriteFile(state+".pull", data, 0o600)
		sum := sha256.Sum256(data)
		text := hex.EncodeToString(sum[:])
		fmt.Printf("%d\n%s  data.bin\n%s  -\n", len(data), text, text)
	case strings.Contains(script, "od -An -tx1"):
		fmt.Printf("% x\n", data)
	case strings.Contains(script, "head -n 1"): // OtherSlotLinux
		fmt.Println(strings.SplitN(string(data), "\x00", 2)[0])
	}
	return 0
}

func TestMain(m *testing.M) {
	if os.Getenv(fakeADB) != "" {
		os.Exit(answerADB(os.Args[1:]))
	}
	os.Setenv(fakeADB, "1")
	os.Exit(m.Run())
}

const (
	diskSectors = int64(122159104) // a 58.25 GiB eMMC
	usableEnd   = int64(122155008) // the sector after its last usable one
)

type entry struct {
	name       string
	start, end int64
}

// tables are both GPT copies of a disk with PARTS (the first and the last bytes of the disk).
func tables(parts []entry) (first, last []byte) {
	le := binary.LittleEndian
	entries := make([]byte, 128*128)
	for i, p := range parts {
		e := entries[i*128:]
		e[0], e[16] = 1, byte(i+1)
		le.PutUint64(e[32:], uint64(p.start))
		le.PutUint64(e[40:], uint64(p.end))
		for j, u := range utf16.Encode([]rune(p.name)) {
			le.PutUint16(e[56+2*j:], u)
		}
	}
	header := func(current, backup, table int64) []byte {
		h := make([]byte, 512)
		copy(h, "EFI PART")
		le.PutUint32(h[8:], 0x10000)
		le.PutUint32(h[12:], 92)
		for at, v := range map[int]int64{24: current, 32: backup, 40: 34, 48: usableEnd - 1, 72: table} {
			le.PutUint64(h[at:], uint64(v))
		}
		h[56] = 7
		le.PutUint32(h[80:], 128)
		le.PutUint32(h[84:], 128)
		le.PutUint32(h[88:], crc32.ChecksumIEEE(entries))
		le.PutUint32(h[16:], crc32.ChecksumIEEE(h[:92]))
		return h
	}
	mbr := make([]byte, 512)
	mbr[450], mbr[510], mbr[511] = 0xee, 0x55, 0xaa
	le.PutUint32(mbr[454:], 1)
	le.PutUint32(mbr[458:], uint32(diskSectors-1))
	first = append(append(mbr, header(1, diskSectors-1, 2)...), entries...)
	return first, append(append([]byte{}, entries...), header(diskSectors-1, 1, diskSectors-33)...)
}

// labelled is the start of an ext4 of SECTORS with 4 KiB blocks and LABEL.
func labelled(label string, sectors int64) []byte {
	b := make([]byte, 2048)
	sb := b[1024:]
	binary.LittleEndian.PutUint32(sb[4:], uint32(sectors/8))
	binary.LittleEndian.PutUint32(sb[24:], 2)
	sb[56], sb[57] = 0x53, 0xef
	copy(sb[120:136], label)
	return b
}

// A removal on a UMS9632 device whose disk has no mu300root names dikeckaan/mu5358-linux when that system's
// root is in either of its two places (its boot/init's find_home), and leaves it alone; every other device
// without an installation is answered as before (INSTALLER-MIGRATION 7.5, C6).
func TestMU5358(t *testing.T) {
	const (
		dump    = int64(7841792)           // fulldumpdb, 2 GiB
		dumpEnd = int64(7841792 + 4194304) // the sector after it
		data    = int64(12275712)          // userdata
		region  = int64(113766400)         // a 4 GiB region its installer made: a 4096-sector boundary
		log     = usableEnd - 2048         // its own log: the last MiB, behind the file system
	)
	none := "Boot rooted Android with an installed internal partition"
	unsupported := "no installation container was found"
	for _, c := range []struct {
		name     string
		platform string
		dataEnd  int64            // the sector after userdata
		at       map[int64]string // ext4 labels by the sector they start at
		boot     string           // the other slot's boot command line
		want     string           // the refusal in English
		where    string           // and in Chinese
		reads    []string         // reads the plan must have made
		never    string           // a read it must not make
	}{
		{name: "a region its installer made", platform: "ums9632", dataEnd: region, at: map[int64]string{region: "mu5358root"},
			want:  "dikeckaan/mu5358-linux is installed on this device (in the unallocated space behind userdata, sector 113766400)",
			where: "（userdata 之后的空间，第 113766400 扇区）"},
		{name: "a region behind an unaligned userdata", platform: "ums9632", dataEnd: region - 2048, at: map[int64]string{region: "mu5358root"},
			want:  "dikeckaan/mu5358-linux is installed on this device (in the unallocated space behind userdata, sector 113766400)",
			where: "（userdata 之后的空间，第 113766400 扇区）"},
		{name: "fulldumpdb", platform: "ums9632", dataEnd: usableEnd, at: map[int64]string{dump: "mu5358root"},
			want:  "dikeckaan/mu5358-linux is installed on this device (in the stock partition fulldumpdb)",
			where: "（原厂分区 fulldumpdb）"},
		{name: "both: its init starts fulldumpdb's", platform: "ums9632", dataEnd: region,
			at:   map[int64]string{dump: "mu5358root", region: "mu5358root"},
			want: "dikeckaan/mu5358-linux is installed on this device (in the stock partition fulldumpdb)", where: "（原厂分区 fulldumpdb）"},
		// what must be answered as before
		{name: "stock", platform: "ums9632", dataEnd: usableEnd, want: none, reads: []string{"dd if=/dev/block/mmcblk0p4 bs=512 skip=2 count=2"}},
		{name: "free space", platform: "ums9632", dataEnd: region, want: none},
		{name: "another ext4 in fulldumpdb", platform: "ums9632", dataEnd: usableEnd, at: map[int64]string{dump: "dump"}, want: none},
		{name: "a label that only begins like it", platform: "ums9632", dataEnd: region, at: map[int64]string{region: "mu5358root2"}, want: none},
		{name: "its region's label one boundary further", platform: "ums9632", dataEnd: region - 4096, at: map[int64]string{region: "mu5358root"}, want: none},
		{name: "an MU300 model is not read for it", platform: "ums9620", dataEnd: region,
			at: map[int64]string{dump: "mu5358root", region: "mu5358root"}, want: none, never: "mmcblk0p4"},
		{name: "a Linux of this lineage in the other slot comes first", platform: "ums9632", dataEnd: region,
			at: map[int64]string{region: "mu5358root"}, boot: "console=tty0 loglevel=5", want: unsupported, never: "mmcblk0p4"},
		{name: "no fulldumpdb", platform: "ums9632", dataEnd: usableEnd, want: none, never: "mmcblk0p4"},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			parts := []entry{{"misc", 2048, 4095}, {"boot_a", 4096, 135167}, {"boot_b", 135168, 266239},
				{"fulldumpdb", dump, dumpEnd - 1}, {"userdata", data, c.dataEnd - 1}}
			if c.name == "no fulldumpdb" {
				parts[3].name = "blackbox"
			}
			first, last := tables(parts)
			disk := fakeDisk{Disk: map[string][]byte{"0": first, strconv.FormatInt((diskSectors-33)*512, 10): last},
				Nodes: map[string][]byte{"boot_b": append(make([]byte, 44), c.boot...)}}
			for sector, label := range c.at {
				if sector == dump {
					disk.Nodes["mmcblk0p4"] = labelled(label, 2047*2048)
				} else {
					disk.Disk[strconv.FormatInt(sector*512, 10)] = labelled(label, log-sector)
				}
			}
			state := filepath.Join(t.TempDir(), "disk.json")
			raw, err := json.Marshal(disk)
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(state, raw, 0o600); err != nil {
				t.Fatal(err)
			}
			su := ""
			client := &adb.Client{Exe: os.Args[0], Serial: state, Su: &su}
			inventory := storage.NewInventory()
			inventory.SetText("NODE", "mmcblk0p5")
			inventory.SetInt("DISK_SIZE", diskSectors)
			inventory.SetInt("SECTOR_SIZE", 512)
			space, err := probe.ReadGPT(client, inventory)
			if err != nil {
				t.Fatal(err)
			}
			if found, err := evidence.Candidates(client, "mmcblk0", space); err != nil || c.where != "" && len(found.Candidates) > 0 {
				t.Fatalf("a removal would try to prove it: %+v %v", found, err)
			}
			device := &txn.Device{Serial: state, Readiness: "ready", Platform: c.platform, Slot: "_a", Root: true, Storage: inventory, GPT: space}
			_, err = Prepare(Request{Client: client, Device: device, Package: txn.Package{Profile: "u30pro"}})
			if fault.Of(err) != fault.Recovery || !strings.Contains(err.Error(), c.want) || !strings.Contains(err.Error(), c.where) {
				t.Fatalf("%v", err)
			}
			if c.where != "" {
				for _, step := range []string{"web installer, restart Android once, then install Fusion", "nothing was changed", "网页安装器卸载，重启一次 Android，再安装 Fusion", "设备未做改动"} {
					if !strings.Contains(err.Error(), step) {
						t.Errorf("lacks %q: %v", step, err)
					}
				}
			}
			reads, err := os.ReadFile(state + ".reads")
			if err != nil {
				t.Fatal(err)
			}
			for _, want := range c.reads {
				if !strings.Contains(string(reads), want) {
					t.Errorf("did not read %q:\n%s", want, reads)
				}
			}
			if c.never != "" && strings.Contains(string(reads), c.never) {
				t.Errorf("read %s:\n%s", c.never, reads)
			}
		})
	}
}
