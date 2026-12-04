package service

import (
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/mu300"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// The U30 Pro / F50 Pro parts of uninstallation (backend/native_boot.py): the maintenance boot is written as
// native containers by the installer's own writer, and once Android is back its companion containers are
// copied to the slot the maintenance route used.

// nativeProfile reports whether the record's package writes native boot containers.
func nativeProfile(r txn.Record) bool {
	name, _ := mapOf(r["package"])["profile"].(string)
	return name == "u30pro" || name == "f50pro"
}

// nativeAndroid is the legacy Android of native_boot: the record's device with its own staging directory,
// on the Android slot of DEVICE.
func nativeAndroid(ctx *txn.Context, c *adb.Client) (*mu300.Android, *mu300.Package, error) {
	r := ctx.Record
	root, _ := mapOf(r["package"])["path"].(string)
	p, err := mu300.OpenPackage(root)
	if err != nil {
		return nil, nil, err
	}
	a, err := mu300.NewAndroid(c, installHost{ctx, c, nil}, root, installArgs(r))
	return a, p, err
}

func stagedBusybox(a *mu300.Android, p *mu300.Package) error {
	if _, err := a.Push(p.PayloadFile("busybox"), "busybox"); err != nil {
		return err
	}
	_, err := a.Shell("chmod 755 "+a.BB, true)
	return err
}

// writeAndroid is native_boot.write_android: IMAGE (a canonical boot) written as native containers with
// CONTROL for misc by the installer's native writer, its backups and receipt in FOLDER (relative to the
// operation's directory)/backup. Returns the receipt.
func writeAndroid(ctx *txn.Context, c *adb.Client, device probe.Device, image string, control []byte, folder string,
	o mu300.NativeOptions) (*omap.Map, error) {
	a, p, err := nativeAndroid(ctx, c)
	if err != nil {
		return nil, err
	}
	if a.Slot != strings.TrimPrefix(stringValue(device.Value("slot")), "_") {
		return nil, fault.New(fault.Invalid, "Native Android slot changed / 原生 Android 槽位发生变化")
	}
	if _, err := a.Push(p.PayloadFile("busybox"), "busybox"); err != nil {
		return nil, err
	}
	if _, err := a.Push(p.Desktop("android-bootchain.sh"), "android-bootchain.sh"); err != nil {
		return nil, err
	}
	if _, err := a.Shell("chmod 755 "+a.BB, true); err != nil {
		return nil, err
	}
	data, err := os.ReadFile(image)
	if err != nil {
		return nil, err
	}
	destination := filepath.Join(ctx.Directory(), filepath.FromSlash(folder), "backup")
	if err := a.NativeFlash(destination, data, control, o); err != nil {
		return nil, err
	}
	record, err := mu300.LoadOrdered(filepath.Join(destination, "native-before.json"))
	if err == nil && record == nil {
		err = fault.New(fault.Invalid, "Native boot receipt is missing")
	}
	return record, err
}

// nativeReceipt is native_receipt for the writer's FOLDER of this operation, the device SERIAL and SLOT
// ("_a" or "_b") and the canonical boot IMAGE.
func nativeReceipt(ctx *txn.Context, serial, slot, folder, image string) (*omap.Map, error) {
	return mu300.NativeReceipt(filepath.Join(ctx.Directory(), filepath.FromSlash(folder), "backup"), serial,
		strings.TrimPrefix(slot, "_"), image)
}

var deviceDigest = regexp.MustCompile(`^[a-f0-9]{64}$`)

// restoreAndroidCompanions is native_boot.restore_android_companions: the inactive slot's vendor_boot,
// init_boot and dtbo become the working Android slot's again. Both sides are first backed up on the computer
// (uninstall/native-final, receipt restore.json); the write is one device script that checks every input,
// writes and reads back each container and restores all of them on a failure. A restoration that was
// started is resumed only after its worker is proven stopped.
func restoreAndroidCompanions(ctx *txn.Context, c *adb.Client, device probe.Device) error {
	folder := filepath.Join(ctx.Directory(), "uninstall", "native-final")
	if err := os.MkdirAll(folder, 0o700); err != nil {
		return err
	}
	recordPath := filepath.Join(folder, "restore.json")
	a, p, err := nativeAndroid(ctx, c)
	if err != nil {
		return err
	}
	serial, _ := device.Value("serial").(string)
	slot := strings.TrimPrefix(stringValue(device.Value("slot")), "_")
	if a.Slot != slot {
		return fault.New(fault.Recovery, "Android slot changed during native restoration")
	}
	other := a.Linux
	record, err := mu300.LoadOrdered(recordPath)
	if err != nil {
		return err
	}
	if record == nil {
		record = omap.Of("serial", serial, "slot", slot, "rows", []any{})
	}
	if record.Value("serial") != serial || record.Value("slot") != slot {
		return fault.New(fault.Recovery, "Native restoration belongs to another device or slot")
	}
	rowList, _ := record.Value("rows").([]any)
	rows := map[string]*omap.Map{}
	for _, item := range rowList {
		row, ok := item.(*omap.Map)
		if !ok {
			return fault.New(fault.Recovery, "Invalid native restoration receipt")
		}
		name, _ := row.Value("name").(string)
		if rows[name] != nil || name != "vendor_boot" && name != "init_boot" && name != "dtbo" {
			return fault.New(fault.Recovery, "Invalid native restoration receipt")
		}
		rows[name] = row
	}
	if len(rowList) > 3 {
		return fault.New(fault.Recovery, "Invalid native restoration receipt")
	}
	save := func() error { return txn.AtomicJSON(recordPath, record) }
	shell := func(command string) (string, error) { return a.Shell(command, true) }
	first := func(command string) (string, error) {
		out, err := shell(command)
		if err != nil {
			return "", err
		}
		fields := pystr.Split(out)
		if len(fields) == 0 {
			return "", fault.New(fault.OutOfRange, "list index out of range")
		}
		return fields[0], nil
	}
	if worker := stringValue(record.Value("worker")); worker != "" && record.Value("complete") != true {
		// the shared checker uses the verified packaged busybox
		if err := stagedBusybox(a, p); err != nil {
			return err
		}
		busy, err := mu300.NativeWorkerActive(shell, a.BB, worker)
		if err != nil {
			return err
		}
		if busy {
			return fault.New(fault.Recovery, "Native restoration still running / 原生启动恢复仍在运行，请稍后重试")
		}
	}
	sizeOf := func(path string) (int64, error) {
		out, err := shell("blockdev --getsize64 " + path)
		if err != nil {
			return 0, err
		}
		n, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
		if err != nil {
			return 0, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
		}
		return n, nil
	}
	names := []string{"vendor_boot", "init_boot", "dtbo"}
	for _, name := range names {
		source, target := "/dev/block/by-name/"+name+"_"+slot, "/dev/block/by-name/"+name+"_"+other
		sourceSHA, err := first("sha256sum " + source)
		if err != nil {
			return err
		}
		size, err := sizeOf(source)
		if err != nil {
			return err
		}
		if !deviceDigest.MatchString(sourceSHA) || size < 4096 || size > 256<<20 {
			return fault.New(fault.Recovery, "%s", "Native Android restoration size/identity differs: "+name)
		}
		if targetSize, err := sizeOf(target); err != nil {
			return err
		} else if targetSize != size {
			return fault.New(fault.Recovery, "%s", "Native Android restoration size/identity differs: "+name)
		}
		row := rows[name]
		if row == nil {
			for _, item := range [][2]string{{name + "-android.img", source}, {name + "-before.img", target}} {
				path := filepath.Join(folder, item[0])
				if err := a.Download("dd if="+item[1]+" bs=1048576 2>/dev/null", path, size); err != nil {
					return err
				}
				remote, err := first("sha256sum " + item[1])
				if err != nil {
					return err
				}
				if local, err := fileSHA256(path); err != nil || local != remote {
					if err != nil {
						return err
					}
					return fault.New(fault.Recovery, "%s", "Native Android backup readback differs: "+name)
				}
			}
			before, err := fileSHA256(filepath.Join(folder, name+"-before.img"))
			if err != nil {
				return err
			}
			row = omap.Of("name", name, "size", size, "source", sourceSHA, "before", before)
			rows[name] = row
			rowList = append(rowList, row)
			record.Set("rows", rowList)
			if err := save(); err != nil {
				return err
			}
		}
		if !same(row.Value("size"), size) || row.Value("source") != sourceSHA {
			return fault.New(fault.Recovery, "%s", "Android companion changed after restoration was prepared: "+name)
		}
		for _, item := range [][2]string{{"android", "source"}, {"before", "before"}} {
			path := filepath.Join(folder, name+"-"+item[0]+".img")
			info, err := os.Stat(path)
			if err != nil {
				return err
			}
			digest, err := fileSHA256(path)
			if err != nil {
				return err
			}
			if info.Size() != size || digest != row.Value(item[1]) {
				return fault.New(fault.Recovery, "%s", "Native Android restoration backup is damaged: "+name)
			}
			if _, err := a.Push(path, "restore-"+name+"-"+item[0]+".img"); err != nil {
				return err
			}
		}
	}
	if err := stagedBusybox(a, p); err != nil {
		return err
	}
	// persisted before starting, so that a disconnected host resumes the same cohort
	pending := record.Value("started") == true && record.Value("complete") != true
	for _, item := range rowList {
		row := item.(*omap.Map)
		actual, err := first("sha256sum /dev/block/by-name/" + stringValue(row.Value("name")) + "_" + other)
		if err != nil {
			return err
		}
		if actual != row.Value("before") && actual != row.Value("source") && !pending {
			return fault.New(fault.Recovery, "Inactive Android companion changed outside this restoration")
		}
	}
	record.Set("started", true)
	record.Set("complete", false)
	record.Set("worker", a.P+"/run.sh")
	if err := save(); err != nil {
		return err
	}
	var guards, writes, restores []string
	for _, item := range rowList {
		row := item.(*omap.Map)
		name := stringValue(row.Value("name"))
		source, target := "/dev/block/by-name/"+name+"_"+slot, "/dev/block/by-name/"+name+"_"+other
		sourceSHA, before := stringValue(row.Value("source")), stringValue(row.Value("before"))
		guards = append(guards, `[ "$(sha256sum `+source+` | cut -d" " -f1)" = `+sourceSHA+` ]`,
			`[ "$(sha256sum "$P/restore-`+name+`-android.img" | cut -d" " -f1)" = `+sourceSHA+` ]`,
			`[ "$(sha256sum "$P/restore-`+name+`-before.img" | cut -d" " -f1)" = `+before+` ]`)
		writes = append(writes, `dd if="$P/restore-`+name+`-android.img" of=`+target+" bs=1048576 conv=fsync\n"+
			`[ "$(sha256sum `+target+` | cut -d" " -f1)" = `+sourceSHA+` ]`)
		restores = append(restores, `dd if="$P/restore-`+name+`-before.img" of=`+target+" bs=1048576 conv=fsync\n"+
			`[ "$(sha256sum `+target+` | cut -d" " -f1)" = `+before+` ] || echo "NATIVE RESTORE FAILED: `+name+`"`)
	}
	script := "set -e\n" + `[ "$(getprop ro.boot.slot_suffix)" = _` + slot + " ]\n" + strings.Join(guards, "\n") +
		"\ncommitted=0\nrestore() { rc=$?; trap - EXIT INT TERM; if [ \"$committed\" != 1 ]; then set +e; " +
		strings.Join(restores, "\n") + "\nfi; exit \"$rc\"; }\ntrap restore EXIT\ntrap \"exit 130\" INT\ntrap \"exit 143\" TERM\n" +
		strings.Join(writes, "\n") + "\ncommitted=1\n" +
		"for name in vendor_boot init_boot dtbo; do rm -f \"$P/restore-$name-android.img\" \"$P/restore-$name-before.img\" || :; done\n"
	const key = "uninstall-native-final"
	effects := mapOf(ctx.Record["effects"])
	if len(mapOf(effects[key])) > 0 {
		delete(effects, key)
		if err := ctx.Store.Save(ctx.Record); err != nil {
			return err
		}
	}
	if _, err := ctx.Effect(key, true, func() (any, error) { return a.Run(script, "") }); err != nil {
		return err
	}
	record.Set("complete", true)
	return save()
}
