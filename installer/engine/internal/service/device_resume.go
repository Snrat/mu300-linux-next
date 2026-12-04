package service

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf16"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Preparation is the first stage of an installation that erases Android data, kept in the record (its
// "prepared" key) until the second stage has written the root: what the offline preparation was asked to
// do (the storage identity, userdata's new size, the root's, the token the prepared root carries), and what
// binds the second stage to it (the package's payload and manifest, the device's build and stock boot).
type Preparation struct {
	// State is "prepared-request" until the root is written and verified, then "installed".
	State           string         `json:"state"`
	Serial          string         `json:"serial"`
	AndroidSlot     string         `json:"android_slot"`
	Storage         map[string]any `json:"storage"`
	Target          int64          `json:"target"`
	Need            int64          `json:"need"`
	Token           string         `json:"token"`
	Package         string         `json:"package"`
	PayloadIdentity string         `json:"payload_identity"`
	VendorIdentity  map[string]any `json:"vendor_identity"`
}

// preparation is the record's Preparation, nil when it has none.
func preparation(r *txn.Record) (*Preparation, error) {
	saved, present := r.Data["prepared"]
	if !present || saved == nil {
		return nil, nil
	}
	data, err := json.Marshal(saved)
	if err != nil {
		return nil, err
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var prep Preparation
	if err := d.Decode(&prep); err != nil {
		return nil, fault.New(fault.Recovery, "The record's preparation is damaged / 记录中的准备信息已损坏: %v", err)
	}
	return &prep, nil
}

// savePreparation keeps PREP in the record (its token out of every log).
func (a *Android) savePreparation(prep *Preparation) error {
	if prep.Token != "" {
		a.ctx.Private = append(a.ctx.Private, prep.Token)
	}
	a.ctx.Record.Data["prepared"] = prep
	return a.ctx.Store.Save(a.ctx.Record)
}

// number is a recorded integer (a JSON number, or one the engine set), -1 for anything else.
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
	return sha([]byte(text)), nil
}

// bindResumePackage binds the preparation to this package's payload and manifest, and saves it.
func (a *Android) bindResumePackage(p *Package, prep *Preparation) error {
	id, err := resumePayloadID(p.Manifest)
	if err != nil {
		return err
	}
	manifest, err := os.ReadFile(p.desktop("manifest.json"))
	if err != nil {
		return err
	}
	prep.PayloadIdentity, prep.Package = id, sha(manifest)
	return a.savePreparation(prep)
}

// loadResume is load_resume and validate_resume: the prepared root of this transaction, on the same
// device, slot and storage, with the preparation's token (unless the root was already written).
func (a *Android) loadResume(p *Package, inventory storage.Inventory, prep *Preparation) (int64, error) {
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
	verified := prep.State == "installed" || a.EffectDone("root-part-write")
	saved := prep.Storage
	text := func(key string) string { s, _ := saved[key].(string); return s }
	if inventory.String("CID") != text("CID") || inventory.String("NODE") != text("NODE") ||
		inventory.Int("START") != number(saved["START"]) || a.Slot != prep.AndroidSlot || a.Serial != prep.Serial {
		return 0, fault.New(fault.Invalid, "Resume device/slot differs from the saved transaction")
	}
	if inventory.Int("SIZE") != prep.Target || len(geometry) != 2 ||
		geometry[0] != inventory.Int("START")+prep.Target || geometry[1] != prep.Need {
		return 0, fault.New(fault.Invalid, "Prepared partition geometry differs")
	}
	if !verified && !bytes.Equal(bytes.TrimSpace(marker), []byte("MU300-PART-PREPARED-V2 "+prep.Token)) {
		return 0, fault.New(fault.Invalid, "Preparation token mismatch; refusing to overwrite a root")
	}
	current, err := resumePayloadID(p.Manifest)
	if err != nil {
		return 0, err
	}
	if prep.PayloadIdentity == "" {
		return 0, fault.New(fault.Invalid, "The preparation is not bound to a package / 准备信息未绑定安装包")
	}
	if prep.PayloadIdentity != current {
		return 0, fault.New(fault.Invalid, "Resume boot/rootfs/tools differ from the prepared installation")
	}
	return geometry[1], nil
}

// Resume continues a two-stage installation after the offline preparation and Android's reset (install()
// with --resume): the prepared root checked against its transaction, the generic boot bound to the
// device again (the identity the preparation saved), the image written to the root and OpenWrt selected.
func Resume(a *Android, p *Package, prep *Preparation) error {
	a.resuming = true
	a.bindPackage(p)
	a.log("Device / 设备: %s Android %s Linux %s", a.Model, a.Slot, a.Linux)
	inventory, err := a.storage(p)
	if err != nil {
		return err
	}
	sectors, err := a.loadResume(p, inventory, prep)
	if err != nil {
		return err
	}
	if err := a.prepareGeneric(p, prep.VendorIdentity); err != nil {
		return err
	}
	if a.Native {
		if err := a.preflightNative(); err != nil {
			return err
		}
	}
	// "Resume installation into the prepared OpenWrt partition"
	if err := a.Boundary(); err != nil {
		return err
	}
	if err := a.bindResumePackage(p, prep); err != nil {
		return err
	}
	if err := a.preparePayload(p, false, true); err != nil {
		return err
	}
	if err := a.directWrite(p, inventory, sectors, prep); err != nil {
		return err
	}
	return a.InstallLinuxSwitch(p)
}
