package service

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

func (a *Android) Boundary() error { return a.ctx.Boundary() }

func (a *Android) Stage(stage string) error { return a.ctx.Stage(stage, "running", nil) }

// recordRestart is adapter.reboot: the record waits for the device before the restart is requested.
func (a *Android) recordRestart() error {
	stage := "openwrt_boot"
	if plan.Truthy(mapOf(a.ctx.Record.Data["plan"])["two_stage"]) {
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
	actual := deviceOf(a.ctx.Record)
	actual.Set("model", model)
	actual.Set("board", board)
	actual.Set("platform", platform)
	actual.Set("profile", name)
	actual.Set("model_mismatch", warning)
	return requireApproval(a.ctx.Record, actual)
}

func (a *Android) ValidatePlan(target string, wipe bool, capacity int64, gapStart *int64) error {
	decided := mapOf(a.ctx.Record.Data["plan"])
	if target != decided["target"] || wipe != plan.Truthy(decided["wipe"]) ||
		fmt.Sprint(capacity) != fmt.Sprint(normalize(decided["openwrt_bytes"])) ||
		gapStart != nil && fmt.Sprint(*gapStart) != fmt.Sprint(normalize(decided["gap_start"])) {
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
	if serial != mapOf(r.Data["device"])["serial"] {
		return tables, fault.New(fault.Invalid, "Backup device differs from the saved transaction")
	}
	expected := mapOf(mapOf(r.Data["device"])["storage"])
	for _, k := range []string{"CID", "NODE", "START", "SIZE", "DISK_SIZE"} {
		if fmt.Sprint(normalize(inventory.Value(k))) != fmt.Sprint(normalize(expected[k])) {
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
	if job, ok := r.Data["online_shrink"]; ok && job != nil && len(mapOf(job)) > 0 {
		if tables, err = installationGPT(a.ctx, tables); err != nil {
			return tables, err
		}
	}
	a.ctx.Log("Verified the operation's computer backup; no second device backup / 已校验本次操作的电脑端备份，不再备份设备", "info", "backup")
	return tables, nil
}

func (a *Android) NoteHotspot(p Hotspot) error {
	r := a.ctx.Record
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
	return a.ctx.Store.Save(r)
}

func (a *Android) GenericDevice() map[string]any {
	if device, ok := a.ctx.Record.Data["generic_device"].(map[string]any); ok {
		return device
	}
	return nil
}

func (a *Android) SetGenericDevice(identity map[string]any) error {
	a.ctx.Record.Data["generic_device"] = identity
	return a.ctx.Store.Save(a.ctx.Record)
}

func (a *Android) EffectDone(name string) bool {
	return a.ctx.Record.Done(name)
}

func (a *Android) Directory() string { return a.ctx.Directory() }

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
// without a resume marker, the computer backup, then Install.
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
	p, err := OpenPackage(root)
	if err != nil {
		return false, err
	}
	a, err := NewAndroid(ctx, e.client, device, root, installArgs(r))
	if err != nil {
		return false, err
	}
	size := float64(planInt(mapOf(r.Data["plan"])["openwrt_bytes"])) / (1 << 30)
	return Install(a, p, method, size)
}

// installArgs are adapter.args_for's options of RECORD.
func installArgs(r *txn.Record) Args {
	choices := mapOf(r.Data["choices"])
	grow, present := choices["grow"]
	args := Args{GrowFS: !present || plan.Truthy(grow), FormatUserdata: plan.Truthy(mapOf(r.Data["plan"])["wipe"])}
	args.Serial, _ = mapOf(r.Data["device"])["serial"].(string)
	args.WifiKey, _ = mapOf(r.Data["secrets"])["wifi_key"].(string)
	args.SSID, _ = choices["hotspot_ssid"].(string)
	args.APN, _ = choices["apn"].(string)
	args.Extensions = stagedExtensions(r.Data["extensions"])
	args.Profile, _ = mapOf(r.Data["package"])["profile"].(string)
	return args
}

// resume is the legacy branch of adapter.execute: an installed transaction only has its geometry
// checked; a prepared one continues with Resume.
func (s *Service) resume(ctx *txn.Context, fresh probe.Device, method string, prep *Preparation) (bool, error) {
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
		current, _ := actual.Value("storage").(storage.Inventory)
		slot, _ := actual.Value("slot").(string)
		if expected == nil || current.Map == nil || actual.Value("cid") != expected["CID"] ||
			strings.TrimPrefix(slot, "_") != prep.AndroidSlot ||
			current.Int("ROOT_START") != planInt(expected["START"])+prep.Target || current.Int("ROOT_SIZE") != prep.Need {
			return false, fault.New(fault.Recovery, "Installed partition differs from saved geometry / 已安装分区与记录不一致")
		}
		return false, nil
	}
	root, _ := mapOf(r.Data["package"])["path"].(string)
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
