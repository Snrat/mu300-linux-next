package service

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/xml"
	"errors"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

// The U30 Pro / F50 Pro (UMS9632) boot containers, desktop/native_u30pro.py. The canonical MU300 boot
// becomes this device's boot, vendor_boot and init_boot, built from the Android slot's own containers (its
// dtbo is copied), and goes to the Linux slot: all eight partitions are first backed up on the computer,
// each write is read back, a failure restores every Linux container, and misc is committed last. The
// Android slot, the GPT, userdata and NV are never written here.

// NativeParts are the partitions of one slot's boot route, in the order the writer handles them.
var NativeParts = []string{"boot", "vendor_boot", "init_boot", "dtbo"}

// NativeOptions are the writer's keyword options.
type NativeOptions struct {
	DryRun      bool   // back up and check only (preflight_native); no device write
	BeforeWrite string // shell lines before the first partition write: a transaction's GPT/identity guard
	BeforeMisc  string // shell lines before misc is committed: a confirmed BCB handover
	PreserveBCB bool   // keep the whole bootloader message of misc, restored on a failure
}

const nativeVerified = "BOOT-VERIFIED; OpenWrt selected"

// IsNative reports whether the package carries the native boot adapter (manifest platform u30pro).
func (p *Package) IsNative() bool { return p.Manifest["platform"] == "u30pro" }

// wellFormedXML is what xml.etree.ElementTree.fromstring accepts of a modem XML: well-formed markup with
// exactly one root element and nothing but white space, comments or processing instructions around it.
func wellFormedXML(data []byte) bool {
	d := xml.NewDecoder(bytes.NewReader(data))
	depth, roots := 0, 0
	for {
		token, err := d.Token()
		if err == io.EOF {
			return roots == 1 && depth == 0
		}
		if err != nil {
			return false
		}
		switch t := token.(type) {
		case xml.StartElement:
			if depth == 0 {
				if roots++; roots > 1 {
					return false
				}
			}
			depth++
		case xml.EndElement:
			depth--
		case xml.CharData:
			if depth == 0 && len(bytes.TrimSpace(t)) > 0 {
				return false
			}
		}
	}
}

// pyWriteText is Path.write_text: newlines become the platform's (CRLF on Windows).
func pyWriteText(path, text string) error {
	if runtime.GOOS == "windows" {
		text = strings.ReplaceAll(text, "\n", "\r\n")
	}
	return os.WriteFile(path, []byte(text), 0o600)
}

func fileSHA(path string) (string, []byte, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", nil, err
	}
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:]), data, nil
}

func bytesSHA(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func pyInt(text string) (int64, error) {
	n, err := strconv.ParseInt(pystr.Strip(text), 10, 64)
	if err != nil {
		return 0, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(text)))
	}
	return n, nil
}

// truthy is Python's truth value of a decoded JSON value.
func truthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case *omap.Map:
		return t.Len() > 0
	case []any:
		return len(t) > 0
	}
	if n, ok := pyjson.Int(v); ok {
		return n != 0
	}
	return true
}

// LoadOrdered reads a JSON object file keeping its keys' order (nil when the file is absent).
func LoadOrdered(path string) (*omap.Map, error) { return loadOrdered(path) }

// loadOrdered reads a JSON object file keeping its keys' order (nil when the file is absent).
func loadOrdered(path string) (*omap.Map, error) {
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	decoded, err := pyjson.Decode(data)
	if err != nil {
		return nil, fault.New(fault.Invalid, "%s: %v", filepath.Base(path), err)
	}
	m, ok := toOmap(decoded).(*omap.Map)
	if !ok {
		return nil, fault.New(fault.Invalid, "%s is not a JSON object", filepath.Base(path))
	}
	return m, nil
}

func dumpIndent(value any) (string, error) {
	data, err := pythonIndent(value)
	return string(data), err
}

// replaceText writes TEXT through PATH with the suffix .new (Path.with_suffix) and replaces PATH with it.
func replaceText(path, text string) error {
	temporary := strings.TrimSuffix(path, filepath.Ext(path)) + ".new"
	if err := pyWriteText(temporary, text); err != nil {
		return err
	}
	return os.Rename(temporary, path)
}

var nativeWorker = regexp.MustCompile(`^/data/local/tmp/mu300-desktop-[a-f0-9]{12}/run\.sh$`)

// NativeWorkerActive is the codec's native_worker_active: whether exactly our native writer's run.sh
// (WORKER, run with its own staged busybox, in the initial namespace or not) is still running, checked with
// the packaged BUSYBOX's pgrep under a 5-second timeout. Explicit result markers also catch su
// implementations that hide the exit status.
func NativeWorkerActive(shell func(string) (string, error), busybox, worker string) (bool, error) {
	if !nativeWorker.MatchString(worker) {
		return false, fault.New(fault.Invalid, "Invalid native boot worker receipt")
	}
	previous := worker[:strings.LastIndex(worker, "/")] + "/busybox"
	pattern := "^" + pystr.ReEscape(previous) + " (nsenter -t 1 -m " + pystr.ReEscape(previous) + " )?sh " +
		pystr.ReEscape(worker) + "$"
	bb := pystr.ShlexQuote(busybox)
	out, err := shell("rc=0; found=$(" + bb + " timeout -s KILL 5 " + bb + " pgrep -f -x " + pystr.ShlexQuote(pattern) +
		" 2>/dev/null) || rc=$?; case \"$rc\" in " +
		"0) [ -n \"$found\" ] && echo NATIVE_BUSY ;; " +
		"1) echo NATIVE_IDLE ;; " +
		"*) echo NATIVE_CHECK_FAILED; exit 1 ;; esac")
	if err != nil {
		return false, err
	}
	switch pystr.Strip(out) {
	case "NATIVE_BUSY":
		return true, nil
	case "NATIVE_IDLE":
		return false, nil
	}
	return false, fault.New(fault.Invalid, "Cannot verify the native writer is idle; no write was started / 无法确认原生写入进程已停止，未启动写入")
}

// NativeImages is the codec's native_images: the boot, vendor_boot and init_boot containers for this
// device from the canonical MU300 boot and the Android slot's TEMPLATES.
func NativeImages(canonical []byte, templates map[string][]byte) (*omap.Map, error) {
	outputs := omap.New()
	for _, name := range boot.NativeImages {
		image, err := boot.NativeImage(canonical, templates, name)
		if err != nil {
			return nil, err
		}
		outputs.Set(name, image)
	}
	return outputs, nil
}

// NativeFlash is native_u30pro.flash: CANONICAL's native containers to the Linux slot and BC (the 32-byte
// A/B record) to misc. DESTINATION keeps the computer backups (<partition>.bin), native-before.json (the
// device, the backups' and the planned containers' digests, the write's progress and its worker) and its
// checksums.json; an interrupted write is resumed from them. Images are staged in native-boot beside it.
func (a *Android) NativeFlash(destination string, canonical, bc []byte, o NativeOptions) error {
	if (a.Slot != "a" && a.Slot != "b") || a.Linux == a.Slot {
		return fault.New(fault.Invalid, "Unconfirmed Android/Linux slot relation")
	}
	if err := os.MkdirAll(destination, 0o700); err != nil {
		return err
	}
	recordPath := filepath.Join(destination, "native-before.json")
	record, err := loadOrdered(recordPath)
	if err != nil {
		return err
	}
	if record == nil {
		record = omap.Of("serial", a.Serial, "android_slot", a.Slot, "files", omap.New(), "planned", omap.New())
	}
	if record.Value("serial") != a.Serial || record.Value("android_slot") != a.Slot {
		return fault.New(fault.Invalid, "Native boot backup belongs to another device or Android slot")
	}
	canonicalSHA := bytesSHA(canonical)
	if worker := record.Value("worker"); truthy(worker) && !truthy(record.Value("committed")) {
		text, _ := worker.(string)
		busy, err := NativeWorkerActive(func(command string) (string, error) { return a.Shell(command, true) }, a.BB, text)
		if err != nil {
			return err
		}
		if busy {
			return fault.New(fault.Invalid, "Native boot write is still running / 原生启动写入仍在运行，请稍后重新检查")
		}
	}
	pending := truthy(record.Value("write_started")) && !truthy(record.Value("committed"))
	retrying := pending && (record.Value("canonical_sha256") == canonicalSHA || o.DryRun)
	files, ok := record.Value("files").(*omap.Map)
	if !ok {
		return fault.MissingKey("files")
	}
	planned, _ := record.Value("planned").(*omap.Map)
	writeRecord := func() error {
		text, err := dumpIndent(record)
		if err != nil {
			return err
		}
		return pyWriteText(recordPath, text)
	}
	templates, sizes := map[string][]byte{}, map[string]int64{}
	var dtbo []byte
	var before []string
	for _, name := range NativeParts {
		for _, slot := range []string{a.Slot, a.Linux} {
			part := name + "_" + slot
			path := filepath.Join(destination, part+".bin")
			out, err := a.Shell("blockdev --getsize64 /dev/block/by-name/"+part, true)
			if err != nil {
				return err
			}
			size, err := pyInt(out)
			if err != nil {
				return err
			}
			sizes[part] = size
			// an existing transaction backup is bound to today's device bytes
			if out, err = a.Shell("sha256sum /dev/block/by-name/"+part, true); err != nil {
				return err
			}
			remote, err := firstField(out)
			if err != nil {
				return err
			}
			if info, err := os.Stat(path); err == nil {
				local, _, err := fileSHA(path)
				if err != nil {
					return err
				}
				recorded, present := files.Get(part)
				if info.Size() != size || present && recorded != local {
					return fault.New(fault.Invalid, "%s", "Damaged native boot recovery backup: "+part)
				}
				allowed := remote == local
				if slot == a.Linux && planned != nil {
					allowed = allowed || planned.Value(name) == remote
				}
				if !allowed && !(slot == a.Linux && retrying) {
					return fault.New(fault.Invalid, "%s", "Boot partition changed outside this transaction: "+part)
				}
			} else if errors.Is(err, os.ErrNotExist) {
				if err := a.Download("dd if=/dev/block/by-name/"+part+" bs=1048576 2>/dev/null", path, size); err != nil {
					return err
				}
				if local, _, err := fileSHA(path); err != nil || local != remote {
					if err != nil {
						return err
					}
					return fault.New(fault.Invalid, "%s", "Boot backup checksum mismatch: "+part)
				}
			} else {
				return err
			}
			digest, data, err := fileSHA(path)
			if err != nil {
				return err
			}
			files.Set(part, digest)
			if err := writeRecord(); err != nil {
				return err
			}
			switch {
			case slot != a.Slot:
				before = append(before, name)
			case name == "dtbo":
				dtbo = data
			default:
				templates[name] = data
			}
		}
	}
	outputs, err := NativeImages(canonical, templates)
	if err != nil {
		return err
	}
	outputs.Set("dtbo", dtbo)
	for _, name := range outputs.Keys() {
		if int64(len(outputs.Value(name).([]byte))) != sizes[name+"_"+a.Linux] {
			return fault.New(fault.Invalid, "%s", "Native image/target size mismatch before writing: "+name)
		}
	}
	if !(o.DryRun && pending) {
		digests := omap.New()
		for _, name := range outputs.Keys() {
			digests.Set(name, bytesSHA(outputs.Value(name).([]byte)))
		}
		record.Set("planned", digests)
		record.Set("canonical_sha256", canonicalSHA)
	}
	if err := writeRecord(); err != nil {
		return err
	}
	checksPath := filepath.Join(destination, "checksums.json")
	checks, err := loadOrdered(checksPath)
	if err != nil {
		return err
	}
	if checks == nil {
		checks = omap.New()
	}
	for _, part := range files.Keys() {
		checks.Set(part+".bin", files.Value(part))
	}
	publishChecks := func(replace bool) error {
		digest, _, err := fileSHA(recordPath)
		if err != nil {
			return err
		}
		checks.Set("native-before.json", digest)
		text, err := dumpIndent(checks)
		if err != nil {
			return err
		}
		if replace {
			return replaceText(checksPath, text)
		}
		return pyWriteText(checksPath, text)
	}
	if err := publishChecks(false); err != nil {
		return err
	}
	saveRecord := func() error {
		text, err := dumpIndent(record)
		if err != nil {
			return err
		}
		if err := replaceText(recordPath, text); err != nil {
			return err
		}
		return publishChecks(true)
	}
	if o.DryRun {
		return nil
	}
	generated := filepath.Join(filepath.Dir(destination), "native-boot")
	if err := os.Mkdir(generated, 0o700); err != nil && !errors.Is(err, os.ErrExist) {
		return err
	}
	var sums strings.Builder
	for _, name := range outputs.Keys() {
		data := outputs.Value(name).([]byte)
		path := filepath.Join(generated, name+".img")
		if err := os.WriteFile(path, data, 0o600); err != nil {
			return err
		}
		if _, err := a.Push(path, "native-"+name+".img"); err != nil {
			return err
		}
		sums.WriteString(bytesSHA(data) + "  native-" + name + ".img\n")
	}
	for _, name := range before {
		if _, err := a.Push(filepath.Join(destination, name+"_"+a.Linux+".bin"), "native-before-"+name+".img"); err != nil {
			return err
		}
	}
	if _, err := a.Put(bc, "misc-linux.bin"); err != nil {
		return err
	}
	if _, err := a.Put([]byte(sums.String()), "native-SHA256SUMS"); err != nil {
		return err
	}
	record.Set("write_started", true)
	record.Set("committed", false)
	record.Set("worker", a.P+"/run.sh")
	if err := saveRecord(); err != nil {
		return err
	}
	out, err := a.Run(nativeScript(a.Slot, a.Linux, o), "")
	if err != nil {
		return err
	}
	confirmed := false
	for _, line := range pystr.SplitLines(out) {
		confirmed = confirmed || line == nativeVerified
	}
	if !confirmed {
		return fault.New(fault.Invalid, "Native boot writer did not confirm completion; keep backups and recheck / 原生启动写入未确认完成，请保留备份并重新检查")
	}
	record.Set("committed", true)
	if err := saveRecord(); err != nil {
		return err
	}
	var cleanup error
	for _, name := range outputs.Keys() {
		if err := os.Remove(filepath.Join(generated, name+".img")); err != nil && !errors.Is(err, os.ErrNotExist) && cleanup == nil {
			cleanup = err
		}
	}
	if cleanup == nil {
		cleanup = os.Remove(generated)
	}
	if cleanup != nil {
		a.log("Boot verified; local generated-image cleanup can be retried / 启动已校验，本地生成文件可稍后清理: %v", cleanup)
	}
	return nil
}

var nativeBackupName = regexp.MustCompile(`^(?:boot|vendor_boot|init_boot|dtbo)_[ab]$`)

// NativeReceipt is native_boot.native_receipt: the receipt of a native write started in DESTINATION (the
// writer's backup folder), bound to verified local evidence, or nil when none was started there. The receipt
// must name this device (SERIAL) and Android SLOT and the canonical boot at CANONICAL; every backup must
// match its recorded and checked digest; and the planned containers are rebuilt from the immutable backups
// and the canonical boot rather than trusted (a crash between the two atomic writes may leave only the
// receipt's own checksum stale).
func NativeReceipt(destination, serial, slot, canonical string) (*omap.Map, error) {
	record, err := loadOrdered(filepath.Join(destination, "native-before.json"))
	if err != nil || record == nil || !truthy(record.Value("write_started")) {
		return nil, err
	}
	checks, err := loadOrdered(filepath.Join(destination, "checksums.json"))
	if err != nil {
		return nil, err
	}
	if checks == nil {
		return nil, &os.PathError{Op: "open", Path: filepath.Join(destination, "checksums.json"), Err: os.ErrNotExist}
	}
	differs := fault.New(fault.Recovery, "Native boot receipt differs / 原生启动写入记录与当前事务不符")
	if record.Value("serial") != serial || record.Value("android_slot") != slot {
		return nil, differs
	}
	canonicalSHA, canonicalData, err := fileSHA(canonical)
	if err != nil {
		return nil, err
	}
	if record.Value("canonical_sha256") != canonicalSHA {
		return nil, differs
	}
	files, ok := record.Value("files").(*omap.Map)
	if !ok {
		return nil, fault.MissingKey("files")
	}
	for _, name := range files.Keys() {
		expected := files.Value(name)
		if !nativeBackupName.MatchString(name) || checks.Value(name+".bin") != expected {
			return nil, fault.New(fault.Recovery, "Native boot backup differs / 原生启动备份校验失败")
		}
		digest, _, err := fileSHA(filepath.Join(destination, name+".bin"))
		if err != nil {
			return nil, err
		}
		if digest != expected {
			return nil, fault.New(fault.Recovery, "Native boot backup differs / 原生启动备份校验失败")
		}
	}
	androidSlot, _ := record.Value("android_slot").(string)
	inputs := map[string][]byte{}
	for _, name := range boot.NativeImages {
		if inputs[name], err = os.ReadFile(filepath.Join(destination, name+"_"+androidSlot+".bin")); err != nil {
			return nil, err
		}
	}
	planned, err := NativeImages(canonicalData, inputs)
	if err != nil {
		return nil, err
	}
	dtbo, err := os.ReadFile(filepath.Join(destination, "dtbo_"+androidSlot+".bin"))
	if err != nil {
		return nil, err
	}
	planned.Set("dtbo", dtbo)
	recorded, _ := record.Value("planned").(*omap.Map)
	same := recorded != nil && recorded.Len() == planned.Len()
	for _, name := range planned.Keys() {
		same = same && recorded.Value(name) == bytesSHA(planned.Value(name).([]byte))
	}
	if !same {
		return nil, fault.New(fault.Recovery, "Native boot plan differs / 原生启动计划与备份不符")
	}
	return record, nil
}

// nativeScript is the writer's device script: everything checked before the first write, each Linux
// container written and read back, misc committed last, every container (and misc) restored on a failure.
func nativeScript(slot, linux string, o NativeOptions) string {
	bcb, bcbRestore := "", ""
	if o.PreserveBCB {
		bcb = "dd if=/dev/block/by-name/misc of=\"$T/bcb-before.bin\" bs=2048 count=1\n"
		bcbRestore = "        dd if=\"$T/bcb-before.bin\" of=/dev/block/by-name/misc bs=2048 count=1 conv=notrunc,fsync\n" +
			"        dd if=/dev/block/by-name/misc of=\"$T/bcb-check.bin\" bs=2048 count=1\n" +
			"        cmp -s \"$T/bcb-before.bin\" \"$T/bcb-check.bin\" || echo \"BCB RESTORE FAILED\"\n"
	}
	return `set -e
[ "$(getprop ro.boot.slot_suffix)" = "_` + slot + `" ]
cd "$P"
sha256sum -c native-SHA256SUMS
` + o.BeforeWrite + `
# All containers must fit before the first partition write.
for name in boot vendor_boot init_boot dtbo; do
    [ "$(blockdev --getsize64 /dev/block/by-name/${name}_` + linux + `)" = "$("$BB" stat -c %s "$P/native-$name.img")" ]
done
dd if=/dev/block/by-name/misc of="$T/misc-before.bin" bs=1 skip=2048 count=32
[ "$("$BB" stat -c %s "$T/misc-before.bin")" = 32 ]
` + bcb + `
restore_native() {
    result=0
    for name in boot vendor_boot init_boot dtbo; do
        dev=/dev/block/by-name/${name}_` + linux + `
        dd if="$P/native-before-$name.img" of="$dev" bs=1048576 conv=fsync || result=1
        [ "$(sha256sum "$dev" | cut -d ' ' -f1)" = "$(sha256sum "$P/native-before-$name.img" | cut -d ' ' -f1)" ] || result=1
    done
    return "$result"
}
committed=0
restore_on_exit() {
    rc=$?
    trap - EXIT INT TERM
    if [ "$committed" != 1 ]; then
        set +e
        restore_native || echo 'BOOT RESTORE FAILED; do not switch slots'
` + bcbRestore + `
        dd if="$T/misc-before.bin" of=/dev/block/by-name/misc bs=1 seek=2048 conv=notrunc,fsync
        dd if=/dev/block/by-name/misc of="$T/misc-check.bin" bs=1 skip=2048 count=32
        cmp -s "$T/misc-before.bin" "$T/misc-check.bin" || echo 'MISC RESTORE FAILED'
    fi
    exit "$rc"
}
trap restore_on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$BB" sh "$P/android-bootchain.sh" sync "$T/bootchain-backup"
for name in boot vendor_boot init_boot dtbo; do
    dev=/dev/block/by-name/${name}_` + linux + `
    if [ "$(blockdev --getsize64 "$dev")" != "$("$BB" stat -c %s "$P/native-$name.img")" ] ||
       ! dd if="$P/native-$name.img" of="$dev" bs=1048576 conv=fsync ||
       [ "$(sha256sum "$dev" | cut -d ' ' -f1)" != "$(sha256sum "$P/native-$name.img" | cut -d ' ' -f1)" ]; then
        exit 1
    fi
done
` + o.BeforeMisc + `
dd if="$P/misc-linux.bin" of=/dev/block/by-name/misc bs=1 seek=2048 conv=notrunc,fsync
dd if=/dev/block/by-name/misc of="$T/misc-check.bin" bs=1 skip=2048 count=32
if ! cmp -s "$P/misc-linux.bin" "$T/misc-check.bin"; then
    exit 1
fi
committed=1
echo '` + nativeVerified + `'
# Only this writer's disposable uploads. Computer recovery backups remain.
for name in boot vendor_boot init_boot dtbo; do
    rm -f "$P/native-$name.img" "$P/native-before-$name.img" || :
done
rm -f "$P/native-SHA256SUMS" "$P/misc-linux.bin" "$T/misc-before.bin" "$T/misc-check.bin" "$T/bcb-before.bin" "$T/bcb-check.bin" || :
`
}
