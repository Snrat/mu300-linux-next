package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/questions"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
)

// The console front end of the engine for the main menu's two paths (tools/fusion_driver.py): an internal
// installation or an OpenWrt removal, Android's data kept. The reviewed plan is shown and started only
// after a typed "yes"; the transaction is then followed, wireless ADB reconnected while the device
// restarts. A plan that formats Android data is never accepted here. The engine runs in this process.

var (
	terminal = []string{"completed", "failed", "cancelled"}
	finished = append(append([]string{}, terminal...), "ready")
	waiting  = []string{"waiting_device", "waiting_user"}
)

const reconnectEvery = 20 * time.Second

// stageTitles are the driver's stage lines; other stages show their name.
var stageTitles = map[string]string{
	"backup":            "Backing up partitions / 备份分区",
	"online_shrink":     "Shrinking Android data while Android runs / Android 运行中在线缩小数据分区",
	"root_ready":        "Checking the reclaimed space / 检查腾出的空间",
	"prepare":           "Preparing the installation / 准备安装",
	"transfer_install":  "Writing and verifying OpenWrt / 写入并校验 OpenWrt",
	"openwrt_boot":      "Waiting for OpenWrt to start / 等待 OpenWrt 启动",
	"verify_capacity":   "Verifying OpenWrt / 校验 OpenWrt",
	"uninstall_prepare": "Preparing the removal / 准备卸载",
	"uninstall_offline": "Device restarts for the offline removal / 设备重启进行离线卸载",
	"android_boot":      "Waiting for Android to start / 等待 Android 启动",
	"verify_android":    "Verifying Android / 校验 Android",
	"complete":          "Done / 完成",
}

// driverError is a refusal of the driver (exit 1); nothing was written unless it says so.
type driverError struct{ message string }

func (e *driverError) Error() string { return e.message }

func refuse(format string, args ...any) error { return &driverError{fmt.Sprintf(format, args...)} }

// declined is a confirmation the user did not give (exit 130); nothing was written.
var errDeclined = errors.New("Cancelled; nothing was written / 已取消，设备未做改动")

// message is one event of the engine: its kind and its data as plain JSON values.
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
	plain, err := plainJSON(data)
	fields, _ := plain.(map[string]any)
	if err != nil || fields == nil {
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

// plainJSON is V as the protocol carries it: decoded JSON with numbers as json.Number.
func plainJSON(v any) (any, error) {
	data, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var out any
	err = d.Decode(&out)
	return out, err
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

func anyList(v any) []any { list, _ := v.([]any); return list }

// size is the driver's size(): bytes as GiB with two decimals, ? for anything else.
func size(v any) string {
	n, ok := v.(json.Number)
	if !ok {
		return "?"
	}
	i, err := strconv.ParseInt(string(n), 10, 64)
	if err != nil {
		return "?"
	}
	return fmt.Sprintf("%.2f GiB", float64(i)/(1<<30))
}

// driver runs one operation of the engine in this process for the console.
type driver struct {
	svc       *service.Service
	out       *output
	ask       *questions.Asker
	events    *queue
	interrupt chan struct{} // Ctrl-C while an operation runs
	following atomic.Bool   // the operation has been started: Ctrl-C no longer ends the program
	now       func() time.Time
	// hotspotKey is the password of the hotspot the user named, sent with every plan request (never a
	// choice: the engine keeps it among the record's secrets, D28)
	hotspotKey string
}

func newDriver(svc *service.Service, out *output, ask *questions.Asker) *driver {
	d := &driver{svc: svc, out: out, ask: ask, events: newQueue(), interrupt: make(chan struct{}, 4), now: time.Now}
	svc.Events = d.events.push
	return d
}

// request is one protocol request answered by the engine in process; the result as plain JSON values.
func (d *driver) request(command string, params map[string]any) (any, error) {
	if params == nil {
		params = map[string]any{}
	}
	body, err := json.Marshal(map[string]any{"protocol": 1, "command": command, "params": params})
	if err != nil {
		return nil, err
	}
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.UseNumber()
	var request map[string]any
	if err := dec.Decode(&request); err != nil {
		return nil, err
	}
	result, err := d.svc.Dispatch(request)
	if err != nil {
		return nil, err
	}
	return plainJSON(result)
}

func (d *driver) unfinished() ([]map[string]any, error) {
	result, err := d.request("hello", nil)
	if err != nil {
		return nil, err
	}
	var pending []map[string]any
	records, _ := mapOf(result)["transactions"].([]any)
	for _, item := range records {
		record := mapOf(item)
		if !has(finished, record["status"]) {
			pending = append(pending, record)
		}
	}
	return pending, nil
}

// chooseDevice is choose_device; with several devices the user selects one (D2, FUSION_ANS_DEVICE: a
// serial, or the number shown).
func (d *driver) chooseDevice(serial, address string) (string, error) {
	var listed any
	var err error
	if address != "" {
		var result any
		if result, err = d.request("adb_connect", map[string]any{"address": address}); err == nil {
			listed = mapOf(result)["devices"]
		}
	} else {
		listed, err = d.request("devices", nil)
	}
	if err != nil {
		return "", err
	}
	items, _ := listed.([]any)
	var ready []string
	for _, item := range items {
		device := mapOf(item)
		if device["state"] == "device" {
			ready = append(ready, stringOf(device["serial"]))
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
func summary(method string, device, plan map[string]any) []string {
	before := device["userdata_bytes"]
	if method == "uninstall" {
		previous, ok := plan["previous_android_bytes"]
		if !ok {
			previous = before
		}
		return []string{
			fmt.Sprintf("Remove OpenWrt partition %v (%s) / 删除 OpenWrt 分区", plan["target"], size(plan["openwrt_bytes"])),
			fmt.Sprintf("Android data is kept; its partition grows %s -> %s / 保留 Android 数据，数据分区扩回",
				size(previous), size(plan["android_bytes"])),
			"The device restarts several times; keep it powered / 设备会重启几次，请保持供电"}
	}
	lines := []string{fmt.Sprintf("Install OpenWrt into a new %s partition / 新建 OpenWrt 独立分区", size(plan["openwrt_bytes"]))}
	if plan["shrink_strategy"] == "online-f2fs" {
		lines = append(lines, fmt.Sprintf("Android data is kept; Android shrinks its data partition %s -> %s while it runs / "+
			"保留 Android 数据，在线缩小数据分区", size(before), size(plan["android_bytes"])))
	} else {
		lines = append(lines, fmt.Sprintf("Android data is kept; its partition stays %s / 保留 Android 数据", size(before)))
	}
	return append(lines, "Android restarts once, then you restart the device into OpenWrt / Android 会重启一次，之后重启进入 OpenWrt")
}

// refusal says why a plan that needs another confirmation is not carried out here.
func refusal(plan map[string]any) error {
	kind, reason := plan["confirmation_required"], stringOf(plan["reason"])
	if kind == "format_android" {
		return refuse("Keeping Android data is not possible on this device, and this entry never formats it. "+
			"Nothing was written. Reason: %s / 此设备无法保留 Android 数据，本入口不会格式化，"+
			"设备未做改动。如需格式化，请在“其他”菜单里使用命令行安装器的显式选项。", reason)
	}
	return refuse("The plan needs a confirmation this entry does not give (%v): %s / 计划需要额外确认，未执行", kind, reason)
}

// prepare is what every new operation does first: no unfinished operation, the device, the package for
// it and the probe for METHOD, which must find Android ready. Returns the serial and the probe.
func (d *driver) prepare(method, serial, address string, allowUnsigned bool) (string, map[string]any, error) {
	pending, err := d.unfinished()
	if err != nil {
		return "", nil, err
	}
	if len(pending) > 0 {
		var ids []string
		for _, r := range pending {
			ids = append(ids, fmt.Sprintf("%v (%v, %v/%v)", r["id"], mapOf(r["choices"])["method"], r["status"], r["stage"]))
		}
		return "", nil, refuse("An earlier operation is not finished: %s. Continue it with --resume ID / 有未完成的操作，请用 --resume 继续",
			strings.Join(ids, ", "))
	}
	if serial, err = d.chooseDevice(serial, address); err != nil {
		return "", nil, err
	}
	result, err := d.request("package", map[string]any{"path": d.svc.PackageRoot, "serial": serial, "allow_unsigned": allowUnsigned})
	if err != nil {
		return "", nil, err
	}
	if signer := stringOf(mapOf(result)["signer"]); signer != "" {
		d.out.say("Signed by %s / 签名者：%s", signer, signer)
		d.out.event("info", map[string]any{"key": "signer", "value": signer})
	} else {
		d.out.say("WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证")
		d.out.event("info", map[string]any{"key": "signer", "value": nil})
	}
	probed, err := d.request("probe", map[string]any{"serial": serial, "method": method})
	if err != nil {
		return "", nil, err
	}
	device := mapOf(probed)
	if device["readiness"] != "ready" {
		return "", nil, refuse("Android is not ready (%v): finish setup, allow USB debugging and grant root, then run again / "+
			"Android 尚未就绪：请完成初始化、授权调试并授予 root 后重试", device["readiness"])
	}
	return serial, device, nil
}

// plan plans CHOICES for SERIAL. A model that differs from the package's is an explicit decision bound
// to this device (D18): FUSION_ANS_MODEL_MISMATCH, then the same plan with its token.
func (d *driver) plan(serial string, choices map[string]any) (map[string]any, error) {
	params := map[string]any{"serial": serial, "choices": choices}
	if d.hotspotKey != "" {
		params["hotspot_key"] = d.hotspotKey
	}
	planned, err := d.request("plan", params)
	if err != nil {
		return nil, err
	}
	plan := mapOf(planned)
	if plan["confirmation_required"] != "model_mismatch" {
		return plan, nil
	}
	d.out.say("WARNING: the device's model differs from this package: %v / 警告：设备型号与安装包不符", plan["warning"])
	answer, err := d.ask.Ask("FUSION_ANS_MODEL_MISMATCH", "Type yes to install this package anyway / 输入 yes 仍然安装 [no]: ", "no")
	if err != nil {
		return nil, err
	}
	if strings.TrimSpace(answer) != "yes" {
		return nil, errDeclined
	}
	params["model_confirmation"], params["model_token"] = "yes", plan["model_token"]
	if planned, err = d.request("plan", params); err != nil {
		return nil, err
	}
	return mapOf(planned), nil
}

// run shows the device and the plan's LINES, takes the confirmation (WORD: yes, or ERASE for a plan that
// erases Android data or a TF card, D3), starts the plan and follows it.
func (d *driver) run(serial string, device, plan map[string]any, lines []string, word string) (int, error) {
	d.out.say("Device / 设备: %v (%v), Android slot %v", device["model"], device["profile"], device["slot"])
	d.out.event("info", map[string]any{"key": "device", "value": map[string]any{"model": device["model"],
		"profile": device["profile"], "slot": device["slot"]}})
	for _, item := range anyList(plan["extensions"]) {
		r := mapOf(item)
		lines = append(lines, fmt.Sprintf("Extension placed in the image; OpenWrt installs it at first boot / "+
			"放进镜像的扩展包，OpenWrt 首次开机时安装: %v %v", r["id"], r["version"]))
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
	id := stringOf(plan["id"])
	d.following.Store(true)
	if _, err := d.request("start", map[string]any{"transaction": id, "confirmed": true}); err != nil {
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
	choices := map[string]any{"method": method}
	if method != "uninstall" {
		if err := d.chooseExtensions(choices, o); err != nil {
			return 0, err
		}
		choices["size_gib"] = o.size
	}
	plan, err := d.plan(serial, choices)
	if err != nil {
		return 0, err
	}
	if plan["confirmation_required"] != nil {
		return 0, refusal(plan)
	}
	steps := mapOf(plan["plan"])
	if steps["wipe"] != false || steps["method"] != method {
		return 0, refuse("The backend planned to format Android data; not accepted, nothing was written / " +
			"计划会格式化 Android 数据，已拒绝，设备未做改动")
	}
	return d.run(serial, device, plan, summary(method, device, steps), "yes")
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
	choices := map[string]any{"method": method}
	if method != "boot" {
		if err := d.chooseExtensions(choices, o); err != nil {
			return 0, err
		}
	}
	if method == "part" {
		size := o.size
		if !o.sizeGiven {
			answer, err := d.ask.Ask("FUSION_ANS_SIZE_GIB", "OpenWrt partition GiB / 分区大小 [4]: ", "4")
			if err != nil {
				return 0, err
			}
			if answer = strings.TrimSpace(answer); answer == "" {
				answer = "4"
			}
			if size, err = strconv.ParseFloat(answer, 64); err != nil || math.IsNaN(size) || math.IsInf(size, 0) || size <= 0 {
				return 0, &questions.Unanswered{Name: "FUSION_ANS_SIZE_GIB", Message: "The size must be a positive number of GiB: " +
					answer + " / 分区大小必须是正数（GiB）"}
			}
		}
		choices["size_gib"] = size
	}
	if method != "boot" {
		if err := d.settings(choices); err != nil {
			return 0, err
		}
	}
	plan, err := d.plan(serial, choices)
	if err != nil {
		return 0, err
	}
	steps := mapOf(plan["plan"])
	if method == "part" && steps["wipe"] == false {
		// Android's data can be kept; formatting it instead is an explicit choice
		answer, err := d.ask.Ask("FUSION_ANS_FORMAT_ANDROID", "Format Android userdata instead of preserving it? Type ERASE to format / "+
			"是否改为格式化 Android 数据？输入 ERASE 格式化 [no]: ", "no")
		if err != nil {
			return 0, err
		}
		switch strings.TrimSpace(answer) {
		case "", "no":
		case "ERASE":
			choices["wipe"] = true
			if plan, err = d.plan(serial, choices); err != nil {
				return 0, err
			}
			steps = mapOf(plan["plan"])
		default:
			return 0, &questions.Unanswered{Name: "FUSION_ANS_FORMAT_ANDROID", Message: "Answer no or ERASE / 请回答 no 或 ERASE"}
		}
	}
	if plan["confirmation_required"] != nil {
		return 0, refuse("The plan needs a confirmation this entry does not give (%v): %s / 计划需要额外确认，未执行",
			plan["confirmation_required"], stringOf(plan["reason"]))
	}
	if steps["method"] != method {
		return 0, refuse("The plan differs from the chosen method; nothing was written / 计划与所选方式不符，设备未做改动")
	}
	lines, word := otherSummary(method, device, steps)
	return d.run(serial, device, plan, lines, word)
}

// chooseExtensions imports the --extension files for the selected package and asks which of them the image
// gets (R2's choose_extensions, through the engine: D29). FUSION_ANS_EXTENSIONS is their ids separated by
// commas; empty, the default, installs none. At most one of each mutually exclusive group. The chosen files
// become the plan's choice extensions; a file the engine refuses ends the program before anything is written.
func (d *driver) chooseExtensions(choices map[string]any, o options) error {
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
		d.out.say("  %s: %s, %s%s", i.Ext.ID, i.Label(), origin, group)
		listed = append(listed, map[string]any{"id": i.Ext.ID, "name": i.Ext.Name, "version": i.Ext.Version,
			"group": i.Ext.Group, "bytes": i.Ext.PayloadBytes(), "signer": i.Signer})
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
	files := []any{}
	for _, i := range selected {
		d.out.say("Extension selected; OpenWrt installs it at first boot / 已选扩展，OpenWrt 首次开机时安装: %s", i.Label())
		files = append(files, i.Ext.Path)
	}
	choices["extensions"] = files
	if o.allowUnsignedExtension {
		choices["allow_unsigned_extensions"] = true
	}
	return nil
}

// settings asks the device settings of an "Other" installation (R2's settings(), D28): the hotspot name
// (empty: Android's hotspot, or a generated one), its password when a name was given, and the APN (empty:
// the SIM's default). The name and the APN become choices; the password goes with the plan requests only.
// An answer the engine would refuse ends the program before the plan (exit 4).
func (d *driver) settings(choices map[string]any) error {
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
		choices["hotspot_ssid"], d.hotspotKey = ssid, key
	}
	apn, err := d.ask.Ask("FUSION_ANS_APN", "APN [SIM default / SIM 默认]: ", "")
	if err != nil {
		return err
	}
	if apn = strings.TrimSpace(apn); apn != "" {
		if !service.ValidAPN(apn) {
			return &questions.Unanswered{Name: "FUSION_ANS_APN", Message: service.APNRule + ": " + apn}
		}
		choices["apn"] = apn
	}
	return nil
}

// otherSummary is the plan's lines of an "Other" mode and its confirmation word: ERASE when Android's data
// or the TF card is erased (D3).
func otherSummary(method string, device, plan map[string]any) ([]string, string) {
	switch method {
	case "tf":
		return []string{fmt.Sprintf("This formats %v; its existing data will be erased / 会清空所选 TF 分区", plan["target"]),
			"OpenWrt starts from the TF card through this device's Linux boot slot / OpenWrt 经本机 Linux 启动槽从 TF 卡启动"}, "ERASE"
	case "reinstall":
		return []string{fmt.Sprintf("Reinstall erases only the existing OpenWrt partition %v, including its settings / "+
			"会清空原 OpenWrt 分区及设置", plan["target"]), "Android and its data are not changed / Android 及其数据不变"}, "yes"
	case "boot":
		return []string{"Boot the installed OpenWrt once; only misc's boot selection changes / 临时启动已安装的 OpenWrt，仅修改 misc 的启动选择",
			"The default boot stays Android; the device restarts now / 默认启动仍为 Android，设备随即重启"}, "yes"
	}
	lines := []string{fmt.Sprintf("Install OpenWrt into a new %s partition / 新建 OpenWrt 独立分区", size(plan["openwrt_bytes"]))}
	switch {
	case plan["wipe"] == true:
		return append(lines, fmt.Sprintf("Userdata will be formatted and Android reset; its partition becomes %s / "+
			"userdata 将格式化，Android 数据全部清空", size(plan["android_bytes"])),
			"The device restarts several times; keep it powered / 设备会重启几次，请保持供电"), "ERASE"
	case plan["gap_start"] != nil:
		return append(lines, "Uses unallocated internal storage; Android userdata is preserved / 使用未分配空间，不缩容、不格式化 Android",
			"The selected raw range will be overwritten / 所选空闲区域原始内容将被覆盖"), "yes"
	}
	return summary("part", device, plan), "yes"
}

// resumable reports whether RECORD can be continued: everything but a completed operation and an
// unconfirmed plan (a cancelled or failed one too, as the GUI's retry; fusion_driver refused those).
func resumable(record map[string]any) bool {
	return record["status"] != "completed" && record["status"] != "ready"
}

// resume continues an unfinished operation from its record (ID, or the only unfinished one, or the one
// FUSION_ANS_RESUME names). The package is the one the record was planned with.
func (d *driver) resume(id, serial string) (int, error) {
	listed, err := d.request("list", nil)
	if err != nil {
		return 0, err
	}
	records, _ := listed.([]any)
	if id == "" {
		var pending []map[string]any
		for _, item := range records {
			if r := mapOf(item); resumable(r) {
				pending = append(pending, r)
			}
		}
		switch len(pending) {
		case 0:
			return 0, refuse("No unfinished operation in this state folder / 状态目录中没有未完成的操作")
		case 1:
			id = stringOf(pending[0]["id"])
		default:
			var ids []string
			for i, r := range pending {
				ids = append(ids, stringOf(r["id"]))
				if d.ask.Interactive() {
					d.out.say("  %d. %v (%v, %v/%v)", i+1, r["id"], mapOf(r["choices"])["method"], r["status"], r["stage"])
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
	var record map[string]any
	for _, item := range records {
		if r := mapOf(item); r["id"] == id {
			record = r
		}
	}
	if record == nil {
		return 0, refuse("No record %s in this state folder / 状态目录中没有这条记录", id)
	}
	if !resumable(record) {
		return 0, refuse("Record %s is %v; nothing to continue / 该记录无需继续", id, record["status"])
	}
	if problem := mapOf(record["error"]); record["status"] == "failed" && problem["retryable"] == false {
		return 0, refuse("Record %s failed in a way that cannot be retried: %v. Keep its backups and export it for "+
			"recovery / 该记录的失败不能重试，请保留备份并导出恢复", id, problem["message"])
	}
	params := map[string]any{"transaction": id, "path": mapOf(record["package"])["path"]}
	if serial != "" {
		params["serial"] = serial
	}
	d.out.say("Continuing / 继续: %s (%v, %v/%v)", id, mapOf(record["choices"])["method"], record["status"], record["stage"])
	d.following.Store(true)
	if _, err := d.request("resume", params); err != nil {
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
				result, err := d.request("cancel", nil)
				if err != nil {
					return 0, err
				}
				if mapOf(result)["accepted"] == true {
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
				host := details["host"]
				if host == nil || host == "" {
					host = "192.168.77.1"
				}
				if _, err := d.request("verify_openwrt", map[string]any{"transaction": id, "host": host, "password": password}); err != nil {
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
					if _, err := d.request("reboot_device", map[string]any{"transaction": id}); err != nil {
						return 0, err
					}
				}
			}
		}
		if closable, err := d.request("can_close", nil); err == nil && closable == true {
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
			d.request("adb_connect", map[string]any{"address": serial})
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
