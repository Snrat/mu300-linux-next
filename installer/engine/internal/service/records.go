package service

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/lock"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// The record commands of the graphical frontend (service.py: records, delete_record, diagnostics,
// export, import, adb_connect, adb_disconnect) and the erase-data fallback after a refused online
// shrink (online_shrink.fallback_plan).

// lockDevices holds DeviceLock for each identity in sorted order, as Python's ExitStack does; release
// frees them.
func (s *Service) lockDevices(identities ...string) (release func(), err error) {
	set := map[string]bool{}
	for _, v := range identities {
		if v != "" {
			set[v] = true
		}
	}
	ordered := make([]string, 0, len(set))
	for v := range set {
		ordered = append(ordered, v)
	}
	sort.Strings(ordered)
	var held []*lock.Lock
	release = func() {
		for i := len(held) - 1; i >= 0; i-- {
			held[i].Release()
		}
	}
	for _, identity := range ordered {
		l, err := lock.Acquire(s.lockDirectory(), identity)
		if err != nil {
			release()
			return nil, err
		}
		held = append(held, l)
	}
	return release, nil
}

// recordRunning reports whether the worker is carrying out record ID.
func (s *Service) recordRunning(id string) bool {
	e := &s.run
	return e.alive() && e.ctx != nil && e.ctx.Record["id"] == id
}

// recordDirectory is service.record_directory: the record's own folder in this store, never a link.
func (s *Service) recordDirectory(id string) (string, error) {
	directory, err := s.Store.Directory(id)
	if err != nil {
		return "", err
	}
	missing := fault.New(fault.Invalid, "Installation record is missing or outside its workspace / 安装记录不存在或不在本机记录目录中")
	info, err := os.Lstat(directory)
	if err != nil || info.Mode()&fs.ModeSymlink != 0 || !info.IsDir() {
		return "", missing
	}
	owner := resolveLoose(filepath.Join(s.Store.Base, "transactions"))
	if filepath.Dir(resolveLoose(directory)) != owner {
		return "", missing
	}
	return directory, nil
}

// resolveLoose is Path.resolve() without strict: the links of the existing part of PATH resolved, the
// rest appended.
func resolveLoose(path string) string {
	abs, err := filepath.Abs(path)
	if err != nil {
		return path
	}
	rest := []string{}
	for current := abs; ; {
		if real, err := filepath.EvalSymlinks(current); err == nil {
			for i := len(rest) - 1; i >= 0; i-- {
				real = filepath.Join(real, rest[i])
			}
			return real
		}
		parent := filepath.Dir(current)
		if parent == current {
			return abs
		}
		rest = append(rest, filepath.Base(current))
		current = parent
	}
}

// within reports whether PATH is ROOT or inside it (Path.is_relative_to).
func within(path, root string) bool {
	rel, err := filepath.Rel(root, path)
	return err == nil && rel != ".." && !strings.HasPrefix(rel, ".."+string(filepath.Separator)) && !filepath.IsAbs(rel)
}

func transactionID(params map[string]any) (string, error) {
	value, present := params["transaction"]
	if !present {
		return "", fault.MissingKey("transaction")
	}
	id, _ := value.(string)
	return id, nil
}

// records lists every record with the size and number of its files.
func (s *Service) records() (any, error) {
	entries := []any{}
	for _, r := range s.Store.List() {
		id, _ := r["id"].(string)
		directory, err := s.Store.Directory(id)
		if err != nil {
			return nil, err
		}
		var total, count int64
		filepath.WalkDir(directory, func(path string, d fs.DirEntry, err error) error {
			if err != nil || d.IsDir() || d.Type()&fs.ModeSymlink != 0 {
				return nil
			}
			if info, err := d.Info(); err == nil && info.Mode().IsRegular() {
				total += info.Size()
				count++
			}
			return nil
		})
		entries = append(entries, omap.Of("record", txn.Public(r), "bytes", total, "files", count,
			"running", s.recordRunning(id)))
	}
	return entries, nil
}

// deleteRecord removes a record and its local backups after an explicit confirmation; an unfinished
// expansion keeps the record its recovery needs.
func (s *Service) deleteRecord(params map[string]any) (any, error) {
	if params["confirmed"] != true {
		return nil, fault.New(fault.Invalid, "Confirm deletion of the record and its local backups / 请确认删除记录及本地备份")
	}
	id, err := transactionID(params)
	if err != nil {
		return nil, err
	}
	directory, err := s.recordDirectory(id)
	if err != nil {
		return nil, err
	}
	r, err := s.Store.Load(id)
	if err != nil {
		return nil, err
	}
	if s.recordRunning(id) {
		return nil, fault.New(fault.Invalid, "This installation record is in use / 此安装记录正在使用，不能删除")
	}
	effects := mapOf(r["effects"])
	if mapOf(r["choices"])["method"] == "expand" && r["status"] != "completed" &&
		(plan.Truthy(effects["expand-gpt"]) || plan.Truthy(effects["expand-android-growth-arm"]) || plan.Truthy(effects["expand-reset"])) {
		return nil, fault.New(fault.Recovery, "Finish expansion before deleting its recovery record / 请先完成扩容，再删除所需的恢复记录与备份")
	}
	device := mapOf(r["device"])
	serial, _ := device["serial"].(string)
	cid, _ := device["cid"].(string)
	release, err := s.lockDevices(serial, cid)
	if err != nil {
		return nil, err
	}
	defer release()
	if err := os.RemoveAll(directory); err != nil {
		return nil, err
	}
	if e := &s.run; e.ctx != nil && e.ctx.Record["id"] == id {
		e.ctx = nil
	}
	return map[string]any{"deleted": id}, nil
}

// indented is json.dumps(VALUE, ensure_ascii=False, indent=2), keys in the order Go holds them.
func indented(value any) (string, error) {
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	e.SetIndent("", "  ")
	if err := e.Encode(value); err != nil {
		return "", err
	}
	return strings.TrimSuffix(b.String(), "\n"), nil
}

// decodeReplace is bytes.decode('utf-8', 'replace') for a log tail that may start inside a character.
func decodeReplace(data []byte) string {
	if utf8.Valid(data) {
		return string(data)
	}
	var b strings.Builder
	for len(data) > 0 {
		r, size := utf8.DecodeRune(data)
		b.WriteRune(r)
		data = data[size:]
	}
	return b.String()
}

// diagnostics is the record's redacted summary and the end (512 KiB) of each debug log.
func (s *Service) diagnostics(params map[string]any) (any, error) {
	id, err := transactionID(params)
	if err != nil {
		return nil, err
	}
	r, err := s.Store.Load(id)
	if err != nil {
		return nil, err
	}
	ctx := &txn.Context{Store: s.Store, Record: r}
	header := omap.New()
	for _, key := range []string{"version", "revision", "stage", "status", "choices", "plan", "completed", "error",
		"capacity_check", "android_capacity_check"} {
		header.Set(key, r[key])
	}
	device, pkg := mapOf(r["device"]), mapOf(r["package"])
	header.Set("model", device["model"])
	header.Set("model_warning", device["model_mismatch"])
	header.Set("model_override", r["model_override"])
	header.Set("package", omap.Of("adapter", pkg["adapter"], "profile", pkg["profile"], "kernel", pkg["kernel"],
		"layout", pkg["layout"]))
	header.Set("current_installer", map[string]any{"platform": "desktop"})
	header.Set("operation_installer", r["installer_environment"])
	summary, err := indented(header)
	if err != nil {
		return nil, err
	}
	parts := []string{"OpenWrt Installer diagnostics (redacted)\n" + ctx.Sanitize(summary)}
	for _, name := range []string{"debug.previous.ndjson", "debug.ndjson"} {
		path := filepath.Join(ctx.Directory(), name)
		if info, err := os.Stat(path); err != nil || !info.Mode().IsRegular() {
			continue
		}
		f, err := os.Open(path)
		if err != nil {
			return nil, err
		}
		size, _ := f.Seek(0, io.SeekEnd)
		f.Seek(max(0, size-512*1024), io.SeekStart)
		data, err := io.ReadAll(f)
		f.Close()
		if err != nil {
			return nil, err
		}
		parts = append(parts, name+"\n"+decodeReplace(data))
	}
	if len(parts) == 1 {
		parts = append(parts, "This older transaction has no debug log. Retry with the current installer to record detailed diagnostics.")
	}
	return map[string]any{"text": strings.Join(parts, "\n\n")}, nil
}

// exportKeys are the parts of a record whose change during an export makes the archive inconsistent.
var exportKeys = []string{"device", "package", "choices", "plan", "effects", "legacy", "legacy_phase", "nv_recovery",
	"online_shrink", "uninstall", "expand", "expand_reset_offer"}

// export writes the record and every file of its folder into a new ZIP at the chosen path, outside the
// record. A file or record that changes meanwhile fails the export, which leaves no archive behind.
func (s *Service) export(params map[string]any) (any, error) {
	id, err := transactionID(params)
	if err != nil {
		return nil, err
	}
	r, err := s.Store.Load(id)
	if err != nil {
		return nil, err
	}
	directory, err := s.Store.Directory(id)
	if err != nil {
		return nil, err
	}
	if plan.Truthy(r["unsafe"]) {
		return nil, fault.New(fault.Invalid, "Wait for the current write before exporting recovery backups / 请等待当前写入结束后再导出恢复备份")
	}
	raw, present := params["path"]
	if !present {
		return nil, fault.MissingKey("path")
	}
	path, _ := raw.(string)
	if path == "~" || strings.HasPrefix(path, "~/") || strings.HasPrefix(path, "~"+string(filepath.Separator)) {
		if home, err := os.UserHomeDir(); err == nil {
			path = filepath.Join(home, path[1:])
		}
	}
	target := resolveLoose(path)
	if within(target, resolveLoose(directory)) {
		return nil, fault.New(fault.Invalid, "Choose an export destination outside the installation record / 请选择记录目录之外的导出位置")
	}
	exists := fault.New(fault.Invalid, "Export destination exists / 导出文件已存在")
	if _, err := os.Lstat(target); err == nil {
		return nil, exists
	}
	output, err := os.OpenFile(target, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o666)
	if err != nil {
		if errors.Is(err, fs.ErrExist) {
			return nil, exists
		}
		return nil, err
	}
	if err := s.writeExport(output, r, directory); err != nil {
		output.Close()
		os.Remove(target)
		return nil, err
	}
	if err := output.Close(); err != nil {
		os.Remove(target)
		return nil, err
	}
	return map[string]any{"path": target}, nil
}

func (s *Service) writeExport(output io.Writer, r txn.Record, directory string) error {
	archive := zip.NewWriter(output)
	record, err := indented(r)
	if err != nil {
		return err
	}
	if w, err := archive.Create("transaction.json"); err != nil {
		return err
	} else if _, err := io.WriteString(w, record+"\n"); err != nil {
		return err
	}
	real := resolveLoose(directory)
	err = filepath.WalkDir(directory, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if path == directory {
			return nil
		}
		if d.IsDir() {
			return nil
		}
		if path == filepath.Join(directory, "transaction.json") || strings.HasPrefix(d.Name(), ".checkpoint-") {
			return nil
		}
		before, err := os.Stat(path) // a link to a file counts as that file, as is_file() does
		if err != nil || !before.Mode().IsRegular() {
			return nil
		}
		if !within(resolveLoose(path), real) {
			return fault.New(fault.Invalid, "Backup file is outside the record directory / 备份文件超出记录目录")
		}
		rel, _ := filepath.Rel(directory, path)
		header, err := zip.FileInfoHeader(before)
		if err != nil {
			return err
		}
		header.Name, header.Method = filepath.ToSlash(rel), zip.Deflate
		w, err := archive.CreateHeader(header)
		if err != nil {
			return err
		}
		f, err := os.Open(path)
		if err != nil {
			return err
		}
		_, err = io.Copy(w, f)
		f.Close()
		if err != nil {
			return err
		}
		after, err := os.Stat(path)
		if err != nil || after.Size() != before.Size() || !after.ModTime().Equal(before.ModTime()) {
			return fault.New(fault.Invalid, "Backup changed during export; retry at a safe pause / 备份在导出期间变化，请安全暂停后重试")
		}
		return nil
	})
	if err != nil {
		return err
	}
	id, _ := r["id"].(string)
	current, err := s.Store.Load(id)
	if err != nil {
		return err
	}
	changed := plan.Truthy(current["unsafe"])
	for _, key := range exportKeys {
		a, _ := json.Marshal(current[key])
		b, _ := json.Marshal(r[key])
		changed = changed || !bytes.Equal(a, b)
	}
	if changed {
		return fault.New(fault.Invalid, "Installation advanced during export; retry at a safe pause / 安装在导出期间推进，请安全暂停后重试")
	}
	return archive.Close()
}

// importRecord adopts an exported record folder (extracted by the frontend) under this store.
func (s *Service) importRecord(params map[string]any) (any, error) {
	raw, present := params["path"]
	if !present {
		return nil, fault.MissingKey("path")
	}
	path, _ := raw.(string)
	directory := resolveLoose(path)
	data, err := txn.ReadFile(filepath.Join(directory, "transaction.json"))
	if err != nil {
		return nil, err
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var record map[string]any
	if err := d.Decode(&record); err != nil {
		return nil, fault.New(fault.Invalid, "Invalid transaction JSON / 记录 JSON 无效: %v", err)
	}
	if v, ok := record["version"].(json.Number); !ok || v.String() != "1" {
		return nil, fault.New(fault.Invalid, "Unsupported transaction version")
	}
	id, present := record["id"]
	if !present {
		return nil, fault.MissingKey("id")
	}
	text, _ := id.(string)
	target, err := s.Store.Directory(text)
	if err != nil {
		return nil, err
	}
	restored, err := importRecord(directory, target, record)
	if err != nil {
		return nil, err
	}
	return txn.Public(restored), nil
}

// adbConnect attaches a wireless device, only while no operation runs or one waits for Android.
func (s *Service) adbConnect(params map[string]any) (any, error) {
	e := &s.run
	if e.alive() {
		r := txn.Record{}
		if e.ctx != nil {
			r = e.ctx.Record
		}
		switch {
		case plan.Truthy(r["unsafe"]), r["status"] != "waiting_user" && r["status"] != "waiting_device":
			return nil, fault.New(fault.Invalid, "Pause before changing ADB connections / 请先暂停任务，再更改 ADB 连接")
		}
		switch r["stage"] {
		case "uninstall_offline", "expand_offline", "android_boot", "android_setup", "usb_debugging",
			"debug_authorization", "magisk", "root_permission":
		default:
			return nil, fault.New(fault.Invalid, "Pause before changing ADB connections / 请先暂停任务，再更改 ADB 连接")
		}
	}
	client, err := s.Client(s.PackageRoot)
	if err != nil {
		return nil, err
	}
	return client.Connect(params["address"])
}

// adbDisconnect detaches a wireless device no other installer is using.
func (s *Service) adbDisconnect(params map[string]any) (any, error) {
	if s.run.alive() {
		return nil, fault.New(fault.Invalid, "Pause before disconnecting a device / 请先暂停任务，再断开设备")
	}
	serial, _ := params["serial"].(string)
	if !adb.WirelessSerial(serial) {
		return nil, fault.New(fault.Invalid, "Select a wireless ADB device / 请选择无线 ADB 设备")
	}
	release, err := s.lockDevices(serial)
	if err != nil {
		if fault.Of(err) == fault.Failed || fault.Of(err) == fault.IO {
			return nil, fault.New(fault.Invalid, "Another installer is using this device; pause it first / 另一个安装器正在操作此设备，请先暂停其任务")
		}
		return nil, err
	}
	defer release()
	client, err := s.Client(s.PackageRoot)
	if err != nil {
		return nil, err
	}
	return client.Disconnect(serial)
}

// onlineFallback is online_shrink.fallback_plan: after a refused online shrink, the confirmed
// erase-data plan replaces the record's plan. An intermediate resize that cannot be proven unchanged is
// never erased.
func (s *Service) onlineFallback(params map[string]any) (any, error) {
	id, err := transactionID(params)
	if err != nil {
		return nil, err
	}
	r, err := s.Store.Load(id)
	if err != nil {
		return nil, err
	}
	device := mapOf(r["device"])
	serial, _ := device["serial"].(string)
	cid, _ := device["cid"].(string)
	release, err := s.lockDevices(serial, cid)
	if err != nil {
		return nil, err
	}
	defer release()
	prompt := mapOf(r["online_fallback"])
	nonce, _ := prompt["nonce"].(string)
	given, _ := params["nonce"].(string)
	if prompt["state"] != "awaiting" || params["confirmation"] != "yes" || !constantEqual(given, nonce) {
		return nil, fault.New(fault.Invalid, "Confirm the erase-data fallback / 请确认清空 Android 的后备方案")
	}
	pkg := mapOf(r["package"])
	root, _ := pkg["path"].(string)
	profileName, _ := pkg["profile"].(string)
	client, err := s.Client(root)
	if err != nil {
		return nil, err
	}
	client = client.For(serial)
	ctx := &txn.Context{Store: s.Store, Record: r, Emit: func(kind string, data any) { s.Emit(kind, data, nil) }}
	client.Log = func(line string) { ctx.Log(line, "debug", "transport") }
	actual, err := probe.Probe(client, probe.Package{Path: root, Profile: profileName}, serial, "part", true)
	if err != nil {
		return nil, err
	}
	if e := &s.run; e.ctx != nil && e.ctx.Record["id"] == id && actual.Value("readiness") == "ready" {
		// the adapter of the finished run's context (service.adapter(package, service.active)): a ready probe
		// also requires the model approval and prepares the USB connection, remembering none from before
		if err := requireApproval(r, actual); err != nil {
			return nil, err
		}
		e.client, e.usbPrepared = client, map[string]bool{}
		if err := s.prepareTransport(ctx, actual); err != nil {
			return nil, err
		}
	}
	for _, key := range []string{"cid", "slot", "profile"} {
		if !same(actual.Value(key), device[key]) {
			return nil, fault.New(fault.Recovery, "Device changed before fallback / 后备方案前设备身份已变化")
		}
	}
	if _, present := r["online_shrink"]; present {
		s.run.client = client
		unchanged, err := s.onlineShrink(ctx).unchanged(actual)
		if err != nil {
			return nil, err
		}
		if !unchanged {
			return nil, fault.New(fault.Recovery, "Cannot erase an unverified intermediate resize / 无法对未核验的缩容中间状态直接清空")
		}
	}
	choices := map[string]any{}
	for k, v := range mapOf(r["choices"]) {
		choices[k] = v
	}
	choices["wipe"], choices["shrink_strategy"] = true, "format"
	decided, err := plan.Install(pkg, actual, choices)
	if err != nil {
		return nil, err
	}
	r["plan"], r["choices"], r["device"], r["unsafe"] = plain(decided), choices, plain(actual), false
	prompt["state"] = "confirmed"
	if job, ok := r["online_shrink"].(map[string]any); ok {
		job["state"] = "declined"
	}
	r["error"] = nil
	if err := ctx.Stage("plan", "ready", nil); err != nil {
		return nil, err
	}
	return txn.Public(r), nil
}
