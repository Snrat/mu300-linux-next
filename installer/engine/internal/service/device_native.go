package service

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"encoding/xml"
	"errors"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/decimal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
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

// NativeRecord is the native boot writer's receipt, native-before.json: the device and its Android slot, the
// SHA-256 of the computer backups (by partition) and of the planned containers, the canonical boot they were
// built from, and once the write started its progress and worker.
type NativeRecord struct {
	Serial          string            `json:"serial"`
	AndroidSlot     string            `json:"android_slot"`
	Files           map[string]string `json:"files"`
	Planned         map[string]string `json:"planned"`
	CanonicalSHA256 string            `json:"canonical_sha256,omitempty"`
	WriteStarted    bool              `json:"write_started,omitempty"`
	Committed       *bool             `json:"committed,omitempty"`
	Worker          string            `json:"worker,omitempty"`
}

// committed reports a write the writer confirmed.
func (r *NativeRecord) committed() bool { return r.Committed != nil && *r.Committed }

// NativeImage is one native container: its partition (without the slot) and its contents.
type NativeImage struct {
	Name string
	Data []byte
}

// readReceipt reads the JSON file PATH into V, strictly; false when there is no such file.
func readReceipt(path string, v any) (bool, error) {
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if !json.Valid(data) {
		return false, fault.New(fault.Invalid, "%s is not valid JSON", filepath.Base(path))
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	if err := d.Decode(v); err != nil {
		return false, fault.New(fault.Invalid, "%s is damaged / %s 已损坏: %v", filepath.Base(path), filepath.Base(path), err)
	}
	return true, nil
}

// writeReceipt writes V to PATH as JSON indented by two spaces with a final newline; with REPLACE through
// PATH with the suffix .new, renamed over PATH.
func writeReceipt(path string, v any, replace bool) error {
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	e.SetIndent("", "  ")
	if err := e.Encode(v); err != nil {
		return err
	}
	if !replace {
		return os.WriteFile(path, b.Bytes(), 0o600)
	}
	temporary := strings.TrimSuffix(path, filepath.Ext(path)) + ".new"
	if err := os.WriteFile(temporary, b.Bytes(), 0o600); err != nil {
		return err
	}
	return os.Rename(temporary, path)
}

// pgrepLiteral is TEXT as literal characters of NativeWorkerActive's pgrep -x pattern: a backslash before
// each of ()[]{}?*+-|^$\.&~# and the ASCII whitespace characters. This is the escaping the device command has
// always been written with, so it stays byte for byte the same.
func pgrepLiteral(text string) string {
	var b strings.Builder
	for _, r := range text {
		if r < 0x80 && strings.IndexByte("()[]{}?*+-|^$\\.&~# \t\n\r\v\f", byte(r)) >= 0 {
			b.WriteByte('\\')
		}
		b.WriteRune(r)
	}
	return b.String()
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
	pattern := "^" + pgrepLiteral(previous) + " (nsenter -t 1 -m " + pgrepLiteral(previous) + " )?sh " +
		pgrepLiteral(worker) + "$"
	bb := sh.Quote(busybox)
	out, err := shell("rc=0; found=$(" + bb + " timeout -s KILL 5 " + bb + " pgrep -f -x " + sh.Quote(pattern) +
		" 2>/dev/null) || rc=$?; case \"$rc\" in " +
		"0) [ -n \"$found\" ] && echo NATIVE_BUSY ;; " +
		"1) echo NATIVE_IDLE ;; " +
		"*) echo NATIVE_CHECK_FAILED; exit 1 ;; esac")
	if err != nil {
		return false, err
	}
	switch strings.TrimSpace(out) {
	case "NATIVE_BUSY":
		return true, nil
	case "NATIVE_IDLE":
		return false, nil
	}
	return false, fault.New(fault.Invalid, "Cannot verify the native writer is idle; no write was started / 无法确认原生写入进程已停止，未启动写入")
}

// NativeImages is the codec's native_images: the boot, vendor_boot and init_boot containers for this
// device from the canonical MU300 boot and the Android slot's TEMPLATES.
func NativeImages(canonical []byte, templates map[string][]byte) ([]NativeImage, error) {
	var outputs []NativeImage
	for _, name := range boot.NativeImages {
		image, err := boot.NativeImage(canonical, templates, name)
		if err != nil {
			return nil, err
		}
		outputs = append(outputs, NativeImage{name, image})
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
	record := &NativeRecord{}
	found, err := readReceipt(recordPath, record)
	if err != nil {
		return err
	}
	if !found {
		record = &NativeRecord{Serial: a.Serial, AndroidSlot: a.Slot, Files: map[string]string{}, Planned: map[string]string{}}
	}
	if record.Serial != a.Serial || record.AndroidSlot != a.Slot {
		return fault.New(fault.Invalid, "Native boot backup belongs to another device or Android slot")
	}
	canonicalSHA := bytesSHA(canonical)
	committed := record.committed()
	if worker := record.Worker; worker != "" && !committed {
		busy, err := NativeWorkerActive(func(command string) (string, error) { return a.Shell(command, true) }, a.BB, worker)
		if err != nil {
			return err
		}
		if busy {
			return fault.New(fault.Invalid, "Native boot write is still running / 原生启动写入仍在运行，请稍后重新检查")
		}
	}
	pending := record.WriteStarted && !committed
	retrying := pending && (record.CanonicalSHA256 == canonicalSHA || o.DryRun)
	files := record.Files
	if files == nil {
		return fault.MissingKey("files")
	}
	planned := record.Planned
	writeRecord := func() error { return writeReceipt(recordPath, record, false) }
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
			size, err := decimal.Int(out)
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
				recorded, present := files[part]
				if info.Size() != size || present && recorded != local {
					return fault.New(fault.Invalid, "%s", "Damaged native boot recovery backup: "+part)
				}
				allowed := remote == local
				if slot == a.Linux && planned != nil {
					allowed = allowed || planned[name] == remote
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
			files[part] = digest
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
	outputs = append(outputs, NativeImage{"dtbo", dtbo})
	for _, image := range outputs {
		if int64(len(image.Data)) != sizes[image.Name+"_"+a.Linux] {
			return fault.New(fault.Invalid, "%s", "Native image/target size mismatch before writing: "+image.Name)
		}
	}
	if !(o.DryRun && pending) {
		digests := map[string]string{}
		for _, image := range outputs {
			digests[image.Name] = bytesSHA(image.Data)
		}
		record.Planned, record.CanonicalSHA256 = digests, canonicalSHA
	}
	if err := writeRecord(); err != nil {
		return err
	}
	checksPath := filepath.Join(destination, "checksums.json")
	checks := map[string]string{}
	if _, err := readReceipt(checksPath, &checks); err != nil {
		return err
	}
	for part, digest := range files {
		checks[part+".bin"] = digest
	}
	publishChecks := func(replace bool) error {
		digest, _, err := fileSHA(recordPath)
		if err != nil {
			return err
		}
		checks["native-before.json"] = digest
		return writeReceipt(checksPath, checks, replace)
	}
	if err := publishChecks(false); err != nil {
		return err
	}
	saveRecord := func() error {
		if err := writeReceipt(recordPath, record, true); err != nil {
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
	for _, image := range outputs {
		name, data := image.Name, image.Data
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
	record.WriteStarted, record.Committed, record.Worker = true, txn.Ref(false), a.P+"/run.sh"
	if err := saveRecord(); err != nil {
		return err
	}
	out, err := a.Run(nativeScript(a.Slot, a.Linux, o), "")
	if err != nil {
		return err
	}
	confirmed := false
	for _, line := range sh.Lines(out) {
		confirmed = confirmed || line == nativeVerified
	}
	if !confirmed {
		return fault.New(fault.Invalid, "Native boot writer did not confirm completion; keep backups and recheck / 原生启动写入未确认完成，请保留备份并重新检查")
	}
	record.Committed = txn.Ref(true)
	if err := saveRecord(); err != nil {
		return err
	}
	var cleanup error
	for _, image := range outputs {
		if err := os.Remove(filepath.Join(generated, image.Name+".img")); err != nil && !errors.Is(err, os.ErrNotExist) && cleanup == nil {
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
func NativeReceipt(destination, serial, slot, canonical string) (*NativeRecord, error) {
	record := &NativeRecord{}
	found, err := readReceipt(filepath.Join(destination, "native-before.json"), record)
	if err != nil || !found || !record.WriteStarted {
		return nil, err
	}
	checks := map[string]string{}
	found, err = readReceipt(filepath.Join(destination, "checksums.json"), &checks)
	if err != nil {
		return nil, err
	}
	if !found {
		return nil, &os.PathError{Op: "open", Path: filepath.Join(destination, "checksums.json"), Err: os.ErrNotExist}
	}
	differs := fault.New(fault.Recovery, "Native boot receipt differs / 原生启动写入记录与当前事务不符")
	if record.Serial != serial || record.AndroidSlot != slot {
		return nil, differs
	}
	canonicalSHA, canonicalData, err := fileSHA(canonical)
	if err != nil {
		return nil, err
	}
	if record.CanonicalSHA256 != canonicalSHA {
		return nil, differs
	}
	if record.Files == nil {
		return nil, fault.MissingKey("files")
	}
	names := make([]string, 0, len(record.Files))
	for name := range record.Files {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		expected := record.Files[name]
		if !nativeBackupName.MatchString(name) || checks[name+".bin"] != expected {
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
	androidSlot := record.AndroidSlot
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
	planned = append(planned, NativeImage{"dtbo", dtbo})
	recorded := record.Planned
	same := recorded != nil && len(recorded) == len(planned)
	for _, image := range planned {
		same = same && recorded[image.Name] == bytesSHA(image.Data)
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
