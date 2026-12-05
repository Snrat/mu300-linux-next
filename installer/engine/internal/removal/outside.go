package removal

import (
	"bytes"
	"encoding/binary"
	"hash/crc32"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// A root outside the disk's partition table (INSTALLER-MIGRATION 7.6, G9c-3): this project's or upstream's
// installation on the TF card (A5, B4), a third party's there (C2: OpenF50's openf50sd), or this project's
// userdata image (A4). Its removal changes no partition table and needs no maintenance boot: from Android,
// the Linux slot gets Android's boot back and misc selects Android, then the image is deleted, or the card
// erased when the user chose so with ERASE (D3). Looked for only when the disk holds no installation and the
// other slot boots a Linux of this lineage.

// noContainer is what a Linux boot without any container found means (INSTALLER-MIGRATION 7.5, C6, C8).
const noContainer = "The other slot boots Linux, but no installation container was found: if it starts from a TF card, insert that card; " +
	"otherwise its root may be in RAM or in a stock partition / 另一槽是 Linux 启动镜像，但找不到它的安装容器：如果它从 TF 卡启动，请插入那张卡；" +
	"否则根可能在内存或原厂分区里"

var tfNode = regexp.MustCompile(`^/dev/block/(mmcblk[0-9]+)(p1)?$`)

// OtherSlotLinux reports whether the other slot (of Android's SLOT) boots a Linux of this lineage: its
// command line has loglevel=5.
func OtherSlotLinux(c *adb.Client, slot string) (bool, error) {
	other := "b"
	if strings.TrimPrefix(slot, "_") == "b" {
		other = "a"
	}
	out, err := c.Shell("dd if=/dev/block/by-name/boot_"+other+" bs=1 skip=44 count=1536 2>/dev/null | tr '\\000' '\\n' | head -n 1",
		true, adb.DefaultTimeout)
	if err != nil {
		return false, err
	}
	for _, word := range strings.Fields(out) {
		if word == "loglevel=5" {
			return true, nil
		}
	}
	return false, nil
}

// LinuxWithoutContainer refuses a removal on a device without a recognized container whose other slot (of
// Android's SLOT) boots a Linux of this lineage (its command line has loglevel=5): its root is in RAM or
// in a stock partition (INSTALLER-MIGRATION 7.5, C6, C8).
func LinuxWithoutContainer(c *adb.Client, slot string) error {
	linux, err := OtherSlotLinux(c, slot)
	if err != nil || !linux {
		return err
	}
	return evidence.Unsupported(noContainer)
}

// OutsideScript lists, read only, the userdata image and its earlier copy ("file PATH BYTES", regular files
// only) and, with the TF card NODE (its disk DISK), the card's sectors, start and CID ("card ...").
func OutsideScript(node, disk string) string {
	script := "for f in " + evidence.ImagePath + " " + evidence.ImageBackup + "; do " +
		"[ -f \"$f\" ] && [ ! -L \"$f\" ] && echo \"file $f $(stat -c %s \"$f\")\"; done; "
	if node != "" {
		script += "n=" + node + "; echo \"card $(cat /sys/class/block/$n/size) $(cat /sys/class/block/$n/start 2>/dev/null || echo 0) " +
			"$(cat /sys/class/block/" + disk + "/device/cid)\"; "
	}
	return script + "true"
}

// FindOutside looks for the roots outside the partition table (read only): the TF card the probe found,
// when it holds an ext4, then the userdata image. EXTRA is the image's earlier copy, removed with it.
func FindOutside(c *adb.Client, device probe.Device) (found []txn.Outside, extra []string, err error) {
	node, disk := "", ""
	if device.TF != "" {
		m := tfNode.FindStringSubmatch(device.TF)
		if m == nil {
			return nil, nil, fault.New(fault.Invalid, "Unsupported TF card node / TF 卡节点不受支持: %s", device.TF)
		}
		node, disk = strings.TrimPrefix(device.TF, "/dev/block/"), m[1]
	}
	out, err := c.Shell(OutsideScript(node, disk), true, adb.DefaultTimeout)
	if err != nil {
		return nil, nil, err
	}
	var image *txn.Outside
	var card *txn.Outside
	for _, line := range sh.Lines(out) {
		fields := strings.Fields(line)
		switch {
		case len(fields) == 3 && fields[0] == "file":
			size, err := strconv.ParseInt(fields[2], 10, 64)
			if err != nil || size < 0 {
				return nil, nil, fault.New(fault.Invalid, "Invalid userdata image size")
			}
			switch fields[1] {
			case evidence.ImagePath:
				image = &txn.Outside{Kind: "image", Path: evidence.ImagePath, Bytes: size}
			case evidence.ImageBackup:
				extra = append(extra, evidence.ImageBackup)
			default:
				return nil, nil, fault.New(fault.Invalid, "Unexpected file in the installation scan")
			}
		case (len(fields) == 3 || len(fields) == 4) && fields[0] == "card" && node != "":
			sectors, err := strconv.ParseInt(fields[1], 10, 64)
			if err != nil || sectors <= 0 {
				return nil, nil, fault.New(fault.Invalid, "Invalid TF card size")
			}
			identity := &txn.TFIdentity{Sectors: sectors, Start: fields[2]}
			if len(fields) == 4 {
				identity.CID = fields[3]
			}
			card = &txn.Outside{Kind: "tf", Path: device.TF, Bytes: sectors * 512, Card: identity}
		default:
			return nil, nil, fault.New(fault.Invalid, "Unexpected output of the installation scan")
		}
	}
	if card != nil {
		// only a card holding an ext4 can hold an installation
		sb, err := c.Read("dd if="+card.Path+" bs=1024 skip=1 count=1 2>/dev/null", -1)
		if err != nil {
			return nil, nil, err
		}
		if len(sb) == 1024 && sb[56] == 0x53 && sb[57] == 0xef {
			found = append(found, *card)
		}
	}
	if image != nil {
		found = append(found, *image)
	} else {
		extra = nil
	}
	return found, extra, nil
}

// AndroidSelectable checks misc's boot control (its 32 bytes at 2048) before a removal done from Android in
// SLOT: the AOSP block valid with two slots, Android's slot marked successful and not corrupted, and the
// Linux slot not chosen before it (OpenF50's lock keeps it so; INSTALLER-MIGRATION 7.4).
func AndroidSelectable(bc []byte, slot string) error {
	current, opposite := 12, 14
	if slot == "b" {
		current, opposite = 14, 12
	}
	if len(bc) != 32 || !bytes.Equal(bc[4:8], []byte("BCAB")) || bc[8] != 1 || bc[9]&7 != 2 ||
		crc32.ChecksumIEEE(bc[:28]) != binary.LittleEndian.Uint32(bc[28:]) || bc[current]&0x80 == 0 || bc[13]&1 != 0 || bc[15]&1 != 0 {
		return fault.New(fault.Recovery, "Android boot control is not healthy / Android 启动控制尚未就绪")
	}
	if bc[opposite]&15 > bc[current]&15 && ((bc[opposite]>>4)&7 > 1 || bc[opposite]&0x80 != 0) {
		return fault.New(fault.Recovery, "The Linux slot still boots before Android; switch to Android with that system's own switch first / "+
			"Linux 槽仍优先于 Android 启动，请先用该系统自己的开关切回 Android")
	}
	return nil
}

// Digests are the SHA-256 of both boots: Android's (SLOT) and the Linux slot's, in one command.
func Digests(c *adb.Client, slot string) (android, linux string, err error) {
	other := map[string]string{"a": "b", "b": "a"}[slot]
	out, err := c.Shell("sha256sum /dev/block/by-name/boot_"+slot+" /dev/block/by-name/boot_"+other, true, adb.DefaultTimeout)
	if err != nil {
		return "", "", err
	}
	sums := map[string]string{}
	for _, line := range sh.Lines(out) {
		fields := strings.Fields(line)
		if len(fields) == 2 && len(fields[0]) == 64 {
			sums[strings.TrimPrefix(fields[1], "/dev/block/by-name/")] = fields[0]
		}
	}
	android, linux = sums["boot_"+slot], sums["boot_"+other]
	if android == "" || linux == "" {
		return "", "", fault.New(fault.Invalid, "Cannot read the boots' digests / 无法读取启动分区摘要")
	}
	return android, linux, nil
}

// prepareOutside plans the removal of a root outside the partition table: the root proven, the questions
// asked (MIGRATE for a third party's, the TF card kept or erased, ERASE for systems other than OpenWrt the
// removal deletes), Android's boot control and both boots read. Nothing is written.
func prepareOutside(r Request) (*Plan, error) {
	device, c := r.Device, r.Client
	found, extra, err := FindOutside(c, device)
	if err != nil {
		return nil, err
	}
	if len(found) == 0 {
		return nil, evidence.Unsupported(noContainer)
	}
	profileName := r.Package.Profile
	in := evidence.Installation{Client: c, Storage: device.Storage, Slot: device.Slot,
		Native: profileName == "u30pro" || profileName == "f50pro", Recovery: r.Recovery, Notice: r.Notice}
	var proof *txn.InstallationProof
	var where txn.Outside
	var refused error
	for _, o := range found {
		p, err := in.InspectOutside(o)
		if err == nil {
			proof, where = p, o
			break
		}
		if fault.Of(err) != fault.Recovery {
			return nil, err
		}
		if refused == nil {
			refused = err
		}
	}
	if proof == nil {
		return nil, refused
	}
	if proof.Source != "fusion" {
		if err := SameBootchain(c); err != nil {
			return nil, err
		}
	}
	slot := strings.TrimPrefix(device.Slot, "_")
	bc, err := c.Read("dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 2>/dev/null", -1)
	if err != nil {
		return nil, err
	}
	if err := AndroidSelectable(bc, slot); err != nil {
		return nil, err
	}
	android, linux, err := Digests(c, slot)
	if err != nil {
		return nil, err
	}
	leftovers, err := FindLeftovers(c)
	if err != nil {
		return nil, err
	}
	var layout [2][]byte
	if device.GPT != nil {
		layout = [2][]byte{device.GPT.First, device.GPT.Last}
	}
	container := &Container{Kind: where.Kind, Name: where.Path, Label: proof.Label, Bytes: where.Bytes}
	migrateAuthorized := false
	if proof.Source == "third-party" {
		fingerprint, err := Question(device, layout, proof, "migrate_third_party")
		if err != nil {
			return nil, err
		}
		if r.Confirmed == nil || !r.Confirmed("migrate_third_party", fingerprint) {
			return nil, &NeedsConfirmation{Kind: "migrate_third_party", Fingerprint: fingerprint, Container: container,
				Systems: proof.Systems}
		}
		migrateAuthorized = true
	}
	// the card is kept unless the user chooses to erase it (D3: confirmed with ERASE); the image always goes
	erase := false
	if where.Kind == "tf" {
		if r.EraseCard == nil {
			return nil, &NeedsConfirmation{Kind: "tf_card", Container: container, Systems: proof.Systems}
		}
		erase = *r.EraseCard
	} else if r.EraseCard != nil {
		return nil, fault.New(fault.Invalid, "This removal has no TF card to erase / 这次卸载没有要清空的 TF 卡")
	}
	systemsAuthorized := false
	if (where.Kind == "image" || erase) && len(proof.Others()) > 0 {
		fingerprint, err := Question(device, layout, proof, "erase_systems")
		if err != nil {
			return nil, err
		}
		if r.Confirmed == nil || !r.Confirmed("erase_systems", fingerprint) {
			return nil, &NeedsConfirmation{Kind: "erase_systems", Fingerprint: fingerprint, Systems: proof.Systems}
		}
		systemsAuthorized = true
	}
	userdata := device.UserdataBytes
	decided := &txn.Plan{Method: "uninstall", Target: where.Path, Offline: txn.Ref(false), DataAction: "keep",
		OpenWrtBytes: where.Bytes, AndroidBytes: userdata, PreviousAndroidBytes: txn.Ref(userdata),
		ReclaimedBytes: txn.Ref(int64(0)), LayoutSource: "device", Container: where.Kind, EraseCard: erase,
		Leftovers: leftovers}
	state := &txn.Uninstall{Action: "keep", SystemsAuthorized: systemsAuthorized, MigrateAuthorized: migrateAuthorized,
		InstallationEvidence: proof, AndroidSHA256: android,
		Outside: &txn.OutsideRemoval{Outside: where, LinuxSHA256: linux, Erase: erase, Extra: extra}}
	return &Plan{Plan: decided, Uninstall: state}, nil
}
