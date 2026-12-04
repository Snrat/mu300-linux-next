package mu300

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"unicode/utf16"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// Legacy is the resumable transaction of a two-stage installation (desktop/installer.py's transaction
// file, transaction.json beside the copied backup): what the offline preparation was asked to do, bound
// to the package's boot, rootfs and tools. Its keys keep their order.
type Legacy struct {
	Path   string
	Record *omap.Map
}

func (l *Legacy) text(key string) string {
	s, _ := l.Record.Value(key).(string)
	return s
}

func (l *Legacy) number(key string) int64 { return number(l.Record.Value(key)) }

func number(v any) int64 {
	switch n := v.(type) {
	case json.Number:
		i, _ := n.Int64()
		return i
	case int64:
		return n
	case int:
		return int64(n)
	}
	return -1
}

// pythonIndent is json.dumps(VALUE, indent=2): the ASCII-only text the installer writes its transactions as.
func pythonIndent(value any) ([]byte, error) {
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	e.SetIndent("", "  ")
	if err := e.Encode(value); err != nil {
		return nil, err
	}
	var out strings.Builder
	for _, r := range strings.TrimSuffix(b.String(), "\n") {
		if r < 0x80 {
			out.WriteRune(r)
			continue
		}
		for _, unit := range utf16.Encode([]rune{r}) {
			fmt.Fprintf(&out, `\u%04x`, unit)
		}
	}
	out.WriteString("\n")
	return []byte(out.String()), nil
}

// save is the installer's transaction(): the file replaced through a .tmp, then reported to the record.
func (l *Legacy) save(host Host) error {
	data, err := pythonIndent(l.Record)
	if err != nil {
		return err
	}
	temp := strings.TrimSuffix(l.Path, filepath.Ext(l.Path)) + ".tmp"
	if err := os.WriteFile(temp, data, 0o600); err != nil {
		return err
	}
	if err := os.Rename(temp, l.Path); err != nil {
		return err
	}
	phase := l.text("phase")
	if _, ok := l.Record.Get("phase"); !ok {
		phase = l.text("state")
	}
	return host.Saved(l.Path, phase, l.text("token"))
}

// ordered converts a pyjson value into omap trees (objects keep their keys' order).
func toOmap(v any) any {
	switch t := v.(type) {
	case *pyjson.Object:
		m := omap.New()
		for _, k := range t.Keys {
			m.Set(k, toOmap(t.Values[k]))
		}
		return m
	case []any:
		out := make([]any, len(t))
		for i := range t {
			out[i] = toOmap(t[i])
		}
		return out
	}
	return v
}

// LoadLegacy reads a saved transaction.
func LoadLegacy(path string) (*Legacy, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	decoded, err := pyjson.Decode(data)
	if err != nil {
		return nil, fault.New(fault.Invalid, "invalid transaction %s: %v", filepath.Base(path), err)
	}
	record, ok := toOmap(decoded).(*omap.Map)
	if !ok {
		return nil, fault.New(fault.Invalid, "%s", "invalid transaction "+filepath.Base(path))
	}
	return &Legacy{Path: path, Record: record}, nil
}

var hex64 = regexp.MustCompile(`^[a-f0-9]{64}$`)

// resumePayloadID is resume_payload_id: what a resumed installation must find unchanged in the package
// (the boot payload, the rootfs and its checks, busybox and the filesystem repair tools), as one digest.
func resumePayloadID(manifest map[string]any) (string, error) {
	layout, _ := manifest["magisk_layout"].(map[string]any)
	magisk, _ := manifest["magisk"].(map[string]any)
	files := map[string]any{}
	bootName := "boot-linux.img"
	if fmt.Sprint(manifest["format"]) == "3" {
		bootName = "boot-components.bin"
	}
	for _, name := range []string{bootName, "mu300-openwrt.tar.gz", "rootfs-critical.sha256", "rootfs.requirements", "busybox"} {
		member := name
		if mapped, ok := layout[name].(string); ok {
			member = mapped
		}
		h, _ := magisk[member].(string)
		if !hex64.MatchString(h) {
			return "", fault.New(fault.Invalid, "%s", "Incomplete resume payload metadata: "+name)
		}
		files[name] = h
	}
	desktop, _ := manifest["desktop"].(map[string]any)
	tools := false
	for name, h := range desktop {
		if strings.HasPrefix(name, "desktop/files/boot/repair/") {
			files[name], tools = h, true
		}
	}
	if !tools {
		return "", fault.New(fault.Invalid, "Missing resume filesystem tool checksums")
	}
	value, err := pyjson.FromGo(map[string]any{"format": 1, "layout": "mu300root-container", "kernel": manifest["kernel"], "files": files})
	if err != nil {
		return "", err
	}
	text, err := pyjson.Dumps(value)
	if err != nil {
		return "", err
	}
	return hexDigest([]byte(text)), nil
}

// bindResumePackage is bind_resume_package: the transaction bound to this package's payload, with a
// snapshot of its manifest beside it, saved.
func (a *Android) bindResumePackage(p *Package, l *Legacy) error {
	id, err := resumePayloadID(p.Manifest)
	if err != nil {
		return err
	}
	manifest, err := os.ReadFile(p.desktop("manifest.json"))
	if err != nil {
		return err
	}
	root, err := filepath.Abs(p.Root)
	if err != nil {
		return err
	}
	if resolved, err := filepath.EvalSymlinks(root); err == nil {
		root = resolved
	}
	l.Record.Set("payload_identity", id)
	l.Record.Set("package", hexDigest(manifest))
	l.Record.Set("package_dir", root)
	snapshot := filepath.Join(filepath.Dir(l.Path), "package-manifest.json")
	if err := os.WriteFile(strings.TrimSuffix(snapshot, ".json")+".tmp", manifest, 0o600); err != nil {
		return err
	}
	if err := os.Rename(strings.TrimSuffix(snapshot, ".json")+".tmp", snapshot); err != nil {
		return err
	}
	return l.save(a.Host)
}

// loadResume is load_resume and validate_resume: the prepared root of this transaction, on the same
// device, slot and storage, with the preparation's token (unless the root was already written).
func (a *Android) loadResume(p *Package, inventory storage.Inventory, l *Legacy) (int64, error) {
	node := inventory.String("ROOT")
	if node == "" {
		return 0, fault.New(fault.Invalid, "No prepared mu300root found")
	}
	out, err := a.Shell("cat /sys/class/block/"+node+"/start /sys/class/block/"+node+"/size", true)
	if err != nil {
		return 0, err
	}
	var geometry []int64
	for _, field := range pystr.Split(out) {
		n, err := strconv.ParseInt(field, 10, 64)
		if err != nil {
			return 0, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(field))
		}
		geometry = append(geometry, n)
	}
	raw, err := a.Read("dd if=/dev/block/"+node+" bs=512 count=1 2>/dev/null", -1)
	if err != nil {
		return 0, err
	}
	marker, _, _ := bytes.Cut(raw, []byte{0})
	verified := l.text("state") == "installed" || a.Host.EffectDone("root-part-write")
	saved, _ := l.Record.Value("storage").(*omap.Map)
	if saved == nil {
		saved = omap.New()
	}
	text := func(key string) string { s, _ := saved.Value(key).(string); return s }
	if inventory.String("CID") != text("CID") || inventory.String("NODE") != text("NODE") ||
		inventory.Int("START") != number(saved.Value("START")) || a.Slot != l.text("android_slot") || a.Serial != l.text("serial") {
		return 0, fault.New(fault.Invalid, "Resume device/slot differs from the saved transaction")
	}
	if inventory.Int("SIZE") != l.number("target") || len(geometry) != 2 ||
		geometry[0] != inventory.Int("START")+l.number("target") || geometry[1] != l.number("need") {
		return 0, fault.New(fault.Invalid, "Prepared partition geometry differs")
	}
	if !verified && !bytes.Equal(bytes.TrimSpace(marker), []byte("MU300-PART-PREPARED-V2 "+l.text("token"))) {
		return 0, fault.New(fault.Invalid, "Preparation token mismatch; refusing to overwrite a root")
	}
	current, err := resumePayloadID(p.Manifest)
	if err != nil {
		return 0, err
	}
	if id := l.text("payload_identity"); id != "" {
		if id != current {
			return 0, fault.New(fault.Invalid, "Resume boot/rootfs/tools differ from the prepared installation")
		}
	} else {
		return 0, fault.New(fault.Invalid, "Original package metadata is missing; keep its folder or restore package-manifest.json beside the transaction")
	}
	return geometry[1], nil
}

// Resume continues a two-stage installation after the offline preparation and Android's reset (install()
// with --resume): the prepared root checked against its transaction, the generic boot bound to the
// device again (the identity the preparation saved), the image written to the root and OpenWrt selected.
func Resume(a *Android, p *Package, l *Legacy) error {
	a.resuming = true
	a.bindPackage(p)
	a.log("Device / 设备: %s Android %s Linux %s", a.Model, a.Slot, a.Linux)
	inventory, err := a.storage(p)
	if err != nil {
		return err
	}
	sectors, err := a.loadResume(p, inventory, l)
	if err != nil {
		return err
	}
	saved, _ := l.Record.Value("vendor_identity").(*omap.Map)
	if err := a.prepareGeneric(p, saved); err != nil {
		return err
	}
	if a.Native {
		if err := a.preflightNative(); err != nil {
			return err
		}
	}
	// "Resume installation into the prepared OpenWrt partition"
	if err := a.Host.Boundary(); err != nil {
		return err
	}
	if err := a.bindResumePackage(p, l); err != nil {
		return err
	}
	if err := a.preparePayload(p, false, true); err != nil {
		return err
	}
	if err := a.directWrite(p, inventory, sectors, l); err != nil {
		return err
	}
	return a.InstallLinuxSwitch(p)
}

// omapIdentity is a saved vendor identity as a plain map, for comparing it with the current one.
func omapIdentity(m *omap.Map) map[string]any {
	if m == nil {
		return nil
	}
	out := map[string]any{}
	keys := m.Keys()
	sort.Strings(keys)
	for _, k := range keys {
		out[k] = m.Value(k)
	}
	return out
}
