// Package service is the engine's coordinator: protocol 1 (installer/PROTOCOL.md, contract section 5)
// over the packages, probes and records, and the operations the command line runs. A port of
// installer/backend/service.py; commands it does not provide yet are refused, never approximated.
package service

import (
	"bufio"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"sync"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Service holds one session's verified package and the records' store.
type Service struct {
	PackageRoot string
	Store       *txn.Store
	Package     map[string]any
	// Adb, when set, is the adb executable (--adb); otherwise the package's own or the one on PATH.
	Adb string
	// LockDir is where the device locks are (D4); empty means the per-user application data folder's
	// locks/, whatever the records' folder: command lines with different --state and the graphical
	// installer then exclude each other.
	LockDir string
	Now     func() time.Time
	// Events, when set, receives every message but the responses (transaction, transfer, log, notice), in
	// the emitting goroutine: the command line follows an operation in process. It must not block.
	Events func(kind string, data any)
	out    io.Writer
	mu     sync.Mutex
	run    execution // the worker of start/resume/retry (run.go)
	// uninstallReset is the erase-data confirmation the last removal plan offered (uninstall.go)
	uninstallReset *resetPrompt
	// expandReset is the erase-data confirmation the last expansion plan offered (expand.go)
	expandReset *resetPrompt
}

// New is a service for the package or bundle at ROOT writing protocol messages to OUT.
func New(root string, store *txn.Store, out io.Writer) (*Service, error) {
	abs, err := filepath.Abs(root)
	if err != nil {
		return nil, err
	}
	if real, err := filepath.EvalSymlinks(abs); err == nil {
		abs = real
	}
	return &Service{PackageRoot: abs, Store: store, Now: time.Now, out: out}, nil
}

// lockDirectory is the folder of the device locks (D4).
func (s *Service) lockDirectory() string {
	if s.LockDir != "" {
		return s.LockDir
	}
	return filepath.Join(txn.AppDirectory(), "locks")
}

// Emit writes one protocol message.
func (s *Service) Emit(kind string, data any, id any) {
	if s.Events != nil && kind != "response" {
		s.Events(kind, data)
	}
	if s.out == nil {
		return
	}
	event := map[string]any{"protocol": 1, "type": kind, "data": data}
	if id != nil {
		event["id"] = id
	}
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(event); err != nil {
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.out.Write(b.Bytes())
}

// Client is an adb for ROOT's package, without a serial.
func (s *Service) Client(root string) (*adb.Client, error) {
	if s.Adb != "" {
		return &adb.Client{Exe: s.Adb}, nil
	}
	exe, err := adb.Find(root)
	if err != nil {
		return nil, err
	}
	return &adb.Client{Exe: exe}, nil
}

func text(params map[string]any, key string) (string, bool) {
	v, ok := params[key].(string)
	return v, ok
}

// SelectPackage is the protocol's package command: a Fusion bundle (its product for the device SERIAL
// composed into the store's cache) or an extracted MU300 package.
func (s *Service) SelectPackage(path, serial string, allowUnsigned bool) (map[string]any, error) {
	s.Package = nil
	if path == "" {
		path = s.PackageRoot
	}
	var result map[string]any
	var err error
	if pkg.IsBundle(path) {
		client, cerr := s.Client(s.PackageRoot)
		if cerr != nil {
			return nil, cerr
		}
		result, err = pkg.Select(path, filepath.Join(s.Store.Base, "fusion-packages"), client, serial, allowUnsigned, s.Now())
	} else if info, statErr := os.Stat(path); statErr == nil && info.Mode().IsRegular() {
		return nil, fault.New(fault.Invalid, "Select a Fusion bundle or an extracted package; a single release ZIP is not supported by this installer / 请选择通用包或已解压的安装包")
	} else {
		result, err = pkg.Inspect(path)
	}
	if err != nil {
		return nil, err
	}
	s.Package = result
	s.PackageRoot = result["path"].(string)
	return result, nil
}

// Probe is the protocol's probe command for the selected package.
func (s *Service) Probe(serial, method string) (probe.Device, *adb.Client, error) {
	if s.Package == nil {
		return nil, nil, fault.New(fault.Invalid, "Verify a package first / 请先校验安装包")
	}
	if serial == "" {
		return nil, nil, fault.New(fault.Invalid, "Select a device / 请选择设备")
	}
	if selected, ok := s.Package["selection_serial"].(string); ok && selected != serial {
		return nil, nil, fault.New(fault.Invalid, "Select the Fusion bundle again for this Android device")
	}
	root := s.Package["path"].(string)
	client, err := s.Client(root)
	if err != nil {
		return nil, nil, err
	}
	client = client.For(serial)
	device, err := probe.Probe(client, probe.Package{Path: root, Profile: s.Package["profile"].(string)}, serial, method, true)
	return device, client, err
}

// Dispatch runs one protocol request.
func (s *Service) Dispatch(request map[string]any) (any, error) {
	if version, ok := request["protocol"].(json.Number); !ok || version.String() != "1" {
		return nil, fault.New(fault.Invalid, "Protocol version mismatch")
	}
	command, ok := request["command"].(string)
	if !ok {
		return nil, fault.New(fault.Invalid, "Command must be a string / 命令格式无效")
	}
	params := map[string]any{}
	if raw, present := request["params"]; present {
		if params, ok = raw.(map[string]any); !ok {
			return nil, fault.New(fault.Invalid, "Parameters must be an object")
		}
	}
	if result, handled, err := s.dispatchRun(command, params); handled {
		return result, err
	}
	switch command {
	case "hello":
		records := []any{}
		for _, r := range s.Store.List() {
			records = append(records, txn.Public(r))
		}
		return map[string]any{"protocol": 1, "app_data": s.Store.Base, "package_path": s.PackageRoot,
			"transactions": records}, nil
	case "list":
		records := []any{}
		for _, r := range s.Store.List() {
			records = append(records, txn.Public(r))
		}
		return records, nil
	case "devices":
		client, err := s.Client(s.PackageRoot)
		if err != nil {
			return nil, err
		}
		return client.Devices()
	case "package":
		path, _ := text(params, "path")
		serial, _ := text(params, "serial")
		allow, _ := params["allow_unsigned"].(bool)
		return s.SelectPackage(path, serial, allow)
	case "plan":
		return s.Plan(params)
	case "records":
		return s.records()
	case "delete_record":
		return s.deleteRecord(params)
	case "diagnostics":
		return s.diagnostics(params)
	case "adb_connect":
		return s.adbConnect(params)
	case "adb_disconnect":
		return s.adbDisconnect(params)
	case "online_fallback":
		return s.onlineFallback(params)
	case "expand_reset":
		return s.expandResetCommand(params)
	case "export":
		return s.export(params)
	case "import":
		return s.importRecord(params)
	case "probe":
		if s.Package == nil {
			return nil, fault.New(fault.Invalid, "Verify a package first / 请先校验安装包")
		}
		serial, ok := text(params, "serial")
		if !ok || serial == "" {
			return nil, fault.New(fault.Invalid, "Select a device / 请选择设备")
		}
		method := "part"
		if m, present := params["method"]; present {
			if method, ok = m.(string); !ok {
				return nil, fault.New(fault.Invalid, "Unsupported Android installation method / 不支持的 Android 安装方式")
			}
		}
		device, _, err := s.Probe(serial, method)
		return device, err
	}
	return nil, fault.New(fault.Invalid, "Unsupported command / 不支持的命令")
}

// Serve reads one request per line from IN until it ends, answering each in order.
func (s *Service) Serve(in io.Reader) {
	reader := bufio.NewReaderSize(in, 1<<20)
	for {
		line, err := reader.ReadString('\n')
		if len(line) > 0 && len([]rune(line)) <= 1024*1024 {
			s.handle(line)
		}
		if err != nil {
			// end of input requests safe cancellation; a storage operation is never killed
			s.Stop()
			return
		}
	}
}

func (s *Service) handle(line string) {
	var value any
	var id any
	defer func() {
		// A defect must not take the server and its device lock down with it: answer, keep serving.
		if failure := recover(); failure != nil {
			s.Emit("response", map[string]any{"ok": false,
				"error": "RuntimeError: internal error / 内部错误: " + fmt.Sprint(failure)}, id)
		}
	}()
	d := json.NewDecoder(bytes.NewReader([]byte(line)))
	d.UseNumber()
	err := d.Decode(&value)
	request, isObject := value.(map[string]any)
	if err == nil {
		if isObject {
			id = request["id"]
		}
		var result any
		if result, err = s.Dispatch(request); err == nil {
			s.Emit("response", map[string]any{"ok": true, "result": result}, id)
			return
		}
	} else {
		err = fault.New(fault.BadJSON, "%s", err.Error())
	}
	var private []string
	if isObject {
		if params, ok := request["params"].(map[string]any); ok {
			for _, key := range []string{"serial", "password"} {
				if v, ok := params[key].(string); ok {
					private = append(private, v)
				}
			}
		}
	}
	message := []rune(txn.Redact(err.Error(), private))
	if len(message) > 2000 {
		message = message[:2000]
	}
	s.Emit("response", map[string]any{"ok": false, "error": string(message), "code": fault.Of(err).String()}, id)
}

// Backup is the backup that precedes every installation (adapter.Adapter.backup): both GPT copies,
// misc and both slots of boot, uboot, sml, teecfg, trustos and vbmeta, each staged on the device,
// pulled and checked, with identity.json and checksums.json, into the record's backup folder.
func Backup(ctx *txn.Context, c *adb.Client, device probe.Device) error {
	destination := filepath.Join(ctx.Directory(), "backup")
	completed, _ := ctx.Record["completed"].([]any)
	for _, name := range completed {
		if name == "backup" {
			return verifyBackup(destination)
		}
	}
	if err := ctx.Stage("backup", "running", nil); err != nil {
		return err
	}
	if err := os.MkdirAll(destination, 0o700); err != nil {
		return err
	}
	inventory, _ := device.Value("storage").(storage.Inventory)
	space, err := probe.ReadGPT(c, inventory)
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(destination, "gpt-first.bin"), space.First, 0o600); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(destination, "gpt-last.bin"), space.Last, 0o600); err != nil {
		return err
	}
	if err := txn.AtomicJSON(filepath.Join(destination, "identity.json"), device); err != nil {
		return err
	}
	backup := &adb.Backup{Client: c, Boundary: ctx.Boundary, Transfer: ctx.Transfer,
		Warn: func(message string) { ctx.Log(message, "warning", "backup") },
		SaveStaging: func(staging string) error {
			if staging == "" {
				delete(ctx.Record, "backup_staging")
			} else {
				ctx.Record["backup_staging"] = staging
			}
			return ctx.Store.Save(ctx.Record)
		}}
	err = func() error {
		defer backup.Cleanup()
		names := []string{"misc"}
		for _, n := range []string{"boot", "uboot", "sml", "teecfg", "trustos", "vbmeta"} {
			names = append(names, n+"_a", n+"_b")
		}
		for _, name := range names {
			if err := ctx.Boundary(); err != nil {
				return err
			}
			if err := backup.Partition(name, filepath.Join(destination, name+".bin")); err != nil {
				return err
			}
		}
		return nil
	}()
	if err != nil {
		return err
	}
	sums := map[string]any{}
	entries, err := os.ReadDir(destination)
	if err != nil {
		return err
	}
	for _, e := range entries {
		if e.Type().IsRegular() && e.Name() != "checksums.json" {
			sum, err := fileSHA256(filepath.Join(destination, e.Name()))
			if err != nil {
				return err
			}
			sums[e.Name()] = sum
		}
	}
	if err := txn.AtomicJSON(filepath.Join(destination, "checksums.json"), sums); err != nil {
		return err
	}
	ctx.Record["completed"] = append(completed, "backup")
	return ctx.Store.Save(ctx.Record)
}

func verifyBackup(destination string) error {
	data, err := os.ReadFile(filepath.Join(destination, "checksums.json"))
	if err != nil {
		return err
	}
	var sums map[string]string
	if err := json.Unmarshal(data, &sums); err != nil || len(sums) == 0 {
		return fault.New(fault.Invalid, "Computer backup is damaged / 电脑备份损坏")
	}
	names := make([]string, 0, len(sums))
	for n := range sums {
		names = append(names, n)
	}
	sort.Strings(names)
	for _, n := range names {
		if got, err := fileSHA256(filepath.Join(destination, n)); err != nil || got != sums[n] {
			return fault.New(fault.Invalid, "Computer backup is damaged / 电脑备份损坏")
		}
	}
	return nil
}
