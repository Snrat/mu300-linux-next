package service

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/mu300"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// installHost gives the MU300 installation the operation's record (the backend adapter's GUI hooks).
type installHost struct {
	ctx    *txn.Context
	client *adb.Client
	device probe.Device // the record's device, for the backup
}

func (h installHost) Boundary() error { return h.ctx.Boundary() }

func (h installHost) Stage(stage string) error { return h.ctx.Stage(stage, "running", nil) }

// Reboot is adapter.reboot: the record waits for the device before the restart is requested.
func (h installHost) Reboot() error {
	stage := "openwrt_boot"
	if plan.Truthy(mapOf(h.ctx.Record.Data["plan"])["two_stage"]) {
		stage = "android_boot"
	}
	return h.ctx.Stage(stage, "waiting_device", map[string]any{"reboot_manually": false})
}

func (h installHost) Action(name string, op func() (any, error)) (any, error) {
	return h.ctx.Effect(name, false, op)
}

func (h installHost) Transfer(name string, done, total int64, since time.Time) {
	h.ctx.Transfer(name, done, total, since)
}

func (h installHost) Log(message string) {
	if message = strings.TrimRight(message, "\n"); message != "" {
		h.ctx.Log(message, "info", "installer")
	}
}

func (h installHost) ApproveModel(model, board, platform, name string, warning *profile.Warning) error {
	actual := deviceOf(h.ctx.Record)
	actual.Set("model", model)
	actual.Set("board", board)
	actual.Set("platform", platform)
	actual.Set("profile", name)
	actual.Set("model_mismatch", warning)
	return requireApproval(h.ctx.Record, actual)
}

func (h installHost) ValidatePlan(target string, wipe bool, capacity int64, gapStart *int64) error {
	decided := mapOf(h.ctx.Record.Data["plan"])
	if target != decided["target"] || wipe != plan.Truthy(decided["wipe"]) ||
		fmt.Sprint(capacity) != fmt.Sprint(normalize(decided["openwrt_bytes"])) ||
		gapStart != nil && fmt.Sprint(*gapStart) != fmt.Sprint(normalize(decided["gap_start"])) {
		return fault.New(fault.Invalid, "Actual installation path differs from the confirmed plan; nothing further written / 实际安装路径与已确认计划不一致，已停止后续写入")
	}
	return nil
}

// LegacyBackup is the adapter's backup_legacy: no second device backup; the operation's verified backup
// is copied, under the installer's names, into legacy-backups/<time>-<CID end> with the storage identity.
func (h installHost) LegacyBackup(inventory storage.Inventory, serial, slot string) (string, error) {
	r := h.ctx.Record
	if serial != mapOf(r.Data["device"])["serial"] {
		return "", fault.New(fault.Invalid, "Backup device differs from the saved transaction")
	}
	expected := mapOf(mapOf(r.Data["device"])["storage"])
	for _, k := range []string{"CID", "NODE", "START", "SIZE", "DISK_SIZE"} {
		if fmt.Sprint(normalize(inventory.Value(k))) != fmt.Sprint(normalize(expected[k])) {
			return "", fault.New(fault.Invalid, "Storage changed since the verified backup / 分区与已校验备份不一致")
		}
	}
	if err := Backup(h.ctx, h.client, h.device); err != nil {
		return "", err
	}
	source := filepath.Join(h.ctx.Directory(), "backup")
	data, err := os.ReadFile(filepath.Join(source, "checksums.json"))
	if err != nil {
		return "", err
	}
	var sums map[string]string
	if err := json.Unmarshal(data, &sums); err != nil {
		return "", fault.New(fault.Invalid, "Verified backup is incomplete or damaged / 已校验备份缺失或损坏")
	}
	mapping := [][2]string{{"misc-head.bin", "misc.bin"}, {"gpt-first.bin", "gpt-first.bin"}, {"gpt-last.bin", "gpt-last.bin"}}
	for _, name := range []string{"boot", "uboot", "sml", "teecfg", "trustos", "vbmeta"} {
		for _, slot := range []string{"a", "b"} {
			mapping = append(mapping, [2]string{name + "_" + slot + ".img", name + "_" + slot + ".bin"})
		}
	}
	for _, m := range mapping {
		want, ok := sums[m[1]]
		if got, err := fileSHA256(filepath.Join(source, m[1])); !ok || err != nil || got != want {
			return "", fault.New(fault.Invalid, "Verified backup is incomplete or damaged / 已校验备份缺失或损坏")
		}
	}
	// After an online resize the installer's preflight needs today's approved GPT; the main backup remains
	// the pre-resize baseline for recovery and uninstallation.
	snapshots := map[string][]byte{}
	if job, ok := r.Data["online_shrink"]; ok && job != nil && len(mapOf(job)) > 0 {
		var original [2][]byte
		for i, name := range []string{"gpt-first.bin", "gpt-last.bin"} {
			data, err := os.ReadFile(filepath.Join(source, name))
			if err != nil {
				return "", err
			}
			original[i] = data
		}
		updated, err := installationGPT(h.ctx, original)
		if err != nil {
			return "", err
		}
		snapshots["gpt-first.bin"], snapshots["gpt-last.bin"] = updated[0], updated[1]
	}
	cid := inventory.String("CID")
	directory := filepath.Join(h.ctx.Directory(), "legacy-backups", time.Now().Format("20060102-150405")+"-"+cid[max(0, len(cid)-8):])
	if err := os.MkdirAll(filepath.Dir(directory), 0o700); err != nil {
		return "", err
	}
	if err := os.Mkdir(directory, 0o700); err != nil {
		return "", err
	}
	identity := omap.New()
	for _, k := range inventory.Keys() {
		identity.Set(k, inventory.Value(k))
	}
	identity.Set("serial", serial)
	identity.Set("android_slot", slot)
	if err := txn.AtomicJSON(filepath.Join(directory, "identity.json"), identity); err != nil {
		return "", err
	}
	var listing strings.Builder
	newline := "\n"
	if runtime.GOOS == "windows" {
		newline = "\r\n" // Path.write_text translates newlines there
	}
	for _, m := range mapping {
		if err := h.ctx.Boundary(); err != nil {
			return "", err
		}
		expected := sums[m[1]]
		content, snapshot := snapshots[m[1]]
		if snapshot {
			expected = sha(content)
		} else if content, err = os.ReadFile(filepath.Join(source, m[1])); err != nil {
			return "", err
		}
		if err := os.WriteFile(filepath.Join(directory, m[0]), content, 0o600); err != nil {
			return "", err
		}
		if got, err := fileSHA256(filepath.Join(directory, m[0])); err != nil || got != expected {
			return "", fault.New(fault.Invalid, "Legacy backup copy checksum mismatch")
		}
		listing.WriteString(expected + "  " + m[0] + newline)
	}
	if err := os.WriteFile(filepath.Join(directory, "SHA256SUMS"), []byte(listing.String()), 0o600); err != nil {
		return "", err
	}
	h.ctx.Log("Reused verified computer backups for the compatible installer; no second device backup", "info", "backup")
	return directory, nil
}

func (h installHost) NoteHotspot(p mu300.Hotspot) error {
	r := h.ctx.Record
	hotspot := map[string]any{"source": p.Source, "ssid": p.SSID, "model": p.Model}
	if p.Source == "generated" {
		hotspot["ssid_pattern"] = p.SSIDPattern
	}
	r.Data["hotspot"] = hotspot
	if p.Generated {
		secrets := mapOf(r.Data["secrets"])
		secrets["wifi_key"] = p.Key
		r.Data["secrets"] = secrets
	}
	return h.ctx.Store.Save(r)
}

// Saved is Context.legacy_record: the operation now resumes from the transaction at PATH.
func (h installHost) Saved(path, phase, token string) error {
	if token != "" {
		h.ctx.Private = append(h.ctx.Private, token)
	}
	if absolute, err := filepath.Abs(path); err == nil {
		path = absolute
	}
	if resolved, err := filepath.EvalSymlinks(path); err == nil {
		path = resolved
	}
	h.ctx.Record.Data["legacy"] = path
	h.ctx.Record.Data["legacy_phase"] = phase
	return h.ctx.Store.Save(h.ctx.Record)
}

func (h installHost) GenericDevice() map[string]any {
	if device, ok := h.ctx.Record.Data["generic_device"].(map[string]any); ok {
		return device
	}
	return nil
}

func (h installHost) SetGenericDevice(identity map[string]any) error {
	h.ctx.Record.Data["generic_device"] = identity
	return h.ctx.Store.Save(h.ctx.Record)
}

func (h installHost) EffectDone(name string) bool {
	return h.ctx.Record.Done(name)
}

func (h installHost) Directory() string { return h.ctx.Directory() }

// ordered is VALUE (a record's JSON) with its objects' keys in the order of TEMPLATE (the same data as
// pyjson decodes it), keys the template lacks after them, sorted.
func ordered(value, template any) any {
	switch v := value.(type) {
	case map[string]any:
		m := omap.New()
		t, _ := template.(*pyjson.Object)
		var keys []string
		if t != nil {
			for _, k := range t.Keys {
				if _, ok := v[k]; ok {
					keys = append(keys, k)
				}
			}
		}
		var rest []string
		for k := range v {
			if t == nil {
				rest = append(rest, k)
			} else if _, ok := t.Values[k]; !ok {
				rest = append(rest, k)
			}
		}
		sort.Strings(rest)
		for _, k := range append(keys, rest...) {
			var child any
			if t != nil {
				child = t.Values[k]
			}
			m.Set(k, ordered(v[k], child))
		}
		return m
	case []any:
		t, _ := template.([]any)
		out := make([]any, len(v))
		for i := range v {
			var child any
			if i < len(t) {
				child = t[i]
			}
			out[i] = ordered(v[i], child)
		}
		return out
	}
	return value
}

// recordDevice is the record's saved device (what the backup describes in identity.json), its keys in the
// order the probe makes them as Python keeps them, and its storage inventory as the probe gives it
// (numbers as integers). FRESH is this operation's probe of the same device.
func recordDevice(r *txn.Record, fresh probe.Device) (probe.Device, error) {
	text, err := json.Marshal(fresh)
	if err != nil {
		return nil, err
	}
	template, err := pyjson.Decode(text)
	if err != nil {
		return nil, err
	}
	device, ok := ordered(mapOf(r.Data["device"]), template).(*omap.Map)
	if !ok {
		return nil, fault.New(fault.Invalid, "The record has no device")
	}
	if saved, ok := device.Value("storage").(*omap.Map); ok {
		inventory := storage.NewInventory()
		for _, k := range saved.Keys() {
			value := saved.Value(k)
			if n, ok := value.(json.Number); ok {
				if i, err := n.Int64(); err == nil {
					value = i
				}
			}
			inventory.Set(k, value)
		}
		device.Set("storage", inventory)
	}
	return device, nil
}

// install runs an internal installation after the probe: refused when an earlier run left writes
// without a resume marker, the computer backup, then mu300.Install.
func (s *Service) install(ctx *txn.Context, fresh probe.Device) (bool, error) {
	e := &s.run
	r := ctx.Record
	method, _ := mapOf(r.Data["choices"])["method"].(string)
	rootDone := r.Done("root-part-write")
	resumable := method == "reinstall" && plan.Truthy(mapOf(r.Data["package"])["boot_payload"]) && plan.Truthy(r.Data["generic_device"]) && rootDone
	for name := range r.Effects {
		if !strings.HasPrefix(name, "backup") && !resumable {
			return false, fault.New(fault.Recovery, "Interrupted installation has no verified resume marker; export backups for recovery / 写入中断且无可验证续装标记，请导出备份进行恢复")
		}
	}
	device, err := recordDevice(r, fresh)
	if err != nil {
		return false, err
	}
	if err := Backup(ctx, e.client, device); err != nil {
		return false, err
	}
	if err := ctx.Stage("prepare", "running", nil); err != nil {
		return false, err
	}
	root, _ := mapOf(r.Data["package"])["path"].(string)
	p, err := mu300.OpenPackage(root)
	if err != nil {
		return false, err
	}
	a, err := mu300.NewAndroid(e.client, installHost{ctx, e.client, device}, root, installArgs(r))
	if err != nil {
		return false, err
	}
	size := float64(planInt(mapOf(r.Data["plan"])["openwrt_bytes"])) / (1 << 30)
	return mu300.Install(a, p, method, size)
}

// installArgs are adapter.args_for's options of RECORD.
func installArgs(r *txn.Record) mu300.Args {
	choices := mapOf(r.Data["choices"])
	grow, present := choices["grow"]
	args := mu300.Args{GrowFS: !present || plan.Truthy(grow), FormatUserdata: plan.Truthy(mapOf(r.Data["plan"])["wipe"])}
	args.Serial, _ = mapOf(r.Data["device"])["serial"].(string)
	args.WifiKey, _ = mapOf(r.Data["secrets"])["wifi_key"].(string)
	args.SSID, _ = choices["hotspot_ssid"].(string)
	args.APN, _ = choices["apn"].(string)
	args.Extensions = stagedExtensions(r.Data["extensions"])
	args.Profile, _ = mapOf(r.Data["package"])["profile"].(string)
	return args
}

// resume is the legacy branch of adapter.execute: an installed transaction only has its geometry
// checked; a prepared one continues with mu300.Resume.
func (s *Service) resume(ctx *txn.Context, method, path string) (bool, error) {
	e := &s.run
	r := ctx.Record
	if err := ctx.Stage("recheck", "running", nil); err != nil {
		return false, err
	}
	legacy, err := mu300.LoadLegacy(path)
	if err != nil {
		return false, err
	}
	if legacy.Record.Value("state") == "installed" {
		// the root, boot and misc were verified before the checkpoint: wait for the installed system
		actual, err := s.probeRun(ctx, method)
		if err != nil {
			return false, err
		}
		expected, _ := legacy.Record.Value("storage").(*omap.Map)
		current, _ := actual.Value("storage").(storage.Inventory)
		slot, _ := actual.Value("slot").(string)
		if expected == nil || current.Map == nil || actual.Value("cid") != expected.Value("CID") ||
			strings.TrimPrefix(slot, "_") != legacy.Record.Value("android_slot") ||
			current.Int("ROOT_START") != planInt(expected.Value("START"))+planInt(legacy.Record.Value("target")) ||
			current.Int("ROOT_SIZE") != planInt(legacy.Record.Value("need")) {
			return false, fault.New(fault.Recovery, "Installed partition differs from saved geometry / 已安装分区与记录不一致")
		}
		return false, nil
	}
	root, _ := mapOf(r.Data["package"])["path"].(string)
	p, err := mu300.OpenPackage(root)
	if err != nil {
		return false, err
	}
	a, err := mu300.NewAndroid(e.client, installHost{ctx, e.client, nil}, root, installArgs(r))
	if err != nil {
		return false, err
	}
	return false, mu300.Resume(a, p, legacy)
}
