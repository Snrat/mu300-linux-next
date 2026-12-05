package evidence

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/decimal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Installation is what inspect_installation needs of the operation (the adapter).
type Installation struct {
	Client  *adb.Client
	Storage storage.Inventory // the device's storage inventory (with ROOT, ROOT_START, ROOT_SIZE)
	Slot    string            // Android's slot, "_a" or "_b"
	Native  bool              // a U30 Pro / F50 Pro package: a staged maintenance boot is recognized
	// ReadGPT reads the disk's partition tables again.
	ReadGPT func() (*gpt.Space, error)
	// BootBackup, when set, is the original Linux boot (a checksummed backup) to read instead of the
	// live one, whose signature an interrupted, verified write may have replaced.
	BootBackup []byte
	// Recovery, when set, allows a pending ext4 journal: it holds the device locks while Android's
	// e2fsck replays only the journal, and releases them with the function it returns.
	Recovery func() (func(), error)
	// Notice reports a notice code to the frontend.
	Notice func(code string)
}

func digest(data []byte) string { s := sha256.Sum256(data); return hex.EncodeToString(s[:]) }

var openwrtIdentity = regexp.MustCompile(`(?m)^DISTRIB_ID=['"]OpenWrt['"]$`)
var backupRead = regexp.MustCompile(`^dd if=/dev/block/by-name/boot_[ab] bs=(\d+)(?: skip=(\d+))? count=(\d+) 2>/dev/null$`)

// cardNode is a TF card's kernel node: the card or its first partition (probe's TF).
var cardNode = regexp.MustCompile(`^mmcblk[0-9]+(?:p1)?$`)

// ImagePath is this project's userdata image (INSTALLER-MIGRATION 2.1, A4), and ImageBackup the copy of
// an earlier one its reinstallation keeps.
const (
	ImagePath   = "/data/mu300linux/openwrt.ext4"
	ImageBackup = ImagePath + ".backup"
)

// target is what a proof reads: a partition or a raw region of the disk (root), or a root outside the
// partition table (outside: the TF card's node, or the userdata image's file).
type target struct {
	root     Root
	outside  *txn.Outside
	region   bool
	node     string // the partition, the disk of a region, the card; "" for the image
	disk     string
	capacity int64
}

// card reports a root on the TF card, image one in the userdata image.
func (t target) card() bool  { return t.outside != nil && t.outside.Kind == "tf" }
func (t target) image() bool { return t.outside != nil && t.outside.Kind == "image" }

// source is the file a read of the root opens.
func (t target) source() string {
	if t.image() {
		return t.outside.Path
	}
	return "/dev/block/" + t.node
}

// Inspect is install_evidence.inspect_installation: fresh, device-bound proof of a completed OpenWrt
// installation in ROOT (both GPT copies already validated by the caller): the partition idle, the
// installed Linux boot in the other slot with a completed internal-partition route, and the system's
// marker files in its ext4. Any doubt is RecoveryRequired; nothing is changed, except that a pending
// journal of a proven installation is replayed when Recovery is given.
func (in Installation) Inspect(root Root) (*txn.InstallationProof, error) {
	return checked(in.inspect(root))
}

// InspectOutside is Inspect for a root outside the disk's partition table (INSTALLER-MIGRATION 7.6, G9c-3):
// this project's or upstream's installation on the TF card (or a third party's, OpenF50's openf50sd), or
// this project's userdata image. The card or the image must be idle, and the other slot's Linux boot must
// be the one that starts from it.
func (in Installation) InspectOutside(o txn.Outside) (*txn.InstallationProof, error) {
	return checked(in.inspectOutside(o))
}

func checked(proof *txn.InstallationProof, err error) (*txn.InstallationProof, error) {
	if err == nil {
		return proof, nil
	}
	switch fault.Of(err) {
	case fault.Invalid, fault.Missing, fault.WrongType:
		return nil, fault.New(fault.Recovery, "Cannot verify the OpenWrt installation on this device / 无法核实设备上的 OpenWrt 安装；分区布局未修改: %s", err.Error())
	}
	return nil, err
}

func (in Installation) inspect(root Root) (*txn.InstallationProof, error) {
	s := in.Storage
	disk, err := storage.DiskNode(s.String("NODE"))
	if err != nil {
		return nil, err
	}
	region := root.Layout == Layout
	node := disk
	if !region {
		if node, err = storage.PartNode(disk, root.N); err != nil {
			return nil, err
		}
	}
	capacity := (root.End - root.Start + 1) * 512
	if region {
		if s.String("ROOT_LAYOUT") != Layout {
			return nil, fault.New(fault.Invalid, "Raw root is not an upstream MU300 layout")
		}
		space, err := in.ReadGPT()
		if err != nil {
			return nil, err
		}
		if _, err := Geometry(space, root.Start, capacity/512); err != nil {
			return nil, err
		}
	}
	if s.String("ROOT") != node || s.Int("ROOT_START") != root.Start || s.Int("ROOT_SIZE")*512 != capacity {
		return nil, fault.New(fault.Invalid, "Kernel OpenWrt node differs from verified GPT; reboot Android / 内核分区节点与 GPT 不符，请重启 Android")
	}
	// Android must not have the target mounted or mapped; only metadata of this partition is read
	script := IdleScript(disk)
	if !region {
		script = partitionIdle(node)
	}
	if err := in.idle(script); err != nil {
		return nil, err
	}
	return in.prove(target{root: root, region: region, node: node, disk: disk, capacity: capacity})
}

func (in Installation) inspectOutside(o txn.Outside) (*txn.InstallationProof, error) {
	if in.Native {
		return nil, Unsupported("Removing a TF or userdata-image installation on U30 Pro / F50 Pro is not supported yet / 暂不支持卸载 U30 Pro / F50 Pro 上的 TF 或 userdata 镜像安装")
	}
	t := target{outside: &o, capacity: o.Bytes}
	if o.Bytes <= 0 || o.Bytes%512 != 0 {
		return nil, fault.New(fault.Invalid, "Invalid OpenWrt container size")
	}
	switch o.Kind {
	case "tf":
		t.node = strings.TrimPrefix(o.Path, "/dev/block/")
		if !strings.HasPrefix(o.Path, "/dev/block/") || !cardNode.MatchString(t.node) {
			return nil, fault.New(fault.Invalid, "Unsupported TF card node")
		}
		if err := in.idle(partitionIdle(t.node)); err != nil {
			return nil, err
		}
	case "image":
		if o.Path != ImagePath {
			return nil, fault.New(fault.Invalid, "Unsupported userdata image")
		}
		if err := in.idle(ImageIdleScript(o.Path, o.Bytes)); err != nil {
			return nil, err
		}
	default:
		return nil, fault.New(fault.Invalid, "Unsupported OpenWrt container")
	}
	return in.prove(t)
}

// BlockIdleScript prints IDLE when nothing holds the block NODE and it is not mounted.
func BlockIdleScript(node string) string { return partitionIdle(node) }

// partitionIdle prints IDLE when nothing holds the block NODE and it is not mounted.
func partitionIdle(node string) string {
	return "set -e; n=" + node + "; h=$(ls -A /sys/class/block/$n/holders); " +
		"d=$(cat /sys/class/block/$n/dev); " +
		"m=$(awk -v n=\"$d\" '$3==n {print \"BUSY\"}' /proc/self/mountinfo); " +
		"if [ -z \"$h$m\" ]; then echo IDLE; else echo BUSY; fi"
}

// ImageIdleScript prints IDLE when the userdata image PATH is a regular file of SIZE bytes that no loop
// device is backed by.
func ImageIdleScript(path string, size int64) string {
	return "set -e; f=" + path + "; [ -f \"$f\" ] && [ ! -L \"$f\" ]; " +
		"[ \"$(stat -c %s \"$f\")\" = " + strconv.FormatInt(size, 10) + " ]; " +
		"for b in /sys/class/block/loop*/loop/backing_file; do [ -r \"$b\" ] || continue; " +
		"case \"$(cat \"$b\")\" in \"$f\"|\"$f (deleted)\") echo BUSY; exit 0;; esac; done; echo IDLE"
}

func (in Installation) idle(script string) error {
	idle, err := in.Client.Shell(script, true, adb.DefaultTimeout)
	if err != nil {
		return err
	}
	if strings.TrimSpace(idle) != "IDLE" {
		return fault.New(fault.Invalid, "OpenWrt partition is mounted or mapped / OpenWrt 分区仍被挂载或映射，请先释放占用")
	}
	return nil
}

func (in Installation) prove(t target) (*txn.InstallationProof, error) {
	c, s := in.Client, in.Storage
	root, region, capacity := t.root, t.region, t.capacity
	slot := strings.TrimPrefix(in.Slot, "_")
	other := "b"
	if slot == "b" {
		other = "a"
	}
	readBoot := func(command string) ([]byte, error) { return c.Read(command, -1) }
	var bootSize int64
	if in.BootBackup == nil {
		out, err := c.Shell("blockdev --getsize64 /dev/block/by-name/boot_"+other, true, adb.DefaultTimeout)
		if err != nil {
			return nil, err
		}
		if bootSize, err = decimal.Int(out); err != nil {
			return nil, err
		}
	} else {
		bootSize = int64(len(in.BootBackup))
		readBoot = func(command string) ([]byte, error) {
			m := backupRead.FindStringSubmatch(command)
			if m == nil {
				return nil, fault.New(fault.Invalid, "Unsupported backup metadata read")
			}
			bs, _ := strconv.ParseInt(m[1], 10, 64)
			skip, _ := strconv.ParseInt("0"+m[2], 10, 64)
			count, _ := strconv.ParseInt(m[3], 10, 64)
			from, to := min(bs*skip, bootSize), min(bs*(skip+count), bootSize)
			return in.BootBackup[from:to], nil
		}
	}
	native := in.Native && !region && t.outside == nil
	info, err := boot.InspectLinux(readBoot, bootSize, "mu300", other, native)
	if err != nil {
		return nil, err
	}
	start := 4096 + (info.KernelBytes+4095)&^4095
	size, count := info.RamdiskBytes, (info.RamdiskBytes+4095)/4096
	ram, err := readBoot(fmt.Sprintf("dd if=/dev/block/by-name/boot_%s bs=4096 skip=%d count=%d 2>/dev/null", other, start/4096, count))
	if err != nil {
		return nil, err
	}
	if int64(len(ram)) != count*4096 {
		return nil, fault.New(fault.Invalid, "Incomplete installed ramdisk")
	}
	files := map[string][]byte{}
	wanted := map[string]bool{"init": true, "etc/mu300-android-slot": true, "etc/mu300-desktop-root-mode": true,
		"etc/mu300-desktop-identity": true, "etc/mu300-desktop-prepare": true, "etc/misc-bc-slot-a.bin": true,
		"etc/misc-bc-slot-b.bin": true}
	err = boot.RamdiskEntries(ram[:size], func(e boot.Entry) error {
		if wanted[e.Name] {
			if e.Mode&0o170000 != 0o100000 || len(e.Data) > 256<<10 {
				return fault.New(fault.Invalid, "Unsupported installed boot evidence")
			}
			files[e.Name] = e.Data
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	trim := func(b []byte) []byte { return bytes.Trim(b, " \t\n\r\v\f") }
	init := files["init"]
	upstream := false
	source := "fusion"
	type marker struct {
		path     string
		expected []byte // nil: any value
	}
	var paths []marker
	present := func(name string) bool { _, ok := files[name]; return ok }
	switch {
	case info.Maintenance:
		// a new removal backs up today's state; the old maintenance image identifies only the inactive boot
		if !bytes.Contains(init, []byte("# U30PRO-MU300 storage bootstrap")) ||
			!bytes.Contains(init, []byte("exec /bin/busybox sh /openwrt-uninstall/worker.sh")) ||
			string(trim(files["etc/mu300-android-slot"])) != slot {
			return nil, fault.New(fault.Invalid, "Unrecognized native maintenance boot / 无法识别本机维护启动镜像")
		}
		paths = []marker{{"openwrt/etc/mu300/desktop-mode", []byte("part")}, {".mu300/boot-os", nil},
			{"openwrt/etc/openwrt_release", nil}, {"openwrt/etc/mu300/platform", []byte("u30pro")}}
	case !present("etc/mu300-desktop-root-mode") && (present("etc/misc-bc-slot-a.bin") || present("etc/misc-bc-slot-b.bin")) &&
		bytes.Contains(init, []byte("is_mu300root()")) && bytes.Contains(init, []byte("find_root_offset()")):
		// upstream MU300's boot: its device segment without this project's root mode (INSTALLER-MIGRATION
		// 7.6); this project's desktop boots keep upstream's two functions in their init (6.3)
		if t.image() {
			return nil, fault.New(fault.Invalid, "Upstream's boot does not start a userdata image / 上游的启动镜像不从 userdata 镜像启动")
		}
		upstream, source = true, "upstream"
		paths = []marker{{".mu300/boot-os", nil}}
	case !present("etc/mu300-desktop-root-mode"):
		// neither this project's boot nor upstream's: a third-party installation (INSTALLER-MIGRATION 7.6),
		// whose effective init must be a script (Android's is a program) naming the container's label
		if in.Native {
			return nil, Unsupported("Third-party installations on U30 Pro / F50 Pro are not supported / 暂不支持 U30 Pro / F50 Pro 上的第三方安装")
		}
		if !bytes.HasPrefix(init, []byte("#!")) {
			return nil, Unsupported("The other slot's boot runs no Linux init script / 另一槽启动镜像的 init 不是 Linux 启动脚本")
		}
		if t.image() {
			return nil, fault.New(fault.Invalid, "Another system's boot does not start this project's userdata image / 别的系统的启动镜像不从本项目的 userdata 镜像启动")
		}
		source = "third-party"
	default:
		// install-part boots keep their mode after a successful install; the root's markers tell them apart.
		// A root outside the partition table has its own mode: sd for the TF card, data-image for the image
		mode := string(trim(files["etc/mu300-desktop-root-mode"]))
		_, preparing := files["etc/mu300-desktop-prepare"]
		storageInit := bytes.Contains(init, []byte("/etc/mu300-desktop-storage.sh"))
		marked := "part"
		switch {
		case t.card():
			marked = "sd"
			if mode != marked || !storageInit {
				return nil, fault.New(fault.Invalid, "Installed MU300 boot does not start from the TF card / 已安装的 MU300 启动镜像不从 TF 卡启动")
			}
		case t.image():
			marked = "data-image"
			if mode != marked || !storageInit {
				return nil, fault.New(fault.Invalid, "Installed MU300 boot does not start the userdata image / 已安装的 MU300 启动镜像不从 userdata 镜像启动")
			}
		case mode != "part" && mode != "install-part" || preparing || !storageInit:
			return nil, fault.New(fault.Invalid, "Installed MU300 boot has no completed internal-partition route / 已安装的 MU300 启动镜像未确认完成内置分区安装")
		}
		if t.outside == nil && s.String("ROOT_NAME") != "" {
			// this project's partition is named mu300root (or e5root); another container is not its own
			return nil, fault.New(fault.Invalid, "This project's boot with another installation's partition / 本项目的启动镜像配的是别的分区")
		}
		paths = []marker{{"openwrt/etc/mu300/desktop-mode", []byte(marked)}, {".mu300/boot-os", nil},
			{"openwrt/etc/openwrt_release", nil}}
	}
	thirdParty := source == "third-party"
	read := func(offset, length int64) ([]byte, error) {
		base := int64(0)
		if region {
			base = root.Start * 512
		}
		begin, end := (base+offset)/512, (base+offset+length+511)/512
		raw, err := c.Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=%d 2>/dev/null", t.source(), begin, end-begin), -1)
		if err != nil {
			return nil, err
		}
		if int64(len(raw)) != (end-begin)*512 {
			return nil, fault.New(fault.Invalid, "Incomplete OpenWrt partition read")
		}
		return raw[offset%512 : offset%512+length], nil
	}
	fs, err := NewExt4(read, capacity, in.Recovery != nil)
	if err != nil {
		return nil, err
	}
	if region && source == "fusion" {
		return nil, fault.New(fault.Invalid, "Raw region boot does not implement the upstream layout")
	}
	if (region || thirdParty && t.outside == nil) && fs.FilesystemLimit() != capacity {
		return nil, fault.New(fault.Invalid, "Raw MU300 extent does not match its filesystem size / MU300 裸区域范围与文件系统容量不符")
	}
	label := string(bytes.TrimRight(fs.Super[120:136], "\x00"))
	if thirdParty {
		if err := ThirdPartyLabel(label); err != nil {
			return nil, err
		}
		if !bytes.Contains(init, []byte(label)) {
			return nil, Unsupported("The other slot's Linux boot does not name the container's label / 另一槽的 Linux 启动镜像没有引用容器的标签: %s", label)
		}
	}
	// the label each boot looks for: mu300sd on the TF card (this project's and upstream's), mu300root in the
	// userdata image; an internal partition's is not checked (its GPT entry is the evidence)
	if t.card() && !thirdParty && label != "mu300sd" || t.image() && label != "mu300root" {
		return nil, fault.New(fault.Invalid, "The container's ext4 label is not the installation's / 容器的 ext4 标签与安装不符: %s", label)
	}
	os := ""
	if upstream {
		if !region && t.outside == nil {
			space, err := in.ReadGPT()
			if err != nil {
				return nil, err
			}
			found, err := Headers(c, t.disk, space)
			if err != nil {
				return nil, err
			}
			if len(found) > 0 {
				return nil, fault.New(fault.Invalid, "Both an upstream raw root and a GPT root exist / 同时存在上游裸区域系统和 GPT 系统，不能自动选择卸载目标")
			}
		}
		if label != "mu300root" && !t.card() {
			return nil, fault.New(fault.Invalid, "Upstream ext4 label is not exactly mu300root")
		}
		value, err := fs.File(".mu300/boot-os", 4096)
		if err != nil {
			return nil, err
		}
		value = trim(value)
		for i, b := range value {
			if b >= 0x80 { // bytes.decode('ascii'): a UnicodeDecodeError, which is a ValueError
				return nil, fault.New(fault.Invalid, "'ascii' codec can't decode byte 0x%02x in position %d: ordinal not in range(128)", b, i)
			}
		}
		os = string(value)
		names, err := MarkerPaths(os)
		if err != nil {
			return nil, err
		}
		paths = nil
		for _, name := range names {
			paths = append(paths, marker{name, nil})
		}
	}
	markers := map[string]string{}
	for _, m := range paths {
		value, err := fs.File(m.path, 4096)
		if err != nil {
			return nil, err
		}
		value = trim(value)
		if m.expected != nil && !bytes.Equal(value, m.expected) {
			return nil, fault.New(fault.Invalid, "Installed marker differs / 安装标记内容不符: %s", m.path)
		}
		if strings.HasSuffix(m.path, "openwrt_release") && !openwrtIdentity.Match(value) {
			return nil, fault.New(fault.Invalid, "OpenWrt distribution identity is missing / 缺少 OpenWrt 系统身份信息")
		}
		if m.path == ".mu300/boot-os" {
			allowed := map[string]bool{"android": true, "openwrt": true}
			if upstream {
				allowed = map[string]bool{"openwrt": true, "openwrt-luci": true, "ubuntu": true}
			}
			if !allowed[string(value)] {
				return nil, fault.New(fault.Invalid, "MU300 boot selector is unsupported / MU300 启动选择标记不受支持")
			}
		}
		markers[m.path] = digest(value)
	}
	if fs.NeedsRecovery {
		return in.replayJournal(t, fs, read)
	}
	// every system the root holds is listed (its markers' blocks are read already); the booted one must be
	// among them
	systems, err := fs.Systems()
	if err != nil {
		return nil, err
	}
	var marked []string
	if thirdParty {
		// a third party's every system has an os-release; its marker folders are recorded, never required
		if len(systems) == 0 {
			return nil, Unsupported("The container holds no Linux system (etc/os-release) / 容器里没有可识别的 Linux 系统（etc/os-release）")
		}
		for _, system := range systems {
			var base []string
			if system.Directory != "/" {
				base = []string{strings.TrimPrefix(system.Directory, "/")}
			}
			found, _, err := fs.within(base, "etc/os-release")
			if err != nil {
				return nil, err
			}
			if found == nil {
				return nil, Unsupported("A system in the container has no etc/os-release / 容器里的系统缺少 etc/os-release: %s", system.Directory)
			}
		}
		if marked, err = fs.MarkerDirs(); err != nil {
			return nil, err
		}
	} else {
		booted := "/openwrt"
		if upstream {
			booted = "/" + os
		}
		listed := false
		for _, s := range systems {
			listed = listed || s.Directory == booted
		}
		if !listed {
			return nil, fault.New(fault.Invalid, "The booted system has no identity / 启动的系统缺少身份信息: %s", booted)
		}
	}
	proof := &txn.InstallationProof{Version: 2, Source: source, BootHeaderSHA256: info.HeaderSHA256,
		RamdiskSHA256: digest(ram[:size]), SuperblockSHA256: digest(fs.Super), Markers: markers, Systems: systems,
		Maintenance: info.Maintenance}
	if upstream {
		proof.UpstreamOS = os
	}
	if thirdParty {
		proof.Label, proof.MarkerDirs = label, marked
	}
	if t.outside != nil {
		where := *t.outside
		proof.Outside = &where
	}
	if region {
		// upstream's leftover header inside this region's filesystem (INSTALLER-MIGRATION 7.6, M2)
		proof.LeftoverHeader = s.Int("ROOT_LEFTOVER")
	}
	if region {
		header, err := read(0, 4096)
		if err != nil {
			return nil, err
		}
		proof.RegionHeaderSHA256 = digest(header)
	}
	return proof, nil
}

// replayJournal lets Android's e2fsck replay only the journal of the proven installation, under the
// device locks, then reads everything again. The stable markers, Linux boot and GPT ownership were
// checked before; a partition is never replayed merely for its name.
func (in Installation) replayJournal(t target, fs *Ext4, read func(offset, length int64) ([]byte, error)) (*txn.InstallationProof, error) {
	root, region, capacity, node := t.root, t.region, t.capacity, t.node
	release, err := in.Recovery()
	if err != nil {
		return nil, err
	}
	defer release()
	if t.outside == nil {
		layout, err := in.ReadGPT()
		if err != nil {
			return nil, err
		}
		changed := fault.New(fault.Invalid, "Partition geometry changed before journal recovery / 日志回放前分区边界发生变化")
		if region {
			found, err := Geometry(layout, root.Start, capacity/512)
			if err != nil {
				return nil, err
			}
			if found.Start != root.Start || found.End != root.End || found.Name != root.Name {
				return nil, changed
			}
		} else {
			matching := 0
			for _, p := range layout.Parts {
				if p.N == root.N {
					matching++
					if p.Start != root.Start || p.End != root.End || p.Name != root.Name {
						return nil, changed
					}
				}
			}
			if matching != 1 {
				return nil, changed
			}
		}
	}
	current, err := read(1024, 1024)
	if err != nil {
		return nil, err
	}
	if !bytes.Equal(current, fs.Super) {
		return nil, fault.New(fault.Invalid, "OpenWrt metadata changed before journal recovery / 日志回放前 OpenWrt 元数据发生变化")
	}
	if in.Notice != nil {
		in.Notice("uninstall_journal_recovery")
	}
	e2fsck := func(device string) string {
		return "[ -x /system/bin/e2fsck ]; " +
			"rc=0; /system/bin/e2fsck -p -E journal_only " + device + " </dev/null || rc=$?; " +
			"[ \"$rc\" = 0 ] || [ \"$rc\" = 1 ]; sync"
	}
	var script string
	switch {
	case region:
		script = JournalScript(t.disk, root.Start, capacity)
	case t.image():
		script = "set -eu; [ \"$(" + ImageIdleScript(t.outside.Path, capacity) + ")\" = IDLE ]; " + e2fsck(t.outside.Path)
	default:
		script = "set -eu; n=" + node + "; "
		if t.outside == nil {
			script += "[ \"$(readlink -f /dev/block/by-name/" + sh.Quote(root.Name) + " 2>/dev/null || true)\" = /dev/block/$n ]; "
		}
		script += "[ -z \"$(ls -A /sys/class/block/$n/holders)\" ]; " +
			"d=$(cat /sys/class/block/$n/dev); " +
			"! awk -v n=\"$d\" '$3==n {found=1} END {exit !found}' /proc/self/mountinfo; " +
			"[ \"$(blockdev --getsize64 /dev/block/$n)\" = " + strconv.FormatInt(capacity, 10) + " ]; " +
			e2fsck("/dev/block/$n")
	}
	if _, err := in.Client.Shell(script, true, 120*time.Second); err != nil {
		switch fault.Of(err) {
		case fault.Connection, fault.Command, fault.IO:
			return nil, fault.New(fault.Recovery, "OpenWrt journal recovery did not complete; no partition layout was changed / OpenWrt 日志回放未完成，分区布局未修改: %s", err.Error())
		}
		return nil, err
	}
	after, err := read(1024, 1024)
	if err != nil {
		return nil, err
	}
	if !bytes.Equal(after[104:120], fs.Super[104:120]) {
		return nil, fault.New(fault.Invalid, "Filesystem identity changed during journal recovery / 日志回放期间文件系统身份变化")
	}
	again := in
	again.Recovery = nil
	if t.outside != nil {
		return again.inspectOutside(*t.outside)
	}
	return again.Inspect(root)
}
