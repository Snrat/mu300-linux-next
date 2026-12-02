package service

import (
	"encoding/json"
	"fmt"
	"sort"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/mu300"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyerr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// installHost gives the MU300 installation the operation's record (the backend adapter's GUI hooks).
type installHost struct{ ctx *txn.Context }

func (h installHost) Boundary() error { return h.ctx.Boundary() }

func (h installHost) Stage(stage string) error { return h.ctx.Stage(stage, "running", nil) }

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

func (h installHost) ValidatePlan(target string, capacity int64) error {
	decided := mapOf(h.ctx.Record["plan"])
	if target != decided["target"] || plan.Truthy(decided["wipe"]) || fmt.Sprint(capacity) != fmt.Sprint(normalize(decided["openwrt_bytes"])) {
		return pyerr.Value("Actual installation path differs from the confirmed plan; nothing further written / 实际安装路径与已确认计划不一致，已停止后续写入")
	}
	return nil
}

func (h installHost) NoteHotspot(p mu300.Hotspot) error {
	r := h.ctx.Record
	hotspot := map[string]any{"source": p.Source, "ssid": p.SSID, "model": p.Model}
	if p.Source == "generated" {
		hotspot["ssid_pattern"] = p.SSIDPattern
	}
	r["hotspot"] = hotspot
	if p.Generated {
		secrets := mapOf(r["secrets"])
		secrets["wifi_key"] = p.Key
		r["secrets"] = secrets
	}
	return h.ctx.Store.Save(r)
}

func (h installHost) GenericDevice() map[string]any {
	if device, ok := h.ctx.Record["generic_device"].(map[string]any); ok {
		return device
	}
	return nil
}

func (h installHost) SetGenericDevice(identity map[string]any) error {
	h.ctx.Record["generic_device"] = identity
	return h.ctx.Store.Save(h.ctx.Record)
}

func (h installHost) EffectDone(name string) bool {
	return mapOf(mapOf(h.ctx.Record["effects"])[name])["state"] == "done"
}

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
func recordDevice(r txn.Record, fresh probe.Device) (probe.Device, error) {
	text, err := json.Marshal(fresh)
	if err != nil {
		return nil, err
	}
	template, err := pyjson.Decode(text)
	if err != nil {
		return nil, err
	}
	device, ok := ordered(mapOf(r["device"]), template).(*omap.Map)
	if !ok {
		return nil, pyerr.Value("The record has no device")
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

// reinstall runs the reinstallation after the probe: refused when an earlier run left writes without
// a resume marker, the computer backup, then mu300.Reinstall.
func (s *Service) reinstall(ctx *txn.Context, fresh probe.Device) error {
	e := &s.run
	r := ctx.Record
	effects := mapOf(r["effects"])
	rootDone := mapOf(effects["root-part-write"])["state"] == "done"
	resumable := plan.Truthy(mapOf(r["package"])["boot_payload"]) && plan.Truthy(r["generic_device"]) && rootDone
	for name := range effects {
		if !strings.HasPrefix(name, "backup") && !resumable {
			return pyerr.Recovery("Interrupted installation has no verified resume marker; export backups for recovery / 写入中断且无可验证续装标记，请导出备份进行恢复")
		}
	}
	device, err := recordDevice(r, fresh)
	if err != nil {
		return err
	}
	if err := Backup(ctx, e.client, device); err != nil {
		return err
	}
	if err := ctx.Stage("prepare", "running", nil); err != nil {
		return err
	}
	root, _ := mapOf(r["package"])["path"].(string)
	p, err := mu300.OpenPackage(root)
	if err != nil {
		return err
	}
	choices := mapOf(r["choices"])
	grow, present := choices["grow"]
	args := mu300.Args{GrowFS: !present || plan.Truthy(grow)}
	args.Serial, _ = mapOf(r["device"])["serial"].(string)
	args.WifiKey, _ = mapOf(r["secrets"])["wifi_key"].(string)
	args.Profile, _ = mapOf(r["package"])["profile"].(string)
	a, err := mu300.NewAndroid(e.client, installHost{ctx}, root, args)
	if err != nil {
		return err
	}
	return mu300.Reinstall(a, p)
}
