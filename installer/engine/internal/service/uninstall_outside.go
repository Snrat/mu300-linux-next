package service

import (
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/canon"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// outsideCard is a TF card root's node in a record: the card or its first partition, and its disk.
var outsideCard = regexp.MustCompile(`^/dev/block/(mmcblk[0-9]+)(?:p1)?$`)

// eraseMiB is how much of the card an erase clears: its first 64 MiB, as upstream's own uninstall does
// (INSTALLER-MIGRATION 3.3), which takes every ext4 superblock copy a mount looks at with it.
const eraseMiB = 64

// checkOutside refuses a record's outside root that a plan could not have made: an unknown kind, another
// file or node, an earlier copy other than the image's, an erase of anything but the card.
func checkOutside(o *txn.OutsideRemoval) error {
	bad := fault.New(fault.Recovery, "Incomplete uninstall journal / 卸载记录不完整")
	switch o.Kind {
	case "image":
		if o.Path != evidence.ImagePath || o.Erase || o.Card != nil {
			return bad
		}
		for _, x := range o.Extra {
			if x != evidence.ImageBackup {
				return bad
			}
		}
	case "tf":
		if !outsideCard.MatchString(o.Path) || o.Card == nil || len(o.Extra) > 0 {
			return bad
		}
	default:
		return bad
	}
	if o.Bytes <= 0 || len(o.LinuxSHA256) != 64 {
		return bad
	}
	return nil
}

// removeOutside carries out the removal of a root outside the disk's partition table (INSTALLER-MIGRATION
// 7.6, G9c-3), all of it from the Android that runs now, under the device locks: the installation proven
// again and the device backed up as before every write; Android's boot copied over the Linux slot's and misc
// set to Android, as every removal finishes (finishBoot); then the userdata image deleted, or the TF card's
// first 64 MiB cleared when the user chose so (ERASE); and the earlier installers' leftovers cleared. Each
// write is checked by readback and can run again.
func (s *Service) removeOutside(ctx *txn.Context) error {
	r := ctx.Record
	meta := r.Uninstall
	o := meta.Outside
	if err := checkOutside(o); err != nil {
		return err
	}
	u := &uninstaller{s: s, ctx: ctx, r: r, meta: meta, folder: filepath.Join(ctx.Directory(), "uninstall"),
		files: map[string][]byte{}}
	if err := os.MkdirAll(u.folder, 0o700); err != nil {
		return err
	}
	device, err := u.waitReady()
	if err != nil {
		return err
	}
	c := u.client()
	slot := strings.TrimPrefix(device.Slot, "_")
	if r.Effects["uninstall-final-boot"] == nil {
		// nothing written yet: the same root, the same proof, the same Linux boot as the plan's
		if err := ctx.Stage("uninstall_check", "running", nil); err != nil {
			return err
		}
		found, _, err := removal.FindOutside(c, device)
		if err != nil {
			return err
		}
		same := false
		for _, f := range found {
			same = same || canon.Equal(f, o.Outside)
		}
		if !same {
			return fault.New(fault.Recovery, "The TF card or the userdata image changed; create a new removal plan / TF 卡或 userdata 镜像已变化，请重新生成卸载计划")
		}
		profileName := r.Package.Profile
		proof, err := evidence.Installation{Client: c, Storage: device.Storage, Slot: device.Slot,
			Native: profileName == "u30pro" || profileName == "f50pro"}.InspectOutside(o.Outside)
		if err != nil {
			return err
		}
		if !canon.Equal(proof, meta.InstallationEvidence) {
			return fault.New(fault.Recovery, "Installed OpenWrt changed; create a new removal plan / 设备上的 OpenWrt 已变化，请重新生成卸载计划")
		}
		if proof.Source != "fusion" {
			if err := removal.SameBootchain(c); err != nil {
				return err
			}
		}
		bc, err := c.Read("dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 2>/dev/null", -1)
		if err != nil {
			return err
		}
		if err := removal.AndroidSelectable(bc, slot); err != nil {
			return err
		}
		if _, linux, err := removal.Digests(c, slot); err != nil {
			return err
		} else if linux != o.LinuxSHA256 {
			return fault.New(fault.Recovery, "The Linux slot's boot changed; create a new removal plan / Linux 槽的启动镜像已变化，请重新生成卸载计划")
		}
		if err := Backup(ctx, c, device); err != nil {
			return err
		}
	}
	// the Linux slot boots Android again and misc selects Android: nothing starts the old system any more
	if err := u.finishBoot(device, nil); err != nil {
		return err
	}
	superblock := meta.InstallationEvidence.SuperblockSHA256
	script := ""
	switch {
	case o.Kind == "image":
		script = imageRemoval(o, superblock)
	case o.Erase:
		script = cardErase(o, superblock)
	}
	if script != "" {
		if err := ctx.Stage("uninstall_clear", "running", nil); err != nil {
			return err
		}
		// each check before the change, and the change once: a run again finds it done
		if _, err := ctx.Effect("uninstall-outside-clear", true, func() (any, error) { return u.shell(script, noTimeout) }); err != nil {
			return err
		}
	}
	decided := r.Plan
	if len(decided.Leftovers) > 0 {
		// what earlier installers left on Android (G9c-1): checked again item by item; the removal itself is
		// complete, so a failure here is reported and can be cleared by hand
		if err := removal.CheckLeftovers(decided.Leftovers); err != nil {
			return err
		}
		if _, err := u.shell(removal.CleanupScript(decided.Leftovers), adb.DefaultTimeout); err != nil {
			switch fault.Of(err) {
			case fault.IO, fault.Connection, fault.Command, fault.Timeout:
				ctx.Log("Uninstall verified; the earlier installers' leftovers were not all cleared: "+err.Error(), "warning", "cleanup")
			default:
				return err
			}
		}
	}
	r.Result = map[string]any{"uninstalled": true, "container": o.Kind, "image_removed": o.Kind == "image",
		"card_erased": o.Erase, "android_bytes": device.UserdataBytes,
		"backup_directory": filepath.Join(ctx.Directory(), "backup"), "url": "", "temporary": false}
	return ctx.Stage("complete", "completed", nil)
}

// imageRemoval deletes the userdata image (and its earlier copy) once it is idle and still the proven
// filesystem (its superblock's SHA-256 SUPERBLOCK); a run again finds it gone.
func imageRemoval(o *txn.OutsideRemoval, superblock string) string {
	script := "set -eu; f=" + o.Path + "; if [ -e \"$f\" ]; then " +
		"[ \"$(" + evidence.ImageIdleScript(o.Path, o.Bytes) + ")\" = IDLE ]; " +
		"[ \"$(dd if=\"$f\" bs=1024 skip=1 count=1 2>/dev/null | sha256sum | cut -d\" \" -f1)\" = " + superblock + " ]; " +
		"rm -f \"$f\"; fi; [ ! -e \"$f\" ]; "
	for _, x := range o.Extra {
		script += "x=" + x + "; if [ -f \"$x\" ] && [ ! -L \"$x\" ]; then rm -f \"$x\"; fi; "
	}
	return script + "rmdir /data/mu300linux 2>/dev/null || true"
}

// cardErase clears the first 64 MiB of the card's root once it is idle, still the same card and the proven
// filesystem (SUPERBLOCK), then reads them back; a run again finds them clear.
func cardErase(o *txn.OutsideRemoval, superblock string) string {
	node := strings.TrimPrefix(o.Path, "/dev/block/")
	disk := outsideCard.FindStringSubmatch(o.Path)[1]
	mib := min(int64(eraseMiB), o.Bytes>>20)
	zeros := sha256.New()
	zeros.Write(make([]byte, mib<<20))
	count := strconv.FormatInt(mib, 10)
	head := "dd if=$dev bs=1048576 count=" + count + " 2>/dev/null | sha256sum | cut -d\" \" -f1"
	return "set -eu; n=" + node + "; dev=/dev/block/$n; " +
		"[ \"$(" + evidence.BlockIdleScript(node) + ")\" = IDLE ]; " +
		"[ \"$(cat /sys/class/block/$n/size)\" = " + strconv.FormatInt(o.Card.Sectors, 10) + " ]; " +
		"[ \"$(cat /sys/class/block/$n/start 2>/dev/null || echo 0)\" = " + sh.Quote(o.Card.Start) + " ]; " +
		"[ \"$(cat /sys/class/block/" + disk + "/device/cid)\" = " + sh.Quote(o.Card.CID) + " ]; " +
		"z=" + hex.EncodeToString(zeros.Sum(nil)) + "; " +
		"if [ \"$(" + head + ")\" != \"$z\" ]; then " +
		"[ \"$(dd if=$dev bs=1024 skip=1 count=1 2>/dev/null | sha256sum | cut -d\" \" -f1)\" = " + superblock + " ]; " +
		"dd if=/dev/zero of=$dev bs=1048576 count=" + count + " conv=fsync; fi; " +
		"[ \"$(" + head + ")\" = \"$z\" ]"
}
