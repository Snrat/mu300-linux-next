package service

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/lock"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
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
	s.Wait()
}

// Wait returns once the worker of the last started operation has ended (at once when none was started).
// The worker emits a final state before it has finished with the record (that stage's log line, its device
// locks): a frontend that ends its process on that event waits here first.
func (s *Service) Wait() {
	e := &s.run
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

// dispatchRun answers the protocol's commands of the running operation (and refuses the others while it
// runs), each through its typed operation.
func (s *Service) dispatchRun(command string, params map[string]any) (any, bool, error) {
	e := &s.run
	id, _ := params["transaction"].(string)
	accepted := map[string]any{"accepted": true}
	switch command {
	case "snapshot":
		if e.ctx == nil {
			return nil, true, nil
		}
		return e.ctx.Snapshot(), true, nil
	case "cancel":
		requested, deferred, err := s.Cancel()
		if err != nil {
			return nil, true, err
		}
		if !requested {
			return map[string]any{"accepted": false}, true, nil
		}
		return map[string]any{"accepted": true, "deferred": deferred}, true, nil
	case "can_close":
		return s.CanClose(), true, nil
	case "reboot_device":
		if err := s.RebootDevice(id); err != nil {
			return nil, true, err
		}
		return accepted, true, nil
	case "verify_openwrt":
		host, _ := params["host"].(string)
		password, isText := params["password"].(string)
		if _, present := params["password"]; !present {
			isText = true
		}
		if err := s.verifyOpenWrt(id, host, password, isText); err != nil {
			return nil, true, err
		}
		return accepted, true, nil
	case "hello", "list", "records", "delete_record", "diagnostics", "adb_connect", "adb_disconnect":
		return nil, false, nil
	}
	if command != "export" {
		if err := s.idle(); err != nil {
			return nil, true, err
		}
	}
	switch command {
	case "start", "resume", "retry":
		raw, present := params["transaction"]
		if !present {
			return nil, true, fault.MissingKey("transaction")
		}
		id, _ = raw.(string)
		req := RunRequest{ID: id, Start: command == "start", Confirmed: params["confirmed"] == true}
		req.Path, _ = params["path"].(string)
		req.Password, _ = params["password"].(string)
		serial, isText := params["serial"].(string)
		req.Serial = serial
		result, err := s.startOperation(req, params["serial"] == nil || isText)
		return result, true, err
	}
	return nil, false, nil
}

// Cancel asks the running operation to stop at its next safe point: REQUESTED when one runs, DEFERRED
// when it is inside a write that finishes first.
func (s *Service) Cancel() (requested, deferred bool, err error) {
	e := &s.run
	if e.ctx == nil || !e.alive() {
		return false, false, nil
	}
	e.ctx.Cancel = true
	e.ctx.Record.CancelRequested = true
	if err := s.Store.Save(e.ctx.Record); err != nil {
		return false, false, err
	}
	return true, e.ctx.Record.Unsafe, nil
}

// CanClose reports that no operation runs: the installer may close.
func (s *Service) CanClose() bool { return !s.run.alive() }

// RebootDevice asks the running operation ID, waiting for the user to restart the device into OpenWrt, to
// restart it over ADB.
func (s *Service) RebootDevice(id string) error {
	e := &s.run
	ctx := e.ctx
	if ctx == nil || !e.alive() || id != ctx.Record.ID || !canRebootDevice(ctx.Record) {
		return fault.New(fault.Invalid, "Device restart is unavailable at this stage / 当前阶段不能重启设备")
	}
	e.mu.Lock()
	e.reboot = ctx.Record.ID
	e.mu.Unlock()
	e.signal()
	return nil
}

// VerifyOpenWrt has the running operation ID, waiting for OpenWrt, verify it at HOST with PASSWORD (root's
// password, "" for none): the user confirmed it started.
func (s *Service) VerifyOpenWrt(id, host, password string) error {
	return s.verifyOpenWrt(id, host, password, true)
}

// verifyOpenWrt is VerifyOpenWrt; a protocol password that was not text (TEXT false) is refused in turn.
func (s *Service) verifyOpenWrt(id, host, password string, text bool) error {
	e := &s.run
	ctx := e.ctx
	if ctx == nil || !e.alive() || id != ctx.Record.ID || ctx.Record.Unsafe || ctx.Record.Stage != "openwrt_boot" ||
		ctx.Record.Status != "waiting_user" && ctx.Record.Status != "waiting_device" {
		return fault.New(fault.Invalid, "OpenWrt verification is unavailable at this stage / 当前阶段不能确认 OpenWrt 启动")
	}
	if !hostPattern.MatchString(host) {
		return fault.New(fault.Invalid, "Enter an IP address or hostname / 请输入 IP 地址或主机名")
	}
	if !text || utf8.RuneCountInString(password) > 4096 {
		return fault.New(fault.Invalid, "Invalid SSH password / SSH 密码无效")
	}
	e.mu.Lock()
	e.verification = &verification{id: ctx.Record.ID, host: host, password: password}
	e.mu.Unlock()
	e.signal()
	return nil
}

func canRebootDevice(r *txn.Record) bool {
	method := r.Choices.Method
	status := r.Status
	// a temporary boot restarts into its trial OpenWrt whenever it waits for it (D55); an installation only
	// while it waits for the user's restart
	return !r.Unsafe && !r.CancelRequested && r.Stage == "openwrt_boot" &&
		(status == "waiting_user" || status == "waiting_device") &&
		(method == "boot" || (method == "tf" || method == "part" || method == "reinstall") && r.Details["reboot_manually"] == true)
}

// requireApproval is model_compat.require_approval: a model mismatch needs the saved approval for this
// exact package, device and method.
func requireApproval(r *txn.Record, actual probe.Device) error {
	if actual.ModelMismatch == nil {
		return nil
	}
	approval := r.ModelOverride
	method := r.Choices.Method
	wanted, err := modelFingerprint(r.Package, actual, method)
	if err != nil {
		return err
	}
	if approval == nil || approval.Confirmation != "yes" || approval.Fingerprint != wanted {
		return fault.New(fault.Invalid, "Model changed or confirmation is missing; review the plan again / 机型发生变化或尚未确认，请重新查看安装计划并输入 yes")
	}
	return nil
}

// Run starts or continues the operation of record REQ.ID in a worker of its own; it is followed through
// the events (Events) and the record.
func (s *Service) Run(req RunRequest) error {
	_, err := s.startOperation(req, true)
	return err
}

// startOperation is Run; it returns the record's public snapshot as the worker starts (the protocol's
// answer). A protocol serial that was not text (SERIALTEXT false) is refused where the serial is used.
func (s *Service) startOperation(req RunRequest, serialText bool) (map[string]any, error) {
	if err := s.idle(); err != nil {
		return nil, err
	}
	r, err := s.Store.Load(req.ID)
	if err != nil {
		return nil, err
	}
	if r.Plan == nil {
		// a record without a plan (the command line's backup) has nothing to run
		return nil, fault.New(fault.Invalid, "This record has no plan to run / 此记录没有可执行的计划")
	}
	if err := requireApproval(r, recordDevice(r)); err != nil {
		return nil, err
	}
	if r.OnlineFallback.Awaiting() {
		return nil, fault.New(fault.Invalid, "Choose whether to prepare an erase-data plan / 请先选择是否准备清空数据的后备计划")
	}
	if r.Expand.Offer().Awaiting() {
		return nil, fault.New(fault.Invalid, "Review the expansion reset choice first / 请先确认扩容是否改为清空数据方案")
	}
	if r.Status == "completed" {
		return txn.Public(r), nil
	}
	path := req.Path
	if path == "" {
		path = s.PackageRoot
	}
	method := r.Choices.Method
	current, err := pkg.Inspect(path)
	if err != nil {
		return nil, err
	}
	if err := compatible(r.Package, *current); err != nil {
		return nil, err
	}
	r.Package = *current
	if req.Start && !req.Confirmed {
		return nil, fault.New(fault.Invalid, "Confirm the displayed plan / 请确认安装计划")
	}
	if !req.Start && r.Status == "ready" {
		return nil, fault.New(fault.Invalid, "This plan has not been confirmed / 此计划尚未确认")
	}
	// an explicit choice of another connection to the same device while a removal or expansion is paused
	// (a serial that is not text is refused)
	if !req.Start && (method == "uninstall" || method == "expand") &&
		(!serialText || req.Serial != "" && req.Serial != r.Device.Serial) {
		if err := s.rebindMaintenance(r, req.Serial, *current); err != nil {
			return nil, err
		}
	}
	if err := s.Store.Save(r); err != nil {
		return nil, err
	}
	password := req.Password
	ctx := &txn.Context{Store: s.Store, Record: r, Emit: func(kind string, data any) { s.Emit(kind, data, nil) }}
	ctx.Private = append(ctx.Private, password)
	r.CancelRequested = false
	r.Error = nil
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

// compatible is state.compatible: the package of a confirmed plan must be the same content.
func compatible(old, current txn.Package) error {
	var reasons []string
	for _, field := range []struct {
		key  string
		a, b any
	}{{"protocol", old.Protocol, current.Protocol}, {"adapter", old.Adapter, current.Adapter},
		{"profile", old.Profile, current.Profile}, {"layout", old.Layout, current.Layout}, {"kernel", old.Kernel, current.Kernel}} {
		if field.a != field.b {
			reasons = append(reasons, fmt.Sprintf("%s: %v -> %v", field.key, field.a, field.b))
		}
	}
	oldPayloads, newPayloads := old.Payloads, current.Payloads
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
		a, inOld := oldPayloads[n]
		b, inNew := newPayloads[n]
		if inOld != inNew || a != b {
			reasons = append(reasons, "payload changed: "+n)
		}
	}
	if len(reasons) > 0 {
		return fault.New(fault.Invalid, "%s", "Incompatible package / 安装包不兼容: "+strings.Join(reasons, "; "))
	}
	return nil
}

// execute is service.run for the MU300 family: under the device locks, continue a committed
// installation to its verification, or wait for Android, check the plan again and carry it out.
func (s *Service) execute(ctx *txn.Context) {
	e := &s.run
	r := ctx.Record
	err := func() error {
		identities := map[string]bool{}
		for _, v := range []string{r.Device.Serial, r.Device.CID} {
			if v != "" {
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
		choices := r.Choices
		method := choices.Method
		if method == "expand" {
			x, err := s.newExpander(ctx)
			if err != nil {
				return err
			}
			return x.run()
		}
		if method == "uninstall" {
			if r.Uninstall != nil && r.Uninstall.Outside != nil {
				// a root outside the partition table: removed from Android, no maintenance boot (G9c-3)
				return s.removeOutside(ctx)
			}
			u, err := s.newUninstaller(ctx)
			if err != nil {
				return err
			}
			return u.run()
		}
		decided := r.Plan
		if decided.ShrinkStrategy == "online-f2fs" && r.OnlineShrink.Phase() != "verified" {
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
		if r.Stage == "openwrt_boot" || r.Stage == "verify_capacity" || committed(r) {
			if method == "boot" && r.Done("misc-trial") && !r.OpenWrtConfirmed {
				if err := s.restartTrial(ctx); err != nil {
					return err
				}
			}
			if err := s.openwrtWaitStage(ctx, "", ""); err != nil {
				return err
			}
			return s.waitOpenWrt(ctx)
		}
		if r.Prepared != nil {
			if _, err := s.waitAndroid(ctx, true); err != nil {
				return err
			}
		} else {
			actual, err := s.waitAndroid(ctx, false)
			if err != nil {
				return err
			}
			// the plan is computed again right before execution: stale TF geometry or GPT gaps never pass. Once
			// the root write into unallocated space has begun the table holds that root, and the ledger and
			// the readback decide instead (D53)
			if r.Effects["root-free-write"] == nil {
				if err := planAgain(e, actual, choices, decided); err != nil {
					return err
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
		if pending && r.Prepared != nil {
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
	stage := r.Stage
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
	device := &r.Device
	private := []string{device.Serial, device.CID, e.password}
	if r.Secrets != nil {
		private = append(private, r.Secrets.WifiKey)
	}
	for _, p := range private {
		if p != "" {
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
	method := r.Choices.Method
	shrink := r.OnlineShrink.Phase()
	retryable := !r.Unsafe || r.Prepared != nil ||
		shrink == "prepared" || shrink == "started" || shrink == "gpt-committed" || method == "uninstall" || method == "expand" ||
		method == "reinstall" && r.GenericDevice != nil && r.Done("root-part-write")
	r.Error = map[string]any{"code": code, "message": text, "retryable": retryable}
	ctx.Stage(stage, "failed", nil)
}

// planAgain computes the plan again for the device as it is now (ACTUAL) and refuses one that differs
// from the confirmed plan DECIDED.
func planAgain(e *execution, actual probe.Device, choices txn.Choices, decided *txn.Plan) error {
	if decided.ShrinkStrategy == "online-f2fs" {
		info, err := plan.InspectOnline(e.client, actual)
		if err != nil {
			return err
		}
		actual.OnlineShrink = info
	}
	fresh, err := plan.Install(actual, choices)
	if err != nil {
		return err
	}
	sameGap := (fresh.GapStart == nil) == (decided.GapStart == nil) && txn.Deref(fresh.GapStart) == txn.Deref(decided.GapStart)
	sameCard := (fresh.TargetIdentity == nil) == (decided.TargetIdentity == nil) &&
		txn.Deref(fresh.TargetIdentity) == txn.Deref(decided.TargetIdentity)
	for _, c := range []struct {
		key  string
		same bool
	}{{"wipe", fresh.Wipe == decided.Wipe}, {"target", fresh.Target == decided.Target},
		{"openwrt_bytes", fresh.OpenWrtBytes == decided.OpenWrtBytes}, {"android_bytes", fresh.AndroidBytes == decided.AndroidBytes},
		{"gap_start", sameGap}, {"target_identity", sameCard}} {
		if !c.same {
			return fault.New(fault.Invalid, "%s", "Installation plan changed; inspect and confirm again / 安装计划发生变化，请重新检查并确认: "+c.key)
		}
	}
	return nil
}

// committed is adapter.installation_committed for the MU300 family: final verified effects mean the
// next restart only verifies, it never replays the installation.
func committed(r *txn.Record) bool {
	method := r.Choices.Method
	if r.Prepared != nil || r.Plan.Method != method {
		return false
	}
	done := map[string]bool{}
	for name, value := range r.Effects {
		if value.State == "done" {
			done[name] = true
		}
	}
	switch method {
	case "boot":
		return done["misc-trial"]
	case "tf":
		return done["root-tf-write"]
	case "part", "reinstall":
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
	method := r.Choices.Method
	switch method {
	case "tf", "part", "reinstall", "boot":
	default:
		return false, fault.New(fault.Recovery, "Installation method differs from the saved plan / 安装方式与已保存计划不一致，已停止")
	}
	if r.Plan.Method != method {
		return false, fault.New(fault.Recovery, "Installation method differs from the saved plan / 安装方式与已保存计划不一致，已停止")
	}
	decided := r.Plan
	part := decided.GapStart != nil || decided.Target == "userdata shrink"
	if method != "reinstall" && method != "tf" && method != "boot" && (method != "part" || !part) {
		return false, fault.New(fault.Invalid, "The Go engine does not carry out %v installations yet / Go 引擎尚未支持执行此安装", method)
	}
	fresh, err := s.probeRun(ctx, method)
	if err != nil {
		return false, err
	}
	if r.Prepared != nil {
		return s.resume(ctx, fresh, method, r.Prepared)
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
	serial := r.Device.Serial
	root := r.Package.Path
	if e.client == nil || e.client.Serial != serial {
		client, err := s.Client(root)
		if err != nil {
			return nil, err
		}
		e.client = client.For(serial)
		e.client.Log = func(line string) { ctx.Log(line, "debug", "transport") }
	}
	profileName := r.Package.Profile
	device, err := probe.Probe(e.client, probe.Package{Path: root, Profile: profileName}, serial, method, true)
	if err != nil {
		return nil, err
	}
	if device.Readiness != "ready" {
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
	serial := device.Serial
	bootID := device.BootID
	key := serial + "\x00" + bootID
	if e.usbPrepared[key] || r.Unsafe {
		return nil
	}
	switch r.Stage {
	case "openwrt_boot", "verify_capacity", "uninstall_offline", "expand_offline", "verify_android":
		return nil
	}
	if state := r.OnlineShrink.Phase(); state == "started" || state == "gpt-committed" {
		return nil
	}
	if expected := &r.Device; device.CID != expected.CID || device.Profile != expected.Profile || device.Slot != expected.Slot {
		return fault.New(fault.Recovery, "Device identity changed before USB preparation / USB 准备前设备身份发生变化，请重新检查")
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
	method := r.Choices.Method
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
			readiness := device.Readiness
			if readiness == "" {
				readiness = "android_boot"
			}
			if readiness == "ready" {
				saved := &r.Device
				if device.CID != saved.CID || device.Profile != saved.Profile || device.Slot != saved.Slot {
					return nil, fault.New(fault.Recovery, "Device identity or Android slot changed since plan / 设备或 Android 槽位与计划不一致")
				}
				if requireNewBoot && r.Plan.TwoStage && saved.BootID != "" &&
					device.BootID == saved.BootID {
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
	method := r.Choices.Method
	manual := method != "boot" && !r.OpenWrtConfirmed && !r.ADBRebootRequested
	host := managementHost(r)
	status := "waiting_device"
	if manual || problem != "" {
		status = "waiting_user"
	}
	details := map[string]any{"host": host, "reboot_manually": manual, "boot_confirmed": r.OpenWrtConfirmed,
		"verification_error": nullable(problem), "connection_state": nullable(connection)}
	return ctx.Stage("openwrt_boot", status, details)
}

func nullable(s string) any {
	if s == "" {
		return nil
	}
	return s
}

func managementHost(r *txn.Record) string {
	if host := r.Choices.Host; host != "" {
		return host
	}
	return "192.168.77.1"
}

// restartTrial asks the recorded Android device to restart into its temporary OpenWrt boot when a resumed
// temporary boot finds it still on the boot the operation recorded: the trial is written and verified, and
// the restart request was lost (an interruption between the two). Anywhere else, in OpenWrt, restarting,
// on another boot, it only waits (D55).
func (s *Service) restartTrial(ctx *txn.Context) error {
	r := ctx.Record
	actual, err := s.probeRun(ctx, "boot")
	if err != nil {
		return err
	}
	saved := &r.Device
	if actual.Readiness != "ready" || actual.System != "Android" || actual.Serial != saved.Serial ||
		actual.CID != saved.CID || actual.Slot != saved.Slot || actual.BootID == "" || actual.BootID != saved.BootID {
		return nil
	}
	if err := s.openwrtWaitStage(ctx, "", ""); err != nil {
		return err
	}
	ctx.Log("The device did not restart into the temporary boot; requesting the restart / 设备没有重启进入临时启动，正在请求重启", "info", "reboot")
	_, err = s.run.client.Reboot()
	return err
}

// processDeviceReboot carries out a pending reboot_device request on this worker, never during a write.
func (s *Service) processDeviceReboot(ctx *txn.Context) error {
	e := &s.run
	r := ctx.Record
	e.mu.Lock()
	requested := e.reboot == r.ID
	e.mu.Unlock()
	if !requested {
		return nil
	}
	defer func() {
		e.mu.Lock()
		if e.reboot == r.ID {
			e.reboot = ""
		}
		e.mu.Unlock()
	}()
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
		saved := &r.Device
		same := actual.Readiness == "ready" && actual.System == "Android" && actual.Serial == saved.Serial &&
			actual.CID == saved.CID && actual.Profile == saved.Profile && actual.Slot == saved.Slot
		if !same {
			return fault.New(fault.Invalid, "The recorded Android device is unavailable; if already restarting, wait, otherwise restart it manually / 无法确认原 Android 设备；若已重启请等待，否则请手动重启")
		}
		if err := ctx.Boundary(); err != nil {
			return err
		}
		r.ADBRebootRequested = true
		if err := s.openwrtWaitStage(ctx, "", ""); err != nil {
			return err
		}
		ctx.Log("Requesting ADB reboot of the verified installation device / 正在请求已核验设备通过 ADB 重启", "debug", "reboot")
		lost, err := e.client.Reboot()
		if lost {
			ctx.Log("ADB disconnected after the reboot request; waiting for OpenWrt / 重启请求后 ADB 已断开，等待 OpenWrt", "debug", "reboot")
		}
		return err
	}()
	if err == nil || fault.Of(err) == fault.Cancelled {
		return err
	}
	r.ADBRebootRequested = false
	return s.openwrtWaitStage(ctx, err.Error(), "")
}

var rootDevice = regexp.MustCompile(`^/dev/(?:block/)?(?:mmcblk\d+(?:p\d+)?|sd[a-z]+(?:[1-9][0-9]*)?|loop\d+)$`)

// identityScript is storage.runtime_identity_script: the storage identity, read on the running OpenWrt.
func identityScript(r *txn.Record) (string, error) {
	root := r.Package.Path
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
		if pending != nil && pending.id == r.ID {
			host, e.password = pending.host, pending.password
			ctx.Private = append(ctx.Private, pending.password)
			r.Choices.Host = host
			r.OpenWrtConfirmed = true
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
		return strings.TrimSpace(string(raw)), nil
	}
	script, err := identityScript(r)
	if err != nil {
		return false, err
	}
	cid, err := read(script)
	if err != nil {
		return false, err
	}
	device := &r.Device
	if cid != device.CID {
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
	decided := r.Plan
	method := r.Choices.Method
	grow := true
	if method == "part" || method == "reinstall" {
		grow = decided.Grow
	}
	allocated := decided.OpenWrtBytes
	expected := int64(0)
	if grow {
		expected = allocated
	}
	capacity, err := plan.Ext4Capacity(raw, 0)
	if err != nil {
		return false, err
	}
	check := &txn.CapacityCheck{Device: disk, FilesystemBytes: capacity, AllocatedBytes: decided.OpenWrtBytes,
		ExpectedBytes: expected, Grow: grow, Adapter: r.Package.Adapter, Model: device.Model, Method: method,
		Status: "verified"}
	r.CapacityCheck = check
	_, mismatch := plan.Ext4Capacity(raw, expected)
	if mismatch != nil {
		check.Status = "mismatch"
	}
	saveErr := s.Store.Save(r)
	text, _ := json.Marshal(check)
	ctx.Log(string(text), "debug", "capacity")
	if mismatch != nil {
		return false, mismatch
	}
	if saveErr != nil {
		return false, saveErr
	}
	if _, err := read("test -s /etc/openwrt_release && test -x /sbin/init"); err != nil {
		return false, err
	}
	result := map[string]any{"filesystem_bytes": capacity, "url": "http://" + host,
		"backup_directory": filepath.Join(ctx.Directory(), "backup"), "model": device.Model,
		"temporary": method == "boot"}
	if r.Hotspot != nil {
		result["hotspot"] = r.Hotspot
	}
	r.Result = result
	// D6: the hotspot password leaves the record with the save that completes it (an 8-digit fingerprint
	// stays); a generated one is shown once, in the completion snapshot.
	key := ""
	if secrets := r.Secrets; secrets != nil && secrets.WifiKey != "" {
		key = secrets.WifiKey
		sum := sha256.Sum256([]byte(key))
		secrets.WifiKey, secrets.WifiKeyFingerprint = "", hex.EncodeToString(sum[:])[:8]
	}
	ctx.Reveal = key
	defer func() { ctx.Reveal = "" }()
	return true, ctx.Stage("complete", "completed", nil)
}
