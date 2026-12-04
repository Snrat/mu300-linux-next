package service

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/lock"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/remote"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// execution is the one worker of a service (service.py: active, worker, the verification and reboot
// requests and their wake-up).
type execution struct {
	mu           sync.Mutex
	ctx          *txn.Context
	done         chan struct{}
	password     string
	client       *adb.Client
	usbPrepared  map[string]bool
	verification *verification
	reboot       string
	wake         chan struct{}
	stop         chan struct{}
	stopOnce     sync.Once
}

type verification struct{ id, host, password string }

func (e *execution) alive() bool {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.done == nil {
		return false
	}
	select {
	case <-e.done:
		return false
	default:
		return true
	}
}

func (e *execution) signal() {
	select {
	case e.wake <- struct{}{}:
	default:
	}
}

// stopping is closed when the protocol's input ends: the worker stops at its next safe point.
func (e *execution) stopping() chan struct{} {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.stop == nil {
		e.stop = make(chan struct{})
	}
	return e.stop
}

// Stop requests the safe cancellation of the running operation and waits for the worker (end of input).
func (s *Service) Stop() {
	e := &s.run
	if ctx := e.ctx; ctx != nil {
		ctx.Cancel = true
	}
	stop := e.stopping()
	e.stopOnce.Do(func() { close(stop) })
	e.mu.Lock()
	done := e.done
	e.mu.Unlock()
	if done != nil {
		<-done
	}
}

// sleep waits D, or less when woken; it reports a stop.
func (e *execution) sleep(d time.Duration) error {
	select {
	case <-e.stopping():
		return fault.New(fault.Cancelled, "")
	case <-time.After(d):
		return nil
	}
}

var hostPattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$`)

func record(ctx *txn.Context) txn.Record { return ctx.Record }

func mapOf(v any) map[string]any {
	m, _ := v.(map[string]any)
	if m == nil {
		return map[string]any{}
	}
	return m
}

func (s *Service) dispatchRun(command string, params map[string]any) (any, bool, error) {
	e := &s.run
	switch command {
	case "snapshot":
		if e.ctx == nil {
			return nil, true, nil
		}
		return e.ctx.Snapshot(), true, nil
	case "cancel":
		if e.ctx != nil && e.alive() {
			e.ctx.Cancel = true
			e.ctx.Record["cancel_requested"] = true
			if err := s.Store.Save(e.ctx.Record); err != nil {
				return nil, true, err
			}
			return map[string]any{"accepted": true, "deferred": e.ctx.Record["unsafe"]}, true, nil
		}
		return map[string]any{"accepted": false}, true, nil
	case "can_close":
		return !e.alive(), true, nil
	case "reboot_device":
		ctx := e.ctx
		if ctx == nil || !e.alive() || params["transaction"] != ctx.Record["id"] || !canRebootDevice(ctx.Record) {
			return nil, true, fault.New(fault.Invalid, "Device restart is unavailable at this stage / 当前阶段不能重启设备")
		}
		e.mu.Lock()
		e.reboot = ctx.Record["id"].(string)
		e.mu.Unlock()
		e.signal()
		return map[string]any{"accepted": true}, true, nil
	case "verify_openwrt":
		ctx := e.ctx
		status, _ := record(ctxOrEmpty(ctx))["status"].(string)
		if ctx == nil || !e.alive() || params["transaction"] != ctx.Record["id"] || plan.Truthy(ctx.Record["unsafe"]) ||
			ctx.Record["stage"] != "openwrt_boot" || status != "waiting_user" && status != "waiting_device" {
			return nil, true, fault.New(fault.Invalid, "OpenWrt verification is unavailable at this stage / 当前阶段不能确认 OpenWrt 启动")
		}
		host, _ := params["host"].(string)
		password, isText := params["password"].(string)
		if _, present := params["password"]; !present {
			isText = true
		}
		if !hostPattern.MatchString(host) {
			return nil, true, fault.New(fault.Invalid, "Enter an IP address or hostname / 请输入 IP 地址或主机名")
		}
		if !isText || utf8.RuneCountInString(password) > 4096 {
			return nil, true, fault.New(fault.Invalid, "Invalid SSH password / SSH 密码无效")
		}
		e.mu.Lock()
		e.verification = &verification{id: ctx.Record["id"].(string), host: host, password: password}
		e.mu.Unlock()
		e.signal()
		return map[string]any{"accepted": true}, true, nil
	case "hello", "list", "records", "delete_record", "diagnostics", "adb_connect", "adb_disconnect":
		return nil, false, nil
	}
	if e.alive() && command != "export" {
		return nil, true, fault.New(fault.Invalid, "An operation is active / 任务正在执行")
	}
	switch command {
	case "start", "resume", "retry":
		result, err := s.startRun(command, params)
		return result, true, err
	}
	return nil, false, nil
}

func ctxOrEmpty(ctx *txn.Context) *txn.Context {
	if ctx == nil {
		return &txn.Context{Record: txn.Record{}}
	}
	return ctx
}

func canRebootDevice(r txn.Record) bool {
	method := mapOf(r["choices"])["method"]
	status, _ := r["status"].(string)
	return !plan.Truthy(r["unsafe"]) && !plan.Truthy(r["cancel_requested"]) && r["stage"] == "openwrt_boot" &&
		(status == "waiting_user" || status == "waiting_device") &&
		(method == "tf" || method == "part" || method == "reinstall" || method == "image" || method == "boot") &&
		mapOf(r["details"])["reboot_manually"] == true
}

// requireApproval is model_compat.require_approval: a model mismatch needs the saved approval for this
// exact package, device and method.
func requireApproval(r txn.Record, actual probe.Device) error {
	if actual.Value("model_mismatch") == nil {
		return nil
	}
	approval := mapOf(r["model_override"])
	method, _ := mapOf(r["choices"])["method"].(string)
	wanted, err := modelFingerprint(mapOf(r["package"]), actual, method)
	if err != nil {
		return err
	}
	if approval["confirmation"] != "yes" || approval["fingerprint"] != wanted {
		return fault.New(fault.Invalid, "Model changed or confirmation is missing; review the plan again / 机型发生变化或尚未确认，请重新查看安装计划并输入 yes")
	}
	return nil
}

func (s *Service) startRun(command string, params map[string]any) (any, error) {
	id, present := params["transaction"]
	if !present {
		return nil, fault.MissingKey("transaction")
	}
	text, _ := id.(string)
	r, err := s.Store.Load(text)
	if err != nil {
		return nil, err
	}
	if err := requireApproval(r, deviceOf(r)); err != nil {
		return nil, err
	}
	if mapOf(r["online_fallback"])["state"] == "awaiting" {
		return nil, fault.New(fault.Invalid, "Choose whether to prepare an erase-data plan / 请先选择是否准备清空数据的后备计划")
	}
	if mapOf(r["expand_reset_offer"])["state"] == "awaiting" {
		return nil, fault.New(fault.Invalid, "Review the expansion reset choice first / 请先确认扩容是否改为清空数据方案")
	}
	if mapOf(r["nv_recovery"])["state"] == "awaiting" {
		return nil, fault.New(fault.Invalid, "NV recovery is not provided by the Go engine yet / Go 引擎尚未支持 NV 恢复")
	}
	if r["status"] == "completed" {
		return txn.Public(r), nil
	}
	path, _ := params["path"].(string)
	if path == "" {
		path = s.PackageRoot
	}
	method, _ := mapOf(r["choices"])["method"].(string)
	if method == "uninstall" && r["status"] == "ready" && planInt(mapOf(r["uninstall"])["version"]) == 1 &&
		!effectDone(r, "uninstall-arm") {
		return nil, fault.New(fault.Invalid, "Regenerate the old removal plan to check data preservation / 请重新生成旧版卸载计划，先检查能否保留 Android 数据")
	}
	current, err := pkg.Inspect(path)
	if err != nil {
		return nil, err
	}
	if err := compatible(mapOf(r["package"]), current); err != nil {
		return nil, err
	}
	r["package"] = current
	if command == "start" && params["confirmed"] != true {
		return nil, fault.New(fault.Invalid, "Confirm the displayed plan / 请确认安装计划")
	}
	if command != "start" && r["status"] == "ready" {
		return nil, fault.New(fault.Invalid, "This plan has not been confirmed / 此计划尚未确认")
	}
	// an explicit choice of another connection to the same device while a removal or expansion is paused
	if serial := params["serial"]; command != "start" && (method == "uninstall" || method == "expand") &&
		plan.Truthy(serial) && serial != mapOf(r["device"])["serial"] {
		if err := s.rebindMaintenance(r, serial, current); err != nil {
			return nil, err
		}
	}
	if err := s.Store.Save(r); err != nil {
		return nil, err
	}
	password, _ := params["password"].(string)
	ctx := &txn.Context{Store: s.Store, Record: r, Emit: func(kind string, data any) { s.Emit(kind, data, nil) }}
	ctx.Private = append(ctx.Private, password)
	r["cancel_requested"] = false
	r["error"] = nil
	e := &s.run
	e.mu.Lock()
	e.ctx, e.password, e.client, e.usbPrepared = ctx, password, nil, map[string]bool{}
	e.verification, e.reboot = nil, ""
	e.wake = make(chan struct{}, 1)
	e.done = make(chan struct{})
	done := e.done
	e.mu.Unlock()
	public := txn.Public(r)
	go func() {
		defer close(done)
		s.execute(ctx)
	}()
	return public, nil
}

// deviceOf is the record's saved device as a probe result (for the model approval check).
func deviceOf(r txn.Record) probe.Device {
	device := omap.New()
	saved := mapOf(r["device"])
	keys := make([]string, 0, len(saved))
	for k := range saved {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		device.Set(k, saved[k])
	}
	return device
}

// compatible is state.compatible: the package of a confirmed plan must be the same content.
func compatible(old, current map[string]any) error {
	var reasons []string
	for _, key := range []string{"protocol", "adapter", "profile", "layout", "kernel"} {
		a, b := fmt.Sprint(normalize(old[key])), fmt.Sprint(normalize(current[key]))
		if a != b {
			reasons = append(reasons, fmt.Sprintf("%s: %v -> %v", key, pyValue(old[key]), pyValue(current[key])))
		}
	}
	oldPayloads, newPayloads := mapOf(old["payloads"]), mapOf(current["payloads"])
	names := map[string]bool{}
	for n := range oldPayloads {
		names[n] = true
	}
	for n := range newPayloads {
		names[n] = true
	}
	sorted := make([]string, 0, len(names))
	for n := range names {
		sorted = append(sorted, n)
	}
	sort.Strings(sorted)
	for _, n := range sorted {
		if fmt.Sprint(oldPayloads[n]) != fmt.Sprint(newPayloads[n]) {
			reasons = append(reasons, "payload changed: "+n)
		}
	}
	if len(reasons) > 0 {
		return fault.New(fault.Invalid, "%s", "Incompatible package / 安装包不兼容: "+strings.Join(reasons, "; "))
	}
	return nil
}

func normalize(v any) any {
	if n, ok := v.(json.Number); ok {
		return n.String()
	}
	return v
}

func pyValue(v any) string {
	if v == nil {
		return "None"
	}
	return fmt.Sprint(normalize(v))
}

// execute is service.run for the MU300 family: under the device locks, continue a committed
// installation to its verification, or wait for Android, check the plan again and carry it out.
func (s *Service) execute(ctx *txn.Context) {
	e := &s.run
	r := ctx.Record
	err := func() error {
		r["installer_environment"] = map[string]any{"platform": "desktop"}
		if err := s.Store.Save(r); err != nil {
			return err
		}
		ctx.Log(`Installer runtime: {"platform": "desktop"}`, "debug", "host")
		device := mapOf(r["device"])
		identities := map[string]bool{}
		for _, key := range []string{"serial", "cid"} {
			if v, ok := device[key].(string); ok {
				identities[v] = true
			}
		}
		ordered := make([]string, 0, len(identities))
		for v := range identities {
			ordered = append(ordered, v)
		}
		sort.Strings(ordered)
		for _, identity := range ordered {
			// DeviceLock: in the per-user lock folder (D4), not the store's own as in R2
			held, err := lock.Acquire(s.lockDirectory(), identity)
			if err != nil {
				return err
			}
			defer held.Release()
		}
		choices := mapOf(r["choices"])
		method, _ := choices["method"].(string)
		if method == "expand" {
			x, err := s.newExpander(ctx)
			if err != nil {
				return err
			}
			return x.run()
		}
		if method == "uninstall" {
			u, err := s.newUninstaller(ctx)
			if err != nil {
				return err
			}
			return u.run()
		}
		decided := mapOf(r["plan"])
		if decided["shrink_strategy"] == "online-f2fs" && mapOf(r["online_shrink"])["state"] != "verified" {
			// Android shrinks its data online first; the committed table needs one reboot
			err := s.onlineShrink(ctx).run()
			if fault.Of(err) == fault.Pending {
				if _, err := s.waitAndroid(ctx, true); err != nil {
					return err
				}
				err = s.onlineShrink(ctx).run()
			}
			if err != nil {
				return err
			}
		}
		if r["stage"] == "openwrt_boot" || r["stage"] == "verify_capacity" || committed(r) {
			if err := s.openwrtWaitStage(ctx, "", ""); err != nil {
				return err
			}
			return s.waitOpenWrt(ctx)
		}
		if plan.Truthy(r["legacy"]) {
			if _, err := s.waitAndroid(ctx, true); err != nil {
				return err
			}
		} else if method != "update" {
			actual, err := s.waitAndroid(ctx, false)
			if err != nil {
				return err
			}
			// the plan is computed again right before execution: stale TF geometry or GPT gaps never pass
			if decided["shrink_strategy"] == "online-f2fs" {
				info, err := plan.InspectOnline(e.client, actual)
				if err != nil {
					return err
				}
				actual.Set("online_shrink", info)
			}
			fresh, err := plan.Install(mapOf(r["package"]), actual, choices)
			if err != nil {
				return err
			}
			for _, key := range []string{"wipe", "target", "openwrt_bytes", "android_bytes", "gap_start", "target_identity"} {
				if !sameJSON(fresh.Value(key), decided[key]) {
					return fault.New(fault.Invalid, "%s", "Installation plan changed; inspect and confirm again / 安装计划发生变化，请重新检查并确认: "+key)
				}
			}
		}
		if err := ctx.Stage("prepare", "running", nil); err != nil {
			return err
		}
		pending, err := s.carryOut(ctx)
		if err != nil {
			return err
		}
		if pending && plan.Truthy(r["legacy"]) {
			// the offline preparation reset Android: wait for it, then resume from the saved transaction
			if _, err := s.waitAndroid(ctx, true); err != nil {
				return err
			}
			if _, err := s.carryOut(ctx); err != nil {
				return err
			}
		}
		if err := s.openwrtWaitStage(ctx, "", ""); err != nil {
			return err
		}
		return s.waitOpenWrt(ctx)
	}()
	if err == nil || fault.Of(err) == fault.DecisionRequired || fault.Of(err) == fault.FormatRequired {
		// a decision the record already holds (online_fallback) waits for the user
		return
	}
	stage, _ := r["stage"].(string)
	if fault.Of(err) == fault.Cancelled {
		ctx.Stage(stage, "cancelled", nil)
		return
	}
	ctx.Private = append(ctx.Private, e.password)
	ctx.Log(err.Error(), "error", "exception")
	message := []rune(ctx.Sanitize(err.Error()))
	if len(message) > 2000 {
		message = message[:2000]
	}
	text := string(message)
	device := mapOf(r["device"])
	for _, private := range []any{device["serial"], device["cid"], e.password, mapOf(r["secrets"])["wifi_key"]} {
		if p, ok := private.(string); ok && p != "" {
			text = strings.ReplaceAll(text, p, "[redacted]")
		}
	}
	code := "operation_failed"
	switch fault.Of(err) {
	case fault.Recovery:
		code = "recovery_required"
	case fault.CapacityMismatch:
		code = "capacity_mismatch"
	}
	method := mapOf(r["choices"])["method"]
	effects := mapOf(r["effects"])
	shrink := mapOf(r["online_shrink"])["state"]
	retryable := !plan.Truthy(r["unsafe"]) || plan.Truthy(r["legacy"]) ||
		shrink == "prepared" || shrink == "started" || shrink == "gpt-committed" || method == "uninstall" || method == "expand" ||
		method == "reinstall" && plan.Truthy(r["generic_device"]) && mapOf(effects["root-part-write"])["state"] == "done"
	r["error"] = omap.Of("code", code, "message", text, "retryable", retryable)
	ctx.Stage(stage, "failed", nil)
}

// sameJSON is Python's == between a value the engine made and one read back from a record: both as JSON,
// objects by their keys, numbers by their text.
func sameJSON(a, b any) bool {
	decode := func(v any) (any, bool) {
		text, err := json.Marshal(v)
		if err != nil {
			return nil, false
		}
		d := json.NewDecoder(bytes.NewReader(text))
		d.UseNumber()
		var out any
		return out, d.Decode(&out) == nil
	}
	x, okA := decode(a)
	y, okB := decode(b)
	return okA && okB && reflect.DeepEqual(x, y)
}

func jsonValue(v any) any {
	switch t := v.(type) {
	case int64:
		return json.Number(fmt.Sprint(t))
	case int:
		return json.Number(fmt.Sprint(t))
	}
	return v
}

// committed is adapter.installation_committed for the MU300 family: final verified effects mean the
// next restart only verifies, it never replays the installation.
func committed(r txn.Record) bool {
	method := mapOf(r["choices"])["method"]
	if plan.Truthy(r["legacy"]) || mapOf(r["plan"])["method"] != method {
		return false
	}
	done := map[string]bool{}
	for name, value := range mapOf(r["effects"]) {
		if mapOf(value)["state"] == "done" {
			done[name] = true
		}
	}
	if method == "update" {
		return done["update-commit"]
	}
	if mapOf(r["package"])["adapter"] != "mu300" {
		return false
	}
	switch method {
	case "boot":
		return done["misc-trial"]
	case "tf":
		return done["root-tf-write"]
	case "part", "reinstall", "image":
		for name := range done {
			if strings.HasPrefix(name, "boot-and-misc-") {
				return true
			}
		}
	}
	return false
}

// carryOut is adapter.execute for the MU300 family: the device probed again under the plan's approval,
// then a two-stage installation resumed from its saved transaction, or the computer backup and the
// installation itself. PENDING reports an installation the device continues after a reboot.
func (s *Service) carryOut(ctx *txn.Context) (pending bool, err error) {
	r := ctx.Record
	method, _ := mapOf(r["choices"])["method"].(string)
	switch method {
	case "tf", "part", "reinstall", "image", "boot", "update":
	default:
		return false, fault.New(fault.Recovery, "Installation method differs from the saved plan / 安装方式与已保存计划不一致，已停止")
	}
	if mapOf(r["plan"])["method"] != method {
		return false, fault.New(fault.Recovery, "Installation method differs from the saved plan / 安装方式与已保存计划不一致，已停止")
	}
	decided := mapOf(r["plan"])
	part := decided["gap_start"] != nil || decided["target"] == "userdata shrink"
	if method != "reinstall" && method != "tf" && method != "boot" && (method != "part" || !part) {
		return false, fault.New(fault.Invalid, "The Go engine does not carry out %v installations yet / Go 引擎尚未支持执行此安装", method)
	}
	fresh, err := s.probeRun(ctx, method)
	if err != nil {
		return false, err
	}
	if legacy, _ := r["legacy"].(string); legacy != "" {
		return s.resume(ctx, method, legacy)
	}
	if committed(r) {
		// the final selection follows the image and root readback: only the boot remains to be verified
		return false, nil
	}
	if method == "boot" {
		return s.trialBoot(ctx)
	}
	return s.install(ctx, fresh)
}

// probeRun is the adapter's probe inside an operation: the model approval and the USB preparation follow
// a ready probe.
func (s *Service) probeRun(ctx *txn.Context, method string) (probe.Device, error) {
	e := &s.run
	r := ctx.Record
	serial, _ := mapOf(r["device"])["serial"].(string)
	root, _ := mapOf(r["package"])["path"].(string)
	if e.client == nil || e.client.Serial != serial {
		client, err := s.Client(root)
		if err != nil {
			return nil, err
		}
		e.client = client.For(serial)
		e.client.Log = func(line string) { ctx.Log(line, "debug", "transport") }
	}
	profileName, _ := mapOf(r["package"])["profile"].(string)
	device, err := probe.Probe(e.client, probe.Package{Path: root, Profile: profileName}, serial, method, true)
	if err != nil {
		return nil, err
	}
	if device.Value("readiness") != "ready" {
		return device, nil
	}
	if err := requireApproval(r, device); err != nil {
		return nil, err
	}
	return device, s.prepareTransport(ctx, device)
}

func (s *Service) prepareTransport(ctx *txn.Context, device probe.Device) error {
	e := &s.run
	r := ctx.Record
	serial, _ := device.Value("serial").(string)
	bootID, _ := device.Value("boot_id").(string)
	key := serial + "\x00" + bootID
	if e.usbPrepared[key] || plan.Truthy(r["unsafe"]) {
		return nil
	}
	switch r["stage"] {
	case "openwrt_boot", "verify_capacity", "uninstall_offline", "expand_offline", "verify_android":
		return nil
	}
	if state := mapOf(r["online_shrink"])["state"]; state == "started" || state == "gpt-committed" {
		return nil
	}
	expected := mapOf(r["device"])
	for _, k := range []string{"cid", "profile", "slot"} {
		if fmt.Sprint(device.Value(k)) != fmt.Sprint(expected[k]) {
			return fault.New(fault.Recovery, "Device identity changed before USB preparation / USB 准备前设备身份发生变化，请重新检查")
		}
	}
	err := prepareUSB(e.client, bootID, func(code string) { s.Emit("notice", map[string]any{"code": code}, nil) }, ctx.Boundary)
	if err != nil {
		return err
	}
	e.usbPrepared[key] = true
	return nil
}

// waitAndroid waits, without a deadline, until the recorded device is ready with the planned identity.
func (s *Service) waitAndroid(ctx *txn.Context, requireNewBoot bool) (probe.Device, error) {
	e := &s.run
	r := ctx.Record
	method, _ := mapOf(r["choices"])["method"].(string)
	for {
		if err := ctx.Boundary(); err != nil {
			return nil, err
		}
		device, err := s.probeRun(ctx, method)
		if err != nil && !transportError(err) {
			return nil, err
		}
		if err != nil {
			if err := ctx.Stage("android_boot", "waiting_device", nil); err != nil {
				return nil, err
			}
		} else {
			readiness, _ := device.Value("readiness").(string)
			if readiness == "" {
				readiness = "android_boot"
			}
			if readiness == "ready" {
				saved := mapOf(r["device"])
				for _, k := range []string{"cid", "profile", "slot"} {
					if fmt.Sprint(device.Value(k)) != fmt.Sprint(saved[k]) {
						return nil, fault.New(fault.Recovery, "Device identity or Android slot changed since plan / 设备或 Android 槽位与计划不一致")
					}
				}
				if requireNewBoot && plan.Truthy(mapOf(r["plan"])["two_stage"]) && plan.Truthy(saved["boot_id"]) &&
					device.Value("boot_id") == saved["boot_id"] {
					if err := ctx.Stage("android_boot", "waiting_device", nil); err != nil {
						return nil, err
					}
					if err := e.sleep(3 * time.Second); err != nil {
						return nil, err
					}
					continue
				}
				if err := ctx.Stage("root_ready", "running", nil); err != nil {
					return nil, err
				}
				return device, nil
			}
			status := "waiting_user"
			if readiness == "android_boot" {
				status = "waiting_device"
			}
			if err := ctx.Stage(readiness, status, nil); err != nil {
				return nil, err
			}
		}
		if err := e.sleep(3 * time.Second); err != nil {
			return nil, err
		}
	}
}

func (s *Service) openwrtWaitStage(ctx *txn.Context, problem, connection string) error {
	r := ctx.Record
	method := mapOf(r["choices"])["method"]
	manual := method != "update" && method != "boot" && !plan.Truthy(r["openwrt_confirmed"]) && !plan.Truthy(r["adb_reboot_requested"])
	host := managementHost(r)
	status := "waiting_device"
	if manual || problem != "" {
		status = "waiting_user"
	}
	details := omap.Of("host", host, "reboot_manually", manual, "boot_confirmed", plan.Truthy(r["openwrt_confirmed"]),
		"verification_error", nullable(problem), "connection_state", nullable(connection))
	return ctx.Stage("openwrt_boot", status, detailsMap(details))
}

func nullable(s string) any {
	if s == "" {
		return nil
	}
	return s
}

func detailsMap(m *omap.Map) map[string]any {
	out := map[string]any{}
	for _, k := range m.Keys() {
		out[k] = m.Value(k)
	}
	return out
}

func managementHost(r txn.Record) string {
	if host, ok := mapOf(r["choices"])["host"].(string); ok && host != "" {
		return host
	}
	return "192.168.77.1"
}

// processDeviceReboot carries out a pending reboot_device request on this worker, never during a write.
func (s *Service) processDeviceReboot(ctx *txn.Context) error {
	e := &s.run
	r := ctx.Record
	e.mu.Lock()
	requested := e.reboot == r["id"]
	e.mu.Unlock()
	if !requested {
		return nil
	}
	defer func() {
		e.mu.Lock()
		if e.reboot == r["id"] {
			e.reboot = ""
		}
		e.mu.Unlock()
	}()
	submitted := false
	err := func() error {
		if err := ctx.Boundary(); err != nil {
			return err
		}
		if !canRebootDevice(r) {
			return fault.New(fault.Invalid, "Device restart is no longer available / 当前阶段已不能重启设备")
		}
		actual, err := s.probeRun(ctx, "boot")
		if err != nil {
			return err
		}
		saved := mapOf(r["device"])
		same := actual.Value("readiness") == "ready" && actual.Value("system") == "Android"
		for _, k := range []string{"serial", "cid", "profile", "slot"} {
			same = same && fmt.Sprint(actual.Value(k)) == fmt.Sprint(saved[k])
		}
		if !same {
			return fault.New(fault.Invalid, "The recorded Android device is unavailable; if already restarting, wait, otherwise restart it manually / 无法确认原 Android 设备；若已重启请等待，否则请手动重启")
		}
		if err := ctx.Boundary(); err != nil {
			return err
		}
		r["adb_reboot_requested"] = true
		if err := s.openwrtWaitStage(ctx, "", ""); err != nil {
			return err
		}
		ctx.Log("Requesting ADB reboot of the verified installation device / 正在请求已核验设备通过 ADB 重启", "debug", "reboot")
		submitted = true
		_, err = e.client.Call(15*time.Second, true, "reboot")
		return err
	}()
	if err == nil || fault.Of(err) == fault.Cancelled {
		return err
	}
	text := strings.ToLower(err.Error())
	lost := submitted && (fault.Of(err) == fault.CommandTimeout || transportError(err) &&
		containsAny(text, "closed", "offline", "not found", "no devices", "reset", "eof", "disconnected"))
	if lost {
		ctx.Log("ADB disconnected after the reboot request; waiting for OpenWrt / 重启请求后 ADB 已断开，等待 OpenWrt", "debug", "reboot")
		return nil
	}
	r["adb_reboot_requested"] = false
	return s.openwrtWaitStage(ctx, err.Error(), "")
}

func containsAny(text string, words ...string) bool {
	for _, w := range words {
		if strings.Contains(text, w) {
			return true
		}
	}
	return false
}

var rootDevice = regexp.MustCompile(`^/dev/(?:block/)?(?:mmcblk\d+(?:p\d+)?|sd[a-z]+(?:[1-9][0-9]*)?|loop\d+)$`)

// identityScript is storage.runtime_identity_script: the storage identity, read on the running OpenWrt.
func identityScript(r txn.Record) (string, error) {
	root, _ := mapOf(r["package"])["path"].(string)
	source, err := os.ReadFile(filepath.Join(root, "desktop", "storage-lib.sh"))
	if err != nil {
		return "", err
	}
	library, err := storage.Library(string(source))
	if err != nil {
		return "", err
	}
	return library + "\nd=$(openwrt_storage_disk) && openwrt_storage_identity \"$d\"", nil
}

// waitOpenWrt is service.wait_openwrt: over SSH, the same hardware (CID), the installed root's real ext4
// capacity and a usable system. Transport loss is a wait without deadline; a wrong device or a wrong
// password waits for the user; a capacity or verification failure fails the operation.
func (s *Service) waitOpenWrt(ctx *txn.Context) error {
	e := &s.run
	r := ctx.Record
	host := managementHost(r)
	for {
		if err := ctx.Boundary(); err != nil {
			return err
		}
		if err := s.processDeviceReboot(ctx); err != nil {
			return err
		}
		e.mu.Lock()
		pending := e.verification
		e.verification = nil
		e.mu.Unlock()
		if pending != nil && pending.id == r["id"] {
			host, e.password = pending.host, pending.password
			ctx.Private = append(ctx.Private, pending.password)
			mapOf(r["choices"])["host"] = host
			r["openwrt_confirmed"] = true
			if err := s.openwrtWaitStage(ctx, "", ""); err != nil {
				return err
			}
			ctx.Log("User confirmed OpenWrt boot; checking the selected management address", "debug", "verification")
		}
		password := e.password
		if password == "" {
			password = "root"
		}
		done, err := s.verifyOnce(ctx, host, password)
		if done {
			return nil
		}
		if err != nil {
			switch kind := fault.Of(err); {
			case kind == fault.Pending:
				err = s.openwrtWaitStage(ctx, "", "")
			case kind == fault.Recovery:
				err = s.openwrtWaitStage(ctx, err.Error(), "")
			case kind == fault.Authentication:
				err = s.openwrtWaitStage(ctx, "SSH authentication failed; check the root password / SSH 认证失败，请核对 root 密码", "")
			case kind == fault.SSH || kind == fault.IO || kind == fault.Timeout || kind == fault.EOF ||
				kind == fault.Connection:
				ctx.Log("Waiting for OpenWrt reconnection: "+err.Error(), "debug", "reconnect")
				err = s.openwrtWaitStage(ctx, "", "reconnecting")
			default:
				return err
			}
			if err != nil {
				return err
			}
		}
	wait:
		for i := 0; i < 40; i++ {
			select {
			case <-e.wake:
				break wait // a verification or reboot request: handled at the loop's head
			case <-e.stopping():
				return fault.New(fault.Cancelled, "")
			case <-time.After(100 * time.Millisecond):
			}
		}
	}
}

// verifyOnce is one verification attempt; DONE when the operation completed.
func (s *Service) verifyOnce(ctx *txn.Context, host, password string) (bool, error) {
	r := ctx.Record
	client, err := remote.Dial(host, password, "", 10*time.Second)
	if err != nil {
		return false, err
	}
	defer client.Close()
	readBytes := func(script string) ([]byte, error) {
		result, err := client.Run(script, nil, 15*time.Second)
		if err != nil {
			return nil, err
		}
		if result.Status < 0 {
			return nil, fault.New(fault.EOF, "SSH closed before a command exit status was received")
		}
		if result.Status != 0 {
			return nil, fault.New(fault.Invalid, "Final verification command failed")
		}
		return result.Stdout, nil
	}
	read := func(script string) (string, error) {
		raw, err := readBytes(script)
		if err != nil {
			return "", err
		}
		if !utf8.Valid(raw) {
			return "", fault.New(fault.Encoding, "'utf-8' codec can't decode the verification output")
		}
		return pystr.Strip(string(raw)), nil
	}
	script, err := identityScript(r)
	if err != nil {
		return false, err
	}
	cid, err := read(script)
	if err != nil {
		return false, err
	}
	device := mapOf(r["device"])
	if cid != device["cid"] {
		return false, fault.New(fault.Recovery, "Management address belongs to another device / 管理地址对应另一台设备")
	}
	if err := ctx.Stage("verify_capacity", "running", nil); err != nil {
		return false, err
	}
	disk, err := read("cat /run/mu300/disk-dev")
	if err != nil {
		return false, err
	}
	if !rootDevice.MatchString(disk) {
		return false, fault.New(fault.Invalid, "Cannot identify installed root block device")
	}
	raw, err := readBytes("dd if=" + disk + " bs=1024 skip=1 count=1 2>/dev/null")
	if err != nil {
		return false, err
	}
	choices, decided := mapOf(r["choices"]), mapOf(r["plan"])
	method := choices["method"]
	grow := any(true)
	if method == "part" || method == "reinstall" {
		if v, ok := decided["grow"]; ok {
			grow = v
		} else if v, ok := choices["grow"]; ok {
			grow = v
		}
	}
	allocated := planInt(decided["openwrt_bytes"])
	expected := int64(0)
	if plan.Truthy(grow) {
		expected = allocated
	}
	capacity, err := plan.Ext4Capacity(raw, 0)
	if err != nil {
		return false, err
	}
	check := omap.Of("device", disk, "filesystem_bytes", capacity, "allocated_bytes", decided["openwrt_bytes"],
		"expected_bytes", expected, "grow", grow, "adapter", mapOf(r["package"])["adapter"], "model", device["model"],
		"method", method, "status", "checking")
	r["capacity_check"] = check
	_, mismatch := plan.Ext4Capacity(raw, expected)
	if mismatch != nil {
		check.Set("status", "mismatch")
	} else {
		check.Set("status", "verified")
	}
	saveErr := s.Store.Save(r)
	if text, err := json.Marshal(check); err == nil {
		ctx.Log(string(text), "debug", "capacity")
	}
	if mismatch != nil {
		return false, mismatch
	}
	if saveErr != nil {
		return false, saveErr
	}
	if _, err := read("test -s /etc/openwrt_release && test -x /sbin/init"); err != nil {
		return false, err
	}
	result := omap.Of("filesystem_bytes", capacity, "url", "http://"+host,
		"backup_directory", filepath.Join(ctx.Directory(), "backup"), "model", device["model"],
		"temporary", method == "boot")
	if hotspot, ok := r["hotspot"]; ok && plan.Truthy(hotspot) {
		result.Set("hotspot", hotspot)
	}
	r["result"] = result
	// D6: the hotspot password leaves the record with the save that completes it (an 8-digit fingerprint
	// stays); a generated one is shown once, in the completion snapshot.
	secrets := mapOf(r["secrets"])
	key, _ := secrets["wifi_key"].(string)
	if _, present := secrets["wifi_key"]; present {
		delete(secrets, "wifi_key")
		sum := sha256.Sum256([]byte(key))
		secrets["wifi_key_fingerprint"] = hex.EncodeToString(sum[:])[:8]
		r["secrets"] = secrets
	}
	ctx.Reveal = key
	defer func() { ctx.Reveal = "" }()
	return true, ctx.Stage("complete", "completed", nil)
}

func planInt(v any) int64 {
	switch t := v.(type) {
	case json.Number:
		n, _ := t.Int64()
		return n
	case int64:
		return t
	}
	return 0
}
