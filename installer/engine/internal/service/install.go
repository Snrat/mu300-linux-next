package service

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

func (a *Android) Boundary() error { return a.ctx.Boundary() }

func (a *Android) Stage(stage string) error { return a.ctx.Stage(stage, "running", nil) }

// recordRestart is adapter.reboot: the record waits for the device before the restart is requested.
func (a *Android) recordRestart() error {
	stage := "openwrt_boot"
	if a.ctx.Record.Plan.TwoStage {
		stage = "android_boot"
	}
	return a.ctx.Stage(stage, "waiting_device", map[string]any{"reboot_manually": false})
}

func (a *Android) Action(name string, op func() (any, error)) (any, error) {
	return a.ctx.Effect(name, false, op)
}

func (a *Android) Transfer(name string, done, total int64, since time.Time) {
	a.ctx.Transfer(name, done, total, since)
}

func (a *Android) Log(message string) {
	if message = strings.TrimRight(message, "\n"); message != "" {
		a.ctx.Log(message, "info", "installer")
	}
}

func (a *Android) ApproveModel(model, board, platform, name string, warning *profile.Warning) error {
	actual := recordDevice(a.ctx.Record)
	actual.Model = model
	actual.Board = board
	actual.Platform = platform
	actual.Profile = name
	actual.ModelMismatch = warning
	return requireApproval(a.ctx.Record, actual)
}

func (a *Android) ValidatePlan(target string, wipe bool, capacity int64, gapStart *int64) error {
	decided := a.ctx.Record.Plan
	if target != decided.Target || wipe != decided.Wipe || capacity != decided.OpenWrtBytes ||
		gapStart != nil && (decided.GapStart == nil || *gapStart != *decided.GapStart) {
		return fault.New(fault.Invalid, "Actual installation path differs from the confirmed plan; nothing further written / 实际安装路径与已确认计划不一致，已停止后续写入")
	}
	return nil
}

// checkBackup is what an installation needs of the operation's computer backup before it writes: the
// storage is still the backed-up one, the verified backup is complete, and the result is the partition table
// the installation starts from (the backed-up one, or after an online resize the one it committed). No
// second device backup and no copy of it are made.
func (a *Android) checkBackup(inventory storage.Inventory, serial string) ([2][]byte, error) {
	var tables [2][]byte
	r := a.ctx.Record
	if serial != r.Device.Serial {
		return tables, fault.New(fault.Invalid, "Backup device differs from the saved transaction")
	}
	expected := r.Device.Storage
	for _, k := range []string{"CID", "NODE", "START", "SIZE", "DISK_SIZE"} {
		if inventory.Value(k) != expected.Value(k) {
			return tables, fault.New(fault.Invalid, "Storage changed since the verified backup / 分区与已校验备份不一致")
		}
	}
	if err := Backup(a.ctx, a.Client, a.device); err != nil {
		return tables, err
	}
	source := filepath.Join(a.ctx.Directory(), "backup")
	data, err := os.ReadFile(filepath.Join(source, "checksums.json"))
	if err != nil {
		return tables, err
	}
	var sums map[string]string
	if err := json.Unmarshal(data, &sums); err != nil {
		return tables, fault.New(fault.Invalid, "Verified backup is incomplete or damaged / 已校验备份缺失或损坏")
	}
	names := []string{"misc.bin", "gpt-first.bin", "gpt-last.bin"}
	for _, name := range []string{"boot", "uboot", "sml", "teecfg", "trustos", "vbmeta"} {
		names = append(names, name+"_a.bin", name+"_b.bin")
	}
	for _, name := range names {
		want, ok := sums[name]
		if got, err := fileSHA256(filepath.Join(source, name)); !ok || err != nil || got != want {
			return tables, fault.New(fault.Invalid, "Verified backup is incomplete or damaged / 已校验备份缺失或损坏")
		}
	}
	for i, name := range []string{"gpt-first.bin", "gpt-last.bin"} {
		if tables[i], err = os.ReadFile(filepath.Join(source, name)); err != nil {
			return tables, err
		}
	}
	// after an online resize the installation starts from today's approved table; the backup remains the
	// pre-resize baseline for recovery and removal
	if r.OnlineShrink != nil {
		if tables, err = installationGPT(a.ctx, tables); err != nil {
			return tables, err
		}
	}
	a.ctx.Log("Verified the operation's computer backup; no second device backup / 已校验本次操作的电脑端备份，不再备份设备", "info", "backup")
	return tables, nil
}

// NoteHotspot keeps the installation's hotspot in the record, and a generated password with its secrets.
func (a *Android) NoteHotspot(p Hotspot) error {
	r := a.ctx.Record
	r.Hotspot = &txn.Hotspot{Source: p.Source, SSID: p.SSID, Model: p.Model}
	if p.Source == "generated" {
		r.Hotspot.SSIDPattern = p.SSIDPattern
	}
	if p.Generated {
		if r.Secrets == nil {
			r.Secrets = &txn.Secrets{}
		}
		r.Secrets.WifiKey = p.Key
	}
	return a.ctx.Store.Save(r)
}

func (a *Android) EffectDone(name string) bool {
	return a.ctx.Record.Done(name)
}

func (a *Android) Directory() string { return a.ctx.Directory() }

// recordDevice is the device the record keeps, as an installation uses it (its backup's identity.json).
func recordDevice(r *txn.Record) probe.Device {
	device := r.Device
	return &device
}

// install runs an internal installation after the probe: refused when an earlier run left writes
// without a resume marker, the computer backup, then Install.
func (s *Service) install(ctx *txn.Context, fresh probe.Device) (bool, error) {
	e := &s.run
	r := ctx.Record
	method := r.Choices.Method
	rootDone := r.Done("root-part-write")
	resumable := method == "reinstall" && r.Package.Generic() && r.GenericDevice != nil && rootDone
	// an installation into unallocated space continues once its root write is recorded done and nothing
	// else was left half written (D53)
	freeDone := method == "part" && r.Done("root-free-write")
	for name, effect := range r.Effects {
		if strings.HasPrefix(name, "backup") {
			continue
		}
		if !(resumable || freeDone && effect.State == "done") {
			return false, fault.New(fault.Recovery, "Interrupted installation has no verified resume marker; export backups for recovery / 写入中断且无可验证续装标记，请导出备份进行恢复")
		}
	}
	device := recordDevice(r)
	if err := Backup(ctx, e.client, device); err != nil {
		return false, err
	}
	if (method == "part" || method == "tf") && !freeDone && !nativeProfile(r) {
		if err := foreignBoot(ctx, device.Slot); err != nil {
			return false, err
		}
	}
	if err := ctx.Stage("prepare", "running", nil); err != nil {
		return false, err
	}
	root := r.Package.Path
	p, err := OpenPackage(root)
	if err != nil {
		return false, err
	}
	a, err := NewAndroid(ctx, e.client, device, root, installArgs(r))
	if err != nil {
		return false, err
	}
	size := float64(r.Plan.OpenWrtBytes) / (1 << 30)
	return Install(a, p, method, size)
}

// installArgs are adapter.args_for's options of RECORD.
func installArgs(r *txn.Record) Args {
	args := Args{GrowFS: r.Choices.Grows(), FormatUserdata: r.Plan.Wipe}
	args.Serial = r.Device.Serial
	if r.Secrets != nil {
		args.WifiKey = r.Secrets.WifiKey
	}
	args.SSID, args.APN = r.Choices.HotspotSSID, r.Choices.APN
	args.Extensions = stagedExtensions(r.Extensions)
	args.Profile = r.Package.Profile
	return args
}

// resume is the legacy branch of adapter.execute: an installed transaction only has its geometry
// checked; a prepared one continues with Resume.
func (s *Service) resume(ctx *txn.Context, fresh probe.Device, method string, prep *txn.Preparation) (bool, error) {
	e := &s.run
	r := ctx.Record
	if err := ctx.Stage("recheck", "running", nil); err != nil {
		return false, err
	}
	if prep.State == "installed" {
		// the root, boot and misc were verified before the checkpoint: wait for the installed system
		actual, err := s.probeRun(ctx, method)
		if err != nil {
			return false, err
		}
		expected := prep.Storage
		current := actual.Storage
		slot := actual.Slot
		if expected.IsZero() || current.IsZero() || expected.String("CID") != actual.CID ||
			strings.TrimPrefix(slot, "_") != prep.AndroidSlot ||
			current.Int("ROOT_START") != expected.Int("START")+prep.Target || current.Int("ROOT_SIZE") != prep.Need {
			return false, fault.New(fault.Recovery, "Installed partition differs from saved geometry / 已安装分区与记录不一致")
		}
		return false, nil
	}
	root := r.Package.Path
	p, err := OpenPackage(root)
	if err != nil {
		return false, err
	}
	a, err := NewAndroid(ctx, e.client, fresh, root, installArgs(r))
	if err != nil {
		return false, err
	}
	return false, Resume(a, p, prep)
}

// foreignBoot stops a new installation, before any partition is written, when the computer backup shows
// another installation's Linux boot in the slot it would replace (SLOT is Android's): overwriting it would
// leave that system unbootable, its space beyond any proof (INSTALLER-MIGRATION 7.6). The user removes it
// first. It reads the image that holds the ramdisk: boot, which every backup has; on U30 Pro / F50 Pro
// init_boot, which the native writer's dry run backs up (preflightNative), so there the check follows that
// run. An image that cannot be read this way is only logged: this is a protection, never a proof.
func foreignBoot(ctx *txn.Context, slot string) error {
	name := "boot"
	native := nativeProfile(ctx.Record)
	if native {
		name = "init_boot"
	}
	other := "b"
	if strings.TrimPrefix(slot, "_") == "b" {
		other = "a"
	}
	image, err := os.ReadFile(filepath.Join(ctx.Directory(), "backup", name+"_"+other+".bin"))
	if err != nil {
		return err
	}
	files, err := boot.LinuxFiles(image)
	if err != nil {
		ctx.Log("The other slot's "+name+" was not inspected: "+err.Error(), "warning", "backup")
		return nil
	}
	switch {
	case !boot.ForeignLinux(files):
		return nil
	case native && boot.MU5358Linux(files):
		return fault.New(fault.Invalid, "The other slot starts dikeckaan/mu5358-linux; installing would leave that system unbootable and its space "+
			"unusable. No partition was changed. %s / 另一槽装着 dikeckaan/mu5358-linux 的启动镜像，直接安装会让那套系统无法启动、"+
			"它占用的空间也无法再用。没有改动任何分区。%s", evidence.MU5358Guidance[0], evidence.MU5358Guidance[1])
	case native:
		// no third party's system is removed on these models (INSTALLER-MIGRATION 7.6): Uninstall is no way out
		return fault.New(fault.Invalid, "The other slot's init_boot starts another Linux system; installing would leave that system unbootable and its "+
			"space unusable. No partition was changed. Uninstall it with its own tool, or restore stock firmware, then install Fusion / "+
			"另一槽的 init_boot 是别的 Linux 系统的启动镜像，直接安装会让那套系统无法启动、它占用的空间也无法再用。没有改动任何分区。"+
			"请先用它自己的卸载工具卸载，或恢复原厂系统，再安装 Fusion")
	}
	return fault.New(fault.Invalid, "The other slot holds another installation's Linux boot; installing would leave that system "+
		"unbootable and its space unrecoverable. Nothing was written. Remove it first with Uninstall (it recognizes "+
		"this project's, upstream and third-party installations), or with its own tool, or restore stock firmware / "+
		"另一槽装着别的 Linux 系统的启动镜像，直接安装会让那套系统无法启动、它占用的空间也无法收回。设备未做改动。"+
		"请先用“卸载”迁移它（能识别本项目、上游和第三方安装），或用它自己的卸载工具，或恢复原厂系统")
}
