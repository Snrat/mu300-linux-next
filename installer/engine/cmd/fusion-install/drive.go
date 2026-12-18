package main

import (
	"errors"
	"fmt"
	"math"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/questions"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// The console front end of the engine for the main menu's two paths (tools/fusion_driver.py): an internal
// installation or an OpenWrt removal, Android's data kept. The reviewed plan is shown and started only
// after a typed "yes"; the transaction is then followed, wireless ADB reconnected while the device
// restarts. A plan that formats Android data is never accepted here. The engine runs in this process: the
// driver calls its operations directly and follows the operation through its events.

var (
	terminal = []string{"completed", "failed", "cancelled"}
	finished = append(append([]string{}, terminal...), "ready")
	waiting  = []string{"waiting_device", "waiting_user"}
)

const reconnectEvery = 20 * time.Second

// stageTitles are the driver's stage lines; other stages show their name.
var stageTitles = map[string]string{
	"backup":                 "Backing up partitions / 备份分区",
	"online_shrink":          "Shrinking Android data while Android runs / Android 运行中在线缩小数据分区",
	"root_ready":             "Checking the reclaimed space / 检查腾出的空间",
	"prepare":                "Preparing the installation / 准备安装",
	"transfer_install":       "Writing and verifying OpenWrt / 写入并校验 OpenWrt",
	"openwrt_boot":           "Waiting for OpenWrt to start / 等待 OpenWrt 启动",
	"verify_capacity":        "Verifying OpenWrt / 校验 OpenWrt",
	"uninstall_prepare":      "Preparing the removal / 准备卸载",
	"uninstall_check":        "Checking the installation again / 再次核对安装",
	"uninstall_restore_boot": "Restoring Android's boot / 恢复 Android 启动",
	"uninstall_clear":        "Deleting the userdata image or erasing the TF card / 删除 userdata 镜像或清空 TF 卡",
	"uninstall_offline":      "Device restarts for the offline removal / 设备重启进行离线卸载",
	"android_boot":           "Waiting for Android to start / 等待 Android 启动",
	"verify_android":         "Verifying Android / 校验 Android",
	"complete":               "Done / 完成",
}

// driverError is a refusal of the driver (exit 1); nothing was written unless it says so.
type driverError struct{ message string }

func (e *driverError) Error() string { return e.message }

func refuse(format string, args ...any) error { return &driverError{fmt.Sprintf(format, args...)} }

// declined is a confirmation the user did not give (exit 130); nothing was written.
var errDeclined = errors.New("Cancelled; nothing was written / 已取消，设备未做改动")

// message is one event of the engine: its kind and its data (the record's public snapshot, a log line, a
// transfer's progress or a notice).
type message struct {
	kind string
	data map[string]any
}

// queue holds the engine's events until the driver takes them; Push never blocks the engine.
type queue struct {
	mu    sync.Mutex
	items []message
	ready chan struct{}
}

func newQueue() *queue { return &queue{ready: make(chan struct{}, 1)} }

func (q *queue) push(kind string, data any) {
	fields, _ := data.(map[string]any)
	if fields == nil {
		return
	}
	q.mu.Lock()
	q.items = append(q.items, message{kind, fields})
	q.mu.Unlock()
	select {
	case q.ready <- struct{}{}:
	default:
	}
}

func (q *queue) take() []message {
	q.mu.Lock()
	defer q.mu.Unlock()
	items := q.items
	q.items = nil
	return items
}

func has(list []string, item any) bool {
	text, _ := item.(string)
	for _, v := range list {
		if v == text {
			return true
		}
	}
	return false
}

func mapOf(v any) map[string]any {
	m, _ := v.(map[string]any)
	if m == nil {
		return map[string]any{}
	}
	return m
}

func stringOf(v any) string { s, _ := v.(string); return s }

// size is BYTES as GiB with two decimals.
func size(bytes int64) string { return fmt.Sprintf("%.2f GiB", float64(bytes)/(1<<30)) }

// driver runs one operation of the engine in this process for the console.
type driver struct {
	svc       *service.Service
	out       *output
	ask       *questions.Asker
	events    *queue
	interrupt chan struct{} // Ctrl-C while an operation runs
	following atomic.Bool   // the operation has been started: Ctrl-C no longer ends the program
	now       func() time.Time
	// hotspotKey is the password of the hotspot the user named, given with every plan (never a choice: the
	// engine keeps it among the record's secrets, D28)
	hotspotKey string
}

func newDriver(svc *service.Service, out *output, ask *questions.Asker) *driver {
	d := &driver{svc: svc, out: out, ask: ask, events: newQueue(), interrupt: make(chan struct{}, 4), now: time.Now}
	svc.Events = d.events.push
	return d
}

// unfinished are the records of this state folder whose operation is not finished.
func (d *driver) unfinished() []*txn.Record {
	var pending []*txn.Record
	for _, r := range d.svc.Store.List() {
		if !has(finished, r.Status) {
			pending = append(pending, r)
		}
	}
	return pending
}

// chooseDevice is choose_device; with several devices the user selects one (D2, FUSION_ANS_DEVICE: a
// serial, or the number shown).
func (d *driver) chooseDevice(serial, address string) (string, error) {
	var listed []adb.Device
	var err error
	if address != "" {
		var connected adb.Connected
		if connected, err = d.svc.ConnectADB(address); err == nil {
			listed = connected.Devices
		}
	} else {
		listed, err = d.svc.Devices()
	}
	if err != nil {
		return "", err
	}
	var ready []string
	for _, device := range listed {
		if device.State == "device" {
			ready = append(ready, device.Serial)
		}
	}
	if serial != "" {
		if !has(ready, serial) {
			return "", refuse("%s is not an authorized Android device / 该设备未连接或未授权 ADB", serial)
		}
		return serial, nil
	}
	if address != "" {
		var wireless []string
		for _, s := range ready {
			if strings.HasPrefix(s, strings.Split(address, ":")[0]) {
				wireless = append(wireless, s)
			}
		}
		if len(wireless) == 1 {
			return wireless[0], nil
		}
	}
	switch len(ready) {
	case 1:
		return ready[0], nil
	case 0:
		return "", refuse("Connect exactly one authorized Android device, or select it with --serial / " +
			"请只连接一台已授权的 Android 设备，或用 --serial 指定")
	}
	if d.ask.Interactive() {
		for i, s := range ready {
			d.out.say("  %d. Device / 设备 ••••%s", i+1, s[max(0, len(s)-4):])
		}
	}
	answer, err := d.ask.Ask("FUSION_ANS_DEVICE", "Select device number / 选择设备编号: ", "")
	if err != nil {
		return "", err
	}
	answer = strings.TrimSpace(answer)
	if has(ready, answer) {
		return answer, nil
	}
	if n, err := strconv.Atoi(answer); err == nil && n >= 1 && n <= len(ready) {
		return ready[n-1], nil
	}
	return "", &questions.Unanswered{Name: "FUSION_ANS_DEVICE", Message: "Invalid device number; use --serial SERIAL / 设备编号无效"}
}

// summary is the plan's lines for the confirmation.
func summary(method string, device probe.Device, plan *txn.Plan) []string {
	before := device.UserdataBytes
	if method == "uninstall" && plan.Container != "" {
		return outsideSummary(plan)
	}
	if method == "uninstall" {
		previous := before
		if plan.PreviousAndroidBytes != nil {
			previous = *plan.PreviousAndroidBytes
		}
		remove := fmt.Sprintf("Remove OpenWrt partition %v (%s) / 删除 OpenWrt 分区", plan.Target, size(plan.OpenWrtBytes))
		if plan.RootLayout != "" && plan.RootOffsetBytes != nil {
			// an earlier installer's root in the disk's space after userdata, not in a partition: TARGET is the
			// whole disk, which "partition mmcblk0" made look like the thing removed
			remove = fmt.Sprintf("Remove the OpenWrt area an earlier installer put on %v at %s (%s) / "+
				"删除旧安装器放在 %v 上 %s 处的 OpenWrt 区域（%s）", plan.Target, size(*plan.RootOffsetBytes),
				size(plan.OpenWrtBytes), plan.Target, size(*plan.RootOffsetBytes), size(plan.OpenWrtBytes))
		}
		lines := []string{remove,
			fmt.Sprintf("Android data is kept; its partition grows %s -> %s / 保留 Android 数据，数据分区扩回",
				size(previous), size(plan.AndroidBytes)),
			"The device restarts several times; keep it powered / 设备会重启几次，请保持供电"}
		// what earlier installers left on Android, cleared once Android is verified (G9c-1)
		for _, left := range plan.Leftovers {
			if left.Kind == "module" {
				lines = append(lines, fmt.Sprintf("Back in Android, mark the old Magisk module %s for removal / "+
					"回到 Android 后标记旧的 Magisk 模块 %s，Magisk 下次启动时删除", left.Path, left.Path))
			} else {
				lines = append(lines, fmt.Sprintf("Back in Android, remove %s, left by an earlier installer / "+
					"回到 Android 后删除旧安装器留下的 %s", left.Path, left.Path))
			}
		}
		return lines
	}
	lines := []string{fmt.Sprintf("Install OpenWrt into a new %s partition / 新建 OpenWrt 独立分区", size(plan.OpenWrtBytes))}
	if plan.ShrinkStrategy == "online-f2fs" {
		lines = append(lines, fmt.Sprintf("Android data is kept; Android shrinks its data partition %s -> %s while it runs / "+
			"保留 Android 数据，在线缩小数据分区", size(before), size(plan.AndroidBytes)))
	} else {
		lines = append(lines, fmt.Sprintf("Android data is kept; its partition stays %s / 保留 Android 数据", size(before)))
	}
	return append(lines, "Android restarts once, then you restart the device into OpenWrt / Android 会重启一次，之后重启进入 OpenWrt")
}

// outsideSummary is the plan's lines of a removal whose root is on the TF card or in the userdata image
// (G9c-3): nothing restarts, Android's boot and boot selection come back, and the image goes or the card is
// kept or erased.
func outsideSummary(plan *txn.Plan) []string {
	var lines []string
	switch {
	case plan.Container == "image":
		lines = append(lines, fmt.Sprintf("Delete the userdata image %v (%s) / 删除 userdata 镜像", plan.Target, size(plan.OpenWrtBytes)))
	case plan.EraseCard:
		lines = append(lines, fmt.Sprintf("Erase the TF card's installation %v (%s); Android then offers to format the card / "+
			"清空 TF 卡上的安装，之后 Android 会提示格式化这张卡", plan.Target, size(plan.OpenWrtBytes)))
	default:
		lines = append(lines, fmt.Sprintf("Keep the TF card %v as it is; it no longer starts / 保留 TF 卡原样，它不会再被启动",
			plan.Target))
	}
	lines = append(lines, "The Linux slot gets Android's boot back and Android stays the default; Android's data is not changed / "+
		"Linux 槽恢复为 Android 的启动镜像，默认启动 Android；Android 数据不变",
		"Done from Android; the device does not restart / 在 Android 里完成，设备不重启")
	for _, left := range plan.Leftovers {
		if left.Kind == "module" {
			lines = append(lines, fmt.Sprintf("Mark the old Magisk module %s for removal / 标记旧的 Magisk 模块 %s，Magisk 下次启动时删除",
				left.Path, left.Path))
		} else {
			lines = append(lines, fmt.Sprintf("Remove %s, left by an earlier installer / 删除旧安装器留下的 %s", left.Path, left.Path))
		}
	}
	return lines
}

// refusal says why a plan that needs another confirmation is not carried out here.
func refusal(confirm *service.Confirmation) error {
	kind, reason := confirm.Kind, confirm.Reason
	if kind == "format_android" {
		return refuse("Keeping Android data is not possible on this device, and this entry never formats it. "+
			"Nothing was written. Reason: %s / 此设备无法保留 Android 数据，本入口不会格式化，"+
			"设备未做改动。如需格式化，请在“其他”菜单里使用命令行安装器的显式选项。", reason)
	}
	return refuse("The plan needs a confirmation this entry does not give (%v): %s / 计划需要额外确认，未执行", kind, reason)
}

// prepare is what every new operation does first: no unfinished operation, the device, the package for
// it and the probe for METHOD, which must find Android ready. Returns the serial and the probe.
func (d *driver) prepare(method, serial, address string, allowUnsigned bool) (string, probe.Device, error) {
	if pending := d.unfinished(); len(pending) > 0 {
		var ids []string
		for _, r := range pending {
			ids = append(ids, fmt.Sprintf("%v (%v, %v/%v)", r.ID, r.Choices.Method, r.Status, r.Stage))
		}
		return "", nil, refuse("An earlier operation is not finished: %s. Continue it with --resume ID / 有未完成的操作，请用 --resume 继续",
			strings.Join(ids, ", "))
	}
	serial, err := d.chooseDevice(serial, address)
	if err != nil {
		return "", nil, err
	}
	selected, err := d.svc.SelectPackage(d.svc.PackageRoot, serial, allowUnsigned)
	if err != nil {
		return "", nil, err
	}
	if signer := selected.Signer; signer != "" {
		d.out.say("Signed by %s / 签名者：%s", signer, signer)
		d.out.event("info", map[string]any{"key": "signer", "value": signer})
	} else {
		d.out.say("WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证")
		d.out.event("info", map[string]any{"key": "signer", "value": nil})
	}
	device, _, err := d.svc.Probe(serial, method)
	if err != nil {
		return "", nil, err
	}
	if device.Readiness != "ready" {
		return "", nil, refuse("Android is not ready (%v): finish setup, allow USB debugging and grant root, then run again / "+
			"Android 尚未就绪：请完成初始化、授权调试并授予 root 后重试", device.Readiness)
	}
	return serial, device, nil
}

// mismatch is how the device's model differs from the package's.
func mismatch(w *profile.Warning) string {
	if w == nil {
		return "?"
	}
	return fmt.Sprintf("the device is %s (board %s, platform %s), the package is for %s (%s)", w.ActualModel, w.ActualBoard,
		w.ActualPlatform, w.ExpectedProfile, strings.Join(w.ExpectedModels, ", "))
}

// plan plans CHOICES for SERIAL. A model that differs from the package's is an explicit decision bound
// to this device (D18): FUSION_ANS_MODEL_MISMATCH, then the same plan with its token. A removal of a
// third-party installation needs MIGRATE, and one whose root holds systems other than OpenWrt ERASE
// (INSTALLER-MIGRATION 7.6: FUSION_ANS_MIGRATE, FUSION_ANS_ERASE_SYSTEMS), each followed by the same plan
// with its token; a question asked again after its answer is left to the caller.
func (d *driver) plan(serial string, choices txn.Choices) (*service.Planned, error) {
	req := service.PlanRequest{Serial: serial, Choices: choices}
	if d.hotspotKey != "" {
		req.HotspotKey = &d.hotspotKey
	}
	planned, err := d.svc.Plan(req)
	if err == nil && planned.Confirm != nil && planned.Confirm.Kind == "model_mismatch" {
		d.out.say("WARNING: the device's model differs from this package: %s / 警告：设备型号与安装包不符", mismatch(planned.Confirm.Warning))
		answer, err := d.ask.Ask("FUSION_ANS_MODEL_MISMATCH", "Type yes to install this package anyway / 输入 yes 仍然安装 [no]: ", "no")
		if err != nil {
			return nil, err
		}
		if strings.TrimSpace(answer) != "yes" {
			return nil, errDeclined
		}
		req.ModelConfirmed, req.ModelToken = true, planned.Confirm.Token
		planned, err = d.svc.Plan(req)
	}
	for err == nil && planned.Confirm != nil {
		confirm := planned.Confirm
		switch {
		case confirm.Kind == "migrate_third_party" && req.MigrateToken == "":
			if err := d.migrate(confirm); err != nil {
				return nil, err
			}
			req.MigrateToken = confirm.Token
		case confirm.Kind == "erase_systems" && req.SystemsToken == "":
			if err := d.eraseSystems(confirm); err != nil {
				return nil, err
			}
			req.SystemsToken = confirm.Token
		case confirm.Kind == "tf_card" && req.Choices.EraseCard == nil:
			erase, err := d.tfCard(confirm)
			if err != nil {
				return nil, err
			}
			req.Choices.EraseCard = &erase
		default:
			return planned, nil
		}
		planned, err = d.svc.Plan(req)
	}
	return planned, err
}

// tfCard shows an installation on the TF card and takes FUSION_ANS_TF_CARD: keep the card as it is (the
// default) or erase it; erasing is confirmed with ERASE on the plan (D3).
func (d *driver) tfCard(confirm *service.Confirmation) (bool, error) {
	where := confirm.Container
	if where == nil {
		return false, refuse("The plan names no TF card / 计划没有给出 TF 卡")
	}
	d.out.say("The installation is on the TF card %s (%s); the removal gives the Linux slot Android's boot back. "+
		"The card can be kept as it is, or erased / 安装在 TF 卡 %s 上：卸载会把 Linux 槽恢复为 Android 的启动镜像，TF 卡可以原样保留，也可以清空:",
		where.Name, size(where.Bytes), where.Name)
	d.out.event("info", map[string]any{"key": "container", "value": where})
	d.systems(confirm)
	answer, err := d.ask.Ask("FUSION_ANS_TF_CARD", "TF card: keep or erase / TF 卡保留（keep）还是清空（erase） [keep]: ", "keep")
	if err != nil {
		return false, err
	}
	switch strings.TrimSpace(answer) {
	case "", "keep":
		return false, nil
	case "erase":
		return true, nil
	}
	return false, &questions.Unanswered{Name: "FUSION_ANS_TF_CARD", Message: "Answer keep or erase / 请回答 keep 或 erase"}
}

// systems lists a removal's systems.
func (d *driver) systems(confirm *service.Confirmation) {
	for _, s := range confirm.Systems {
		d.out.say("  %s: %s %s", s.Directory, s.Name, s.Version)
	}
	d.out.event("info", map[string]any{"key": "systems", "value": confirm.Systems})
}

// migrate shows a third-party installation and takes FUSION_ANS_MIGRATE.
func (d *driver) migrate(confirm *service.Confirmation) error {
	where := confirm.Container
	if where == nil {
		return refuse("The plan names no third-party container / 计划没有给出第三方容器的位置")
	}
	place := "raw region of the disk / 磁盘裸区域"
	switch where.Kind {
	case "partition":
		place = "partition / 分区 " + where.Name
	case "tf":
		place = "TF card / TF 卡 " + where.Name
	}
	d.out.say("A third-party installation was recognized; this removal deletes it and does not keep its settings. " +
		"Install Fusion afterwards as a new installation / 识别到第三方安装：卸载会删除它，不保留旧配置，之后按全新安装装 Fusion:")
	d.out.say("  %s, label / 标签 %s, offset / 偏移 %d, %s", place, where.Label, where.Offset, size(where.Bytes))
	d.out.event("info", map[string]any{"key": "container", "value": where})
	d.systems(confirm)
	answer, err := d.ask.Ask("FUSION_ANS_MIGRATE", "Type MIGRATE to remove this installation / 输入 MIGRATE 卸载这个安装 [no]: ", "no")
	if err != nil {
		return err
	}
	if strings.TrimSpace(answer) != "MIGRATE" {
		return errDeclined
	}
	return nil
}

// eraseSystems shows the systems other than OpenWrt a removal deletes and takes FUSION_ANS_ERASE_SYSTEMS.
func (d *driver) eraseSystems(confirm *service.Confirmation) error {
	d.out.say("The installation holds these systems; removing it deletes all of them with their files and settings. " +
		"Nothing is migrated: back up what you need over SSH first / 该安装里有下列系统，卸载会全部删除，" +
		"其中的个人文件和设置不迁移，需要的请先用 SSH 自行备份:")
	d.systems(confirm)
	answer, err := d.ask.Ask("FUSION_ANS_ERASE_SYSTEMS", "Type ERASE to delete these systems / 输入 ERASE 删除这些系统 [no]: ", "no")
	if err != nil {
		return err
	}
	if strings.TrimSpace(answer) != "ERASE" {
		return errDeclined
	}
	return nil
}

// run shows the device and the plan's LINES, takes the confirmation (WORD: yes, or ERASE for a plan that
// erases Android data or a TF card, D3), starts the plan and follows it.
func (d *driver) run(serial string, device probe.Device, record *txn.Record, lines []string, word string) (int, error) {
	d.out.say("Device / 设备: %v (%v), Android slot %v", device.Model, device.Profile, device.Slot)
	d.out.event("info", map[string]any{"key": "device", "value": map[string]any{"model": device.Model,
		"profile": device.Profile, "slot": device.Slot}})
	for _, r := range record.Extensions {
		lines = append(lines, fmt.Sprintf("Extension placed in the image; OpenWrt installs it at first boot / "+
			"放进镜像的扩展包，OpenWrt 首次开机时安装: %v %v", r.ID, r.Version))
	}
	for _, line := range lines {
		d.out.say("  %s", line)
	}
	d.out.event("info", map[string]any{"key": "plan", "value": lines})
	answer, err := d.ask.Ask("FUSION_ANS_CONFIRM", "Type "+word+" to continue / 输入 "+word+" 继续: ", "")
	if err != nil {
		return 0, err
	}
	if strings.TrimSpace(answer) != word {
		return 0, errDeclined
	}
	id := record.ID
	d.following.Store(true)
	if err := d.svc.Run(service.RunRequest{ID: id, Start: true, Confirmed: true}); err != nil {
		d.following.Store(false)
		return 0, err
	}
	return d.follow(id, serial)
}

// operate plans METHOD (part or uninstall) with Android's data kept, confirms it and runs it.
func (d *driver) operate(method string, o options) (int, error) {
	serial, device, err := d.prepare(method, o.serial, o.address, o.allowUnsigned)
	if err != nil {
		return 0, err
	}
	choices := txn.Choices{Method: method}
	if method != "uninstall" {
		if err := d.chooseExtensions(&choices, o); err != nil {
			return 0, err
		}
		size, err := d.size(o)
		if err != nil {
			return 0, err
		}
		choices.SizeGiB = txn.SizeChoice(size)
	}
	planned, err := d.plan(serial, choices)
	if err != nil {
		return 0, err
	}
	if planned.Confirm != nil {
		return 0, refusal(planned.Confirm)
	}
	steps := planned.Record.Plan
	if steps == nil || steps.Wipe || steps.Method != method {
		return 0, refuse("The backend planned to format Android data; not accepted, nothing was written / " +
			"计划会格式化 Android 数据，已拒绝，设备未做改动")
	}
	word := "yes"
	if steps.EraseCard {
		// erasing the TF card is confirmed with ERASE (D3)
		word = "ERASE"
	}
	return d.run(serial, device, planned.Record, summary(method, device, steps), word)
}

// size is the OpenWrt partition's size in GiB for --install and --part alike (D54): --size when given,
// otherwise asked (FUSION_ANS_SIZE_GIB), 4 by default.
func (d *driver) size(o options) (float64, error) {
	if o.sizeGiven {
		return o.size, nil
	}
	answer, err := d.ask.Ask("FUSION_ANS_SIZE_GIB", "OpenWrt partition GiB / 分区大小 [4]: ", "4")
	if err != nil {
		return 0, err
	}
	if answer = strings.TrimSpace(answer); answer == "" {
		answer = "4"
	}
	size, err := strconv.ParseFloat(answer, 64)
	if err != nil || math.IsNaN(size) || math.IsInf(size, 0) || size <= 0 {
		return 0, &questions.Unanswered{Name: "FUSION_ANS_SIZE_GIB", Message: "The size must be a positive number of GiB: " +
			answer + " / 分区大小必须是正数（GiB）"}
	}
	return size, nil
}

// otherMethods are the engine's methods of the "Other" menu's modes (D14: through the transaction engine).
var otherMethods = map[string]string{"tf": "tf", "part": "part", "reinstall-part": "reinstall", "boot-openwrt": "boot"}

// other runs a mode of the "Other" menu: a TF card, an independent internal partition (the size asked
// unless --size was given; Android's data kept unless FUSION_ANS_FORMAT_ANDROID is ERASE, or erased
// when it cannot be kept), a reinstallation of the existing partition, or a temporary boot of the
// installed system.
func (d *driver) other(mode string, o options) (int, error) {
	method := otherMethods[mode]
	serial, device, err := d.prepare(method, o.serial, o.address, o.allowUnsigned)
	if err != nil {
		return 0, err
	}
	choices := txn.Choices{Method: method}
	if method != "boot" {
		if err := d.chooseExtensions(&choices, o); err != nil {
			return 0, err
		}
	}
	if method == "part" {
		size, err := d.size(o)
		if err != nil {
			return 0, err
		}
		choices.SizeGiB = txn.SizeChoice(size)
	}
	if method != "boot" {
		if err := d.settings(&choices); err != nil {
			return 0, err
		}
	}
	planned, err := d.plan(serial, choices)
	if err != nil {
		return 0, err
	}
	if method == "part" && planned.Confirm == nil && planned.Record.Plan != nil && !planned.Record.Plan.Wipe {
		// Android's data can be kept; formatting it instead is an explicit choice
		answer, err := d.ask.Ask("FUSION_ANS_FORMAT_ANDROID", "Format Android userdata instead of preserving it? Type ERASE to format / "+
			"是否改为格式化 Android 数据？输入 ERASE 格式化 [no]: ", "no")
		if err != nil {
			return 0, err
		}
		switch strings.TrimSpace(answer) {
		case "", "no":
		case "ERASE":
			choices.Wipe = true
			if planned, err = d.plan(serial, choices); err != nil {
				return 0, err
			}
		default:
			return 0, &questions.Unanswered{Name: "FUSION_ANS_FORMAT_ANDROID", Message: "Answer no or ERASE / 请回答 no 或 ERASE"}
		}
	}
	if confirm := planned.Confirm; confirm != nil {
		return 0, refuse("The plan needs a confirmation this entry does not give (%v): %s / 计划需要额外确认，未执行",
			confirm.Kind, confirm.Reason)
	}
	steps := planned.Record.Plan
	if steps == nil || steps.Method != method {
		return 0, refuse("The plan differs from the chosen method; nothing was written / 计划与所选方式不符，设备未做改动")
	}
	lines, word := otherSummary(method, device, steps)
	return d.run(serial, device, planned.Record, lines, word)
}

// chooseExtensions imports the --extension files for the selected package and asks which of them the image
// gets (R2's choose_extensions, through the engine: D29). A bundle offers each of its packages that fits
// (D66). FUSION_ANS_EXTENSIONS is their ids separated by commas; empty, the default, installs none. At most
// one of each mutually exclusive group. The chosen package files, and the bundles of the chosen bundle
// packages with their ids, become the plan's choices extensions and extension_ids; a file the engine
// refuses ends the program before anything is written.
func (d *driver) chooseExtensions(choices *txn.Choices, o options) error {
	if len(o.extensions) == 0 {
		return nil
	}
	imported, err := d.svc.ImportExtensions(o.extensions, o.allowUnsignedExtension)
	if err != nil {
		return err
	}
	listed := []any{}
	d.out.say("Extension packages; none is installed unless chosen / 扩展包，默认不安装:")
	for _, i := range imported {
		origin := "signed by / 签名者: " + i.Signer
		if i.Signer == "" {
			origin = "not signed, integrity checked only (" + service.UnsignedExtensionFlag + ") / 未签名，只校验了完整性"
		}
		group := ""
		if i.Ext.Group != "" {
			group = "; one of the group / 互斥组 " + i.Ext.Group
		}
		from := ""
		if i.Member != "" {
			from = "; from the bundle / 来自合集 " + filepath.Base(i.File)
		}
		d.out.say("  %s: %s, %s%s%s", i.Ext.ID, i.Label(), origin, group, from)
		item := map[string]any{"id": i.Ext.ID, "name": i.Ext.Name, "version": i.Ext.Version,
			"group": i.Ext.Group, "bytes": i.Ext.PayloadBytes(), "signer": i.Signer}
		if i.Member != "" {
			item["bundle"] = i.File
		}
		listed = append(listed, item)
	}
	d.out.event("info", map[string]any{"key": "extensions", "value": listed})
	answer, err := d.ask.Ask("FUSION_ANS_EXTENSIONS", "Extensions to install, their ids separated by commas (empty: none) / "+
		"要安装的扩展 id，用逗号分隔（留空不装）: ", "")
	if err != nil {
		return err
	}
	var selected []service.Imported
	for _, id := range strings.Split(answer, ",") {
		if id = strings.TrimSpace(id); id == "" {
			continue
		}
		found := false
		for _, i := range imported {
			if i.Ext.ID == id {
				selected, found = append(selected, i), true
				break
			}
		}
		if !found {
			return &questions.Unanswered{Name: "FUSION_ANS_EXTENSIONS", Message: "No imported extension has the id " + id +
				" / 没有导入 id 为 " + id + " 的扩展"}
		}
	}
	exts := make([]*extension.Extension, len(selected))
	for n, i := range selected {
		exts[n] = i.Ext
	}
	if err := extension.CheckGroups(exts); err != nil {
		return &questions.Unanswered{Name: "FUSION_ANS_EXTENSIONS", Message: err.Error()}
	}
	if len(selected) == 0 {
		d.out.say("No extension selected / 未选择扩展包")
		return nil
	}
	files, ids := []string{}, []string(nil)
	for _, i := range selected {
		d.out.say("Extension selected; OpenWrt installs it at first boot / 已选扩展，OpenWrt 首次开机时安装: %s", i.Label())
		if i.Member != "" {
			ids = append(ids, i.Ext.ID)
		}
		if !contains(files, i.File) {
			files = append(files, i.File)
		}
	}
	choices.Extensions, choices.ExtensionIDs = files, ids
	choices.AllowUnsignedExtensions = o.allowUnsignedExtension
	return nil
}

// settings asks the device settings of an "Other" installation (R2's settings(), D28): the hotspot name
// (empty: Android's hotspot, or a generated one), its password when a name was given, and the APN (empty:
// the SIM's default). The name and the APN become choices; the password goes with the plans only. An answer
// the engine would refuse ends the program before the plan (exit 4).
func (d *driver) settings(choices *txn.Choices) error {
	ssid, err := d.ask.Ask("FUSION_ANS_HOTSPOT_SSID", "Hotspot name / 热点名称 [import Android]: ", "")
	if err != nil {
		return err
	}
	if ssid = strings.TrimSpace(ssid); ssid != "" {
		if !service.ValidSSID(ssid) {
			return &questions.Unanswered{Name: "FUSION_ANS_HOTSPOT_SSID", Message: service.SSIDRule}
		}
		key, err := d.ask.VisibleSecret("FUSION_ANS_HOTSPOT_KEY", "Hotspot key / 热点密码 (visible / 明文输入): ")
		if err != nil {
			return err
		}
		if !service.ValidHotspotKey(key) {
			return &questions.Unanswered{Name: "FUSION_ANS_HOTSPOT_KEY", Message: service.HotspotKeyRule}
		}
		choices.HotspotSSID, d.hotspotKey = ssid, key
	}
	apn, err := d.ask.Ask("FUSION_ANS_APN", "APN [SIM default / SIM 默认]: ", "")
	if err != nil {
		return err
	}
	if apn = strings.TrimSpace(apn); apn != "" {
		if !service.ValidAPN(apn) {
			return &questions.Unanswered{Name: "FUSION_ANS_APN", Message: service.APNRule + ": " + apn}
		}
		choices.APN = apn
	}
	return nil
}

// otherSummary is the plan's lines of an "Other" mode and its confirmation word: ERASE when Android's data
// or the TF card is erased (D3).
func otherSummary(method string, device probe.Device, plan *txn.Plan) ([]string, string) {
	switch method {
	case "tf":
		return []string{fmt.Sprintf("This formats %v; its existing data will be erased / 会清空所选 TF 分区", plan.Target),
			"OpenWrt starts from the TF card through this device's Linux boot slot / OpenWrt 经本机 Linux 启动槽从 TF 卡启动"}, "ERASE"
	case "reinstall":
		return []string{fmt.Sprintf("Reinstall erases only the existing OpenWrt partition %v, including its settings / "+
			"会清空原 OpenWrt 分区及设置", plan.Target), "Android and its data are not changed / Android 及其数据不变"}, "yes"
	case "boot":
		return []string{"Boot the installed OpenWrt once; only misc's boot selection changes / 临时启动已安装的 OpenWrt，仅修改 misc 的启动选择",
			"The default boot stays Android; the device restarts now / 默认启动仍为 Android，设备随即重启"}, "yes"
	}
	lines := []string{fmt.Sprintf("Install OpenWrt into a new %s partition / 新建 OpenWrt 独立分区", size(plan.OpenWrtBytes))}
	switch {
	case plan.Wipe:
		return append(lines, fmt.Sprintf("Userdata will be formatted and Android reset; its partition becomes %s / "+
			"userdata 将格式化，Android 数据全部清空", size(plan.AndroidBytes)),
			"The device restarts several times; keep it powered / 设备会重启几次，请保持供电"), "ERASE"
	case plan.GapStart != nil:
		return append(lines, "Uses unallocated internal storage; Android userdata is preserved / 使用未分配空间，不缩容、不格式化 Android",
			"The selected raw range will be overwritten / 所选空闲区域原始内容将被覆盖"), "yes"
	}
	return summary("part", device, plan), "yes"
}

// resumable reports whether RECORD can be continued: everything but a completed operation and an
// unconfirmed plan (a cancelled or failed one too, as the GUI's retry; fusion_driver refused those).
func resumable(record *txn.Record) bool {
	return record.Status != "completed" && record.Status != "ready"
}

// resume continues an unfinished operation from its record (ID, or the only unfinished one, or the one
// FUSION_ANS_RESUME names). The package is the one the record was planned with.
func (d *driver) resume(id, serial string) (int, error) {
	records := d.svc.Store.List()
	if id == "" {
		var pending []*txn.Record
		for _, r := range records {
			if resumable(r) {
				pending = append(pending, r)
			}
		}
		switch len(pending) {
		case 0:
			return 0, refuse("No unfinished operation in this state folder / 状态目录中没有未完成的操作")
		case 1:
			id = pending[0].ID
		default:
			var ids []string
			for i, r := range pending {
				ids = append(ids, r.ID)
				if d.ask.Interactive() {
					d.out.say("  %d. %v (%v, %v/%v)", i+1, r.ID, r.Choices.Method, r.Status, r.Stage)
				}
			}
			answer, err := d.ask.Ask("FUSION_ANS_RESUME", "Operation to continue / 要继续的操作: ", "")
			if err != nil {
				return 0, err
			}
			answer = strings.TrimSpace(answer)
			if n, err := strconv.Atoi(answer); err == nil && n >= 1 && n <= len(ids) {
				answer = ids[n-1]
			}
			if !has(ids, answer) {
				return 0, &questions.Unanswered{Name: "FUSION_ANS_RESUME", Message: "Not an unfinished operation: " + answer +
					" / 不是未完成的操作"}
			}
			id = answer
		}
	}
	var record *txn.Record
	for _, r := range records {
		if r.ID == id {
			record = r
		}
	}
	if record == nil {
		return 0, refuse("No record %s in this state folder / 状态目录中没有这条记录", id)
	}
	if !resumable(record) {
		return 0, refuse("Record %s is %v; nothing to continue / 该记录无需继续", id, record.Status)
	}
	if problem := record.Error; record.Status == "failed" && problem["retryable"] == false {
		return 0, refuse("Record %s failed in a way that cannot be retried: %v. Keep its backups and export it for "+
			"recovery / 该记录的失败不能重试，请保留备份并导出恢复", id, problem["message"])
	}
	d.out.say("Continuing / 继续: %s (%v, %v/%v)", id, record.Choices.Method, record.Status, record.Stage)
	d.following.Store(true)
	if err := d.svc.Run(service.RunRequest{ID: id, Path: record.Package.Path, Serial: serial}); err != nil {
		d.following.Store(false)
		return 0, err
	}
	return d.follow(id, serial)
}

// follow shows the transaction ID until it ends: a line per stage, the OpenWrt verification and restart
// questions while OpenWrt is awaited, wireless ADB reconnected while the device restarts. Ctrl-C asks
// for cancellation at the next safe point; a second one only says the operation is still running.
func (d *driver) follow(id, serial string) (int, error) {
	var status, stage, verificationError any
	var lastConnect time.Time
	rebootOffered, cancelling := false, false
	pause := func(err error) int {
		// an answer is missing after writing began: the engine stops at its next safe point (as when the
		// protocol's input ends) and the operation stays resumable (exit 3)
		d.out.say("Fusion installer: %s", err.Error())
		d.svc.Stop()
		d.out.say("Stopped at a safe point; continue with --resume %s / 已在安全点停止，可用 --resume 继续", id)
		return d.out.done("paused", exitPaused, err.Error(), map[string]any{"transaction": id})
	}
	tick := time.NewTicker(5 * time.Second)
	defer tick.Stop()
	for {
		select {
		case <-d.events.ready:
		case <-tick.C:
		case <-d.interrupt:
			if !cancelling {
				cancelling = true
				requested, _, err := d.svc.Cancel()
				if err != nil {
					return 0, err
				}
				if requested {
					d.out.say("Cancellation requested; the operation stops at its next safe point. Keep the device " +
						"powered / 已请求取消，将在下一个安全点停止，请保持供电")
				} else {
					d.out.say("Nothing to cancel right now / 当前没有可取消的步骤")
				}
			} else {
				d.out.say("The operation is still running; closing now can leave the device half done / " +
					"操作仍在进行，现在退出可能让设备处于未完成状态")
				d.out.event("notice", map[string]any{"level": "warning", "code": "still_running",
					"message": "The operation is still running"})
			}
		}
		for _, m := range d.events.take() {
			switch m.kind {
			case "transfer", "notice":
				d.out.event(m.kind, m.data)
				continue
			case "log":
				// the debug lines stay in the record's debug.ndjson
				if m.data["level"] != "debug" {
					d.out.event(m.kind, m.data)
				}
				continue
			case "transaction":
			default:
				continue
			}
			data := m.data
			if data["id"] != id {
				continue
			}
			d.out.event("transaction", map[string]any{"data": data})
			if data["status"] != status || data["stage"] != stage {
				status, stage = data["status"], data["stage"]
				title := stageTitles[stringOf(stage)]
				if title == "" {
					title = stringOf(stage)
				}
				d.out.say("[%s] %s (%v)", d.now().Format("15:04:05"), title, status)
				d.out.event("step", map[string]any{"id": stage, "title": title})
			}
			if has(terminal, status) {
				// the worker writes the final stage's log line after this event: the program ends only once
				// it has finished
				d.svc.Wait()
				return d.finish(data), nil
			}
			details := mapOf(data["details"])
			if !has(waiting, status) || stage != "openwrt_boot" || cancelling {
				continue
			}
			if problem := details["verification_error"]; problem != nil && problem != verificationError {
				verificationError = problem
				d.out.say("OpenWrt verification: %v / OpenWrt 校验未通过", problem)
				password, err := d.ask.Secret("FUSION_ANS_SSH_PASSWORD", "OpenWrt root password (empty if none) / OpenWrt root 密码（没有就直接回车）: ")
				if err != nil {
					return pause(err), nil
				}
				host := stringOf(details["host"])
				if host == "" {
					host = "192.168.77.1"
				}
				if err := d.svc.VerifyOpenWrt(id, host, password); err != nil {
					return 0, err
				}
			} else if details["reboot_manually"] == true && !rebootOffered {
				rebootOffered = true
				answer, err := d.ask.Ask("FUSION_ANS_REBOOT", "OpenWrt is installed. Type yes to restart the device into it now, or "+
					"restart it yourself / 已安装完成。输入 yes 立即重启进入 OpenWrt，或自行重启设备: ", "no")
				if err != nil {
					return pause(err), nil
				}
				if strings.TrimSpace(answer) == "yes" {
					if err := d.svc.RebootDevice(id); err != nil {
						return 0, err
					}
				}
			}
		}
		if d.svc.CanClose() {
			// the engine's worker ended without a final state of this transaction
			for _, m := range d.events.take() {
				if m.kind == "transaction" && m.data["id"] == id && has(terminal, m.data["status"]) {
					return d.finish(m.data), nil
				}
			}
			return 0, refuse("The operation stopped; run again with --resume %s / 操作已停止，请用 --resume 继续", id)
		}
		if status == "waiting_device" && strings.Contains(serial, ":") && d.now().Sub(lastConnect) > reconnectEvery {
			lastConnect = d.now()
			d.svc.ConnectADB(serial)
		}
	}
}

// finish reports the transaction's end and returns the exit code: 0 completed, 3 cancelled (resumable,
// D1), 1 failed.
func (d *driver) finish(data map[string]any) int {
	id := data["id"]
	switch data["status"] {
	case "completed":
		result := mapOf(data["result"])
		d.out.say("Completed / 完成")
		if url := stringOf(result["url"]); url != "" {
			d.out.say("OpenWrt: %s", url)
		}
		hotspot := mapOf(result["hotspot"])
		if ssid := stringOf(hotspot["ssid"]); ssid != "" {
			source := fmt.Sprintf("password / 密码: %v", hotspot["password"])
			switch hotspot["source"] {
			case "android":
				source = "same password as Android / 密码与 Android 相同"
			case "user":
				source = "the name and password you entered / 您输入的名称和密码"
			}
			d.out.say("Hotspot / 热点: %s (%s)", ssid, source)
		}
		if backup := stringOf(result["backup_directory"]); backup != "" {
			d.out.say("Backups / 备份: %s", backup)
		}
		// the first half of a migration (INSTALLER-MIGRATION 7.4, G9c-2): a new installation follows
		switch stringOf(mapOf(mapOf(data["uninstall"])["installation_evidence"])["source"]) {
		case "upstream", "third-party":
			d.out.say("The old system is removed. Install Fusion now: fusion-install --install (or Install in the menu); " +
				"none of its settings are imported / 旧系统已卸载。现在可以安装 Fusion：运行 fusion-install --install（或菜单里的“安装”），" +
				"旧系统的设置不会导入")
		}
		return d.out.done("completed", exitCompleted, "", map[string]any{"transaction": id, "result": result})
	}
	message := ""
	if e, ok := data["error"].(map[string]any); ok {
		message = stringOf(e["message"])
	} else if data["error"] != nil {
		message = fmt.Sprint(data["error"])
	}
	d.out.say("%v: %s", data["status"], message)
	if data["status"] == "cancelled" {
		d.out.say("Stopped at a safe point; continue with --resume %v / 已在安全点停止，可用 --resume 继续", id)
		return d.out.done("paused", exitPaused, message, map[string]any{"transaction": id})
	}
	d.out.say("Records and backups stay in the state folder; retry with --resume %v after fixing the cause / 记录和备份保留在状态目录中", id)
	return d.out.done("failed", exitFailed, message, map[string]any{"transaction": id})
}

// drive runs an operation of the engine in this process: --install, --uninstall, --resume or a mode of the
// "Other" menu. Ctrl-C before the operation starts ends the
// program at once (130, nothing written); once it runs, it asks for cancellation at the next safe point.
func drive(mode string, svc *service.Service, s session, o options) int {
	d := newDriver(svc, s.out, s.ask)
	interrupts := make(chan os.Signal, 2)
	signal.Notify(interrupts, os.Interrupt)
	done := make(chan struct{})
	defer func() {
		signal.Stop(interrupts)
		close(done)
	}()
	go func() {
		for {
			select {
			case <-done:
				return
			case <-interrupts:
				if !d.following.Load() {
					s.out.say("%s", errDeclined.Error())
					exit(s.out.done("declined", exitDeclined, "interrupted before anything was written", nil))
					return
				}
				select {
				case d.interrupt <- struct{}{}:
				default:
				}
			}
		}
	}()
	s.out.say("Records and backups / 记录和备份: %s", svc.Store.Base)
	var code int
	var err error
	switch mode {
	case "install":
		code, err = d.operate("part", o)
	case "uninstall":
		code, err = d.operate("uninstall", o)
	case "resume":
		code, err = d.resume(o.resume, o.serial)
	default:
		code, err = d.other(mode, o)
	}
	return outcome(s.out, code, err)
}

// outcome turns the end of a driver run into the exit code and the done event.
func outcome(out *output, code int, err error) int {
	switch {
	case err == nil:
		return code
	case errors.Is(err, errDeclined):
		out.say("%s", err.Error())
		return out.done("declined", exitDeclined, err.Error(), nil)
	case questions.IsUnanswered(err):
		out.say("Fusion installer: %s", err.Error())
		return out.done("unanswered", exitUnanswered, err.Error(), nil)
	}
	var refused *driverError
	if errors.As(err, &refused) {
		out.say("Fusion installer: %s", err.Error())
		return out.done("failed", exitFailed, err.Error(), nil)
	}
	out.say("Fusion installer: %s", err.Error())
	return out.done("failed", exitFailed, err.Error(), map[string]any{"error_code": fault.Of(err).String()})
}
