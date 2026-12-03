// Command fusion-install is the MU300 Fusion installer (docs/INSTALLER-CONTRACT.zh-CN.md). This build
// provides the read-only modes, the protocol server and the update over SSH: --devices, --check, --backup,
// --protocol, --update and --rollback. The other writing modes follow in phase G3; until then they are
// refused, never approximated.
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"runtime/debug"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/bundle"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyerr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/questions"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/update"
)

// Exit codes (contract section 4).
const (
	exitCompleted  = 0
	exitFailed     = 1
	exitUsage      = 2
	exitUnanswered = 4
	exitDeclined   = 130
)

var readModes = []string{"devices", "check", "backup", "protocol", "update", "rollback"}
var laterModes = []string{"install", "uninstall", "tf", "part", "reinstall-part", "boot-openwrt"}

type output struct {
	json   bool
	stdout io.Writer
	text   io.Writer
}

func (o *output) say(format string, args ...any) { fmt.Fprintf(o.text, format+"\n", args...) }

func (o *output) event(name string, fields map[string]any) {
	if !o.json {
		return
	}
	event := map[string]any{"fusion": 1, "event": name}
	for k, v := range fields {
		event[k] = v
	}
	e := json.NewEncoder(o.stdout)
	e.SetEscapeHTML(false)
	e.Encode(event)
}

func (o *output) done(status string, code int, message string, extra map[string]any) int {
	fields := map[string]any{"status": status, "exit": code}
	if message != "" {
		fields["message"] = message
	}
	for k, v := range extra {
		fields[k] = v
	}
	o.event("done", fields)
	return code
}

func version() string {
	commit := "unknown"
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, s := range info.Settings {
			if s.Key == "vcs.revision" {
				commit = s.Value
			}
		}
	}
	return fmt.Sprintf("fusion-install (engine %s, %s)", commit, runtime.Version())
}

func defaultBundle() string {
	exe, err := os.Executable()
	if err != nil {
		return "."
	}
	if real, err := filepath.EvalSymlinks(exe); err == nil {
		exe = real
	}
	return filepath.Dir(exe)
}

type extensions []string

func (e *extensions) String() string     { return strings.Join(*e, ",") }
func (e *extensions) Set(v string) error { *e = append(*e, v); return nil }

func main() { os.Exit(run(os.Args[1:], os.Stdin, os.Stdout, os.Stderr)) }

func run(args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("fusion-install", flag.ContinueOnError)
	flags.SetOutput(stderr)
	modes := map[string]*bool{}
	for _, m := range append(append([]string{}, readModes...), laterModes...) {
		modes[m] = flags.Bool(m, false, "")
	}
	resume := flags.String("resume", "", "continue an unfinished operation (G3)")
	bundlePath := flags.String("bundle", "", "the extracted Fusion bundle (default: this program's folder)")
	state := flags.String("state", "", "records and backups (default: <bundle>/fusion-state)")
	adbPath := flags.String("adb", "", "the adb executable (default: the bundle's, then PATH)")
	serial := flags.String("serial", "", "the ADB serial of the device")
	allowUnsigned := flags.Bool("allow-unsigned", false, "accept a bundle without a signature (only one you built yourself)")
	jsonOut := flags.Bool("json", false, "JSON events on standard output")
	packageRoot := flags.String("package-root", "", "--protocol: the package or bundle")
	dataDir := flags.String("data-dir", "", "--protocol: the records (default: the user's application data)")
	showVersion := flags.Bool("version", false, "print the version")
	host := flags.String("host", update.DefaultHost, "the OpenWrt address for --update and --rollback")
	answersFile := flags.String("answers", "", "answer the questions from this file (FUSION_ANS_* lines)")
	var given extensions
	flags.Var(&given, "extension", "--update: an extension package for the new system (repeatable)")
	for _, name := range []string{"size", "address", "backup-dir"} {
		flags.String(name, "", "(G3)")
	}
	flags.Bool("pause", false, "")
	flags.Bool("no-pause", false, "")
	flags.Bool("allow-unsigned-extension", false, "(G3)")
	if err := flags.Parse(args); err != nil {
		return exitUsage
	}
	out := &output{json: *jsonOut, stdout: stdout, text: stdout}
	if *jsonOut {
		out.text = stderr
	}
	if *showVersion {
		fmt.Fprintln(stdout, version())
		return exitCompleted
	}
	var chosen []string
	for _, m := range append(append([]string{}, readModes...), laterModes...) {
		if *modes[m] {
			chosen = append(chosen, m)
		}
	}
	if *resume != "" {
		chosen = append(chosen, "resume")
	}
	if flags.NArg() > 0 || len(chosen) > 1 {
		fmt.Fprintln(stderr, "fusion-install: give one mode at most / 最多给一种模式")
		return exitUsage
	}
	if len(chosen) == 0 || !contains(readModes, chosen[0]) {
		what := "no mode was given"
		if len(chosen) == 1 {
			what = "--" + chosen[0] + " is not in this build yet"
		}
		fmt.Fprintf(stderr, "fusion-install: %s; this build provides --devices, --check, --backup, --protocol, --update "+
			"and --rollback / 此版本只提供只读模式、协议服务和经 SSH 的升级、回退\n", what)
		return exitUsage
	}
	mode := chosen[0]
	if len(given) > 0 && mode != "update" {
		fmt.Fprintln(stderr, "fusion-install: --extension gives packages to --update in this build / --extension 只用于 --update")
		return exitUsage
	}
	// the answers are read (and the secrets leave this process's environment) before anything else runs
	answers, err := questions.Load(*answersFile, *jsonOut)
	if err != nil {
		fmt.Fprintln(stderr, "fusion-install:", err)
		return exitUsage
	}
	if mode == "protocol" {
		if *packageRoot == "" {
			fmt.Fprintln(stderr, "fusion-install: --protocol needs --package-root")
			return exitUsage
		}
		store, err := txn.Open(*dataDir)
		if err != nil {
			fmt.Fprintln(stderr, "fusion-install:", err)
			return exitFailed
		}
		svc, err := service.New(*packageRoot, store, stdout)
		if err != nil {
			fmt.Fprintln(stderr, "fusion-install:", err)
			return exitFailed
		}
		svc.Adb = *adbPath
		svc.Serve(stdin)
		return exitCompleted
	}
	root := *bundlePath
	if root == "" {
		root = defaultBundle()
	}
	if *state == "" {
		*state = filepath.Join(root, "fusion-state")
	}
	out.event("hello", map[string]any{"program": "fusion-install", "version": version(), "mode": "--" + mode})
	if mode == "update" || mode == "rollback" {
		ask := questions.New(answers, stdin, out.text, func(fields map[string]any) { out.event("question", fields) })
		err := remoteMode(mode, root, *host, given, *allowUnsigned, ask, out)
		switch {
		case err == nil:
			return out.done("completed", exitCompleted, "", nil)
		case errors.Is(err, update.ErrDeclined):
			return out.done("declined", exitDeclined, err.Error(), nil)
		case questions.IsUnanswered(err):
			out.say("Fusion installer: %s", err.Error())
			return out.done("unanswered", exitUnanswered, err.Error(), nil)
		}
		out.say("Fusion installer: %s", err.Error())
		return out.done("failed", exitFailed, pyerr.Format(err), nil)
	}
	store, err := txn.Open(*state)
	if err != nil {
		return out.done("failed", exitFailed, err.Error(), nil)
	}
	svc, err := service.New(root, store, nil)
	if err != nil {
		return out.done("failed", exitFailed, err.Error(), nil)
	}
	if *adbPath != "" {
		exe, err := filepath.Abs(*adbPath)
		if err == nil {
			_, err = os.Stat(exe)
		}
		if err != nil {
			return out.done("usage", exitUsage, "ADB executable not found: "+*adbPath, nil)
		}
		svc.Adb = exe
	}
	var code int
	switch mode {
	case "devices":
		code, err = devices(svc, out)
	case "check":
		code, err = check(svc, out, *serial, *allowUnsigned)
	case "backup":
		code, err = backup(svc, out, *serial, *allowUnsigned)
	}
	if err != nil {
		out.say("Fusion installer: %s", err.Error())
		return out.done("failed", exitFailed, pyerr.Format(err), nil)
	}
	return code
}

// remoteMode updates or rolls back an installed Fusion OpenWrt over SSH (no ADB, no Android change). The
// updater it uploads must match the digests of the bundle's signed catalog (contract D25); --update sends
// a signed bundle only, as the device installs signed releases only.
func remoteMode(mode, root, host string, extensions []string, allowUnsigned bool, ask *questions.Asker, out *output) error {
	b, err := pkg.OpenBundle(root, allowUnsigned && mode == "rollback", time.Now())
	if err != nil {
		return err
	}
	defer b.Close()
	if b.Signer == "" {
		out.say("WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证")
	}
	updater, err := update.LoadUpdater(b.Open, b.Catalog)
	if err != nil {
		return err
	}
	dialer := &update.Dialer{Host: host}
	attempts := 3
	if !ask.Interactive() {
		attempts = 1
	}
	s := &update.Session{
		Host:     host,
		Password: func(prompt string) (string, error) { return ask.Secret("FUSION_ANS_SSH_PASSWORD", prompt) },
		Confirm:  func(prompt string) (string, error) { return ask.Ask("FUSION_ANS_CONFIRM", prompt, "") },
		Attempts: attempts,
		Open:     dialer.Open,
		Say:      func(line string) { out.say("%s", line) },
		Sleep:    time.Sleep,
		Now:      time.Now,
	}
	if mode == "rollback" {
		return s.Rollback(updater)
	}
	return s.Update(&update.Bundle{Open: b.Open, Catalog: b.Catalog, Raw: b.Raw, Armored: *b.Armored,
		Signers: sig.Signers, Signer: b.Signer}, updater, extensions)
}

func contains(list []string, item string) bool {
	for _, v := range list {
		if v == item {
			return true
		}
	}
	return false
}

func devices(svc *service.Service, out *output) (int, error) {
	client, err := svc.Client(svc.PackageRoot)
	if err != nil {
		return 0, err
	}
	list, err := client.Devices()
	if err != nil {
		return 0, err
	}
	if len(list) == 0 {
		out.say("No ADB device / 没有 ADB 设备")
	}
	for _, d := range list {
		kind := "USB"
		if d.Wireless {
			kind = "wireless / 无线"
		}
		out.say("%-24s %-14s %-12s %s", d.Serial, d.State, d.Label, kind)
	}
	out.event("devices", map[string]any{"devices": list})
	return out.done("completed", exitCompleted, "", nil), nil
}

// ready selects the package and probes the device for METHOD, as the installer does before planning.
func ready(svc *service.Service, out *output, serial string, allowUnsigned bool) (probe.Device, *adb.Client, error) {
	result, err := svc.SelectPackage(svc.PackageRoot, serial, allowUnsigned)
	if err != nil {
		return nil, nil, err
	}
	if signer, _ := result["signer"].(string); signer != "" {
		out.say("Signed by %s / 签名者：%s", signer, signer)
	} else {
		out.say("WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证")
	}
	out.say("Package / 安装包: %v (%v)", result["profile"], result["release_version"])
	out.event("package", map[string]any{"profile": result["profile"], "release_version": result["release_version"],
		"signer": result["signer"], "kernel": result["kernel"]})
	selected, _ := result["selection_serial"].(string)
	if selected == "" {
		selected = serial
	}
	device, client, err := svc.Probe(selected, "part")
	if err != nil {
		return nil, nil, err
	}
	public := txn.Public(device)
	out.event("device", map[string]any{"device": public})
	if device.Value("readiness") != "ready" {
		return nil, nil, pyerr.Value("Android is not ready (%v): finish setup, allow USB debugging and grant root, then "+
			"run again / Android 尚未就绪：请完成初始化、授权调试并授予 root 后重试", device.Value("readiness"))
	}
	return device, client, nil
}

func gib(v any) string {
	n, _ := v.(int64)
	return fmt.Sprintf("%.2f GiB", float64(n)/(1<<30))
}

func check(svc *service.Service, out *output, serial string, allowUnsigned bool) (int, error) {
	client, err := svc.Client(svc.PackageRoot)
	if err != nil {
		return 0, err
	}
	list, err := client.Devices()
	if err != nil {
		return 0, err
	}
	authorized := 0
	for _, d := range list {
		if d.State == "device" {
			authorized++
		}
	}
	if serial == "" && authorized == 0 {
		return checkOffline(svc, out, allowUnsigned)
	}
	device, _, err := ready(svc, out, serial, allowUnsigned)
	if err != nil {
		return 0, err
	}
	out.say("Device / 设备: %v (%v), Android slot %v", device.Value("model"), device.Value("profile"), device.Value("slot"))
	if warning := device.Value("model_mismatch"); warning != nil {
		out.say("WARNING: the model differs from this package / 警告：机型与安装包不符")
	}
	inventory, _ := device.Value("storage").(storage.Inventory)
	out.say("Storage / 存储: %v %v, userdata %s, free %s, encrypted %v", inventory.Value("STORAGE_KIND"),
		inventory.Value("DISK"), gib(device.Value("userdata_bytes")), gib(device.Value("free_bytes")), device.Value("encrypted"))
	if device.Value("existing") == true {
		out.say("OpenWrt partition / OpenWrt 分区: %v", inventory.Value("ROOT"))
	}
	out.say("Read-only check passed; nothing was written / 只读检查通过，设备未做改动")
	return out.done("completed", exitCompleted, "", nil), nil
}

func checkOffline(svc *service.Service, out *output, allowUnsigned bool) (int, error) {
	out.say("No authorized device: checking the bundle only / 没有已授权的设备，只检查安装包")
	b, err := pkg.OpenBundle(svc.PackageRoot, allowUnsigned, svc.Now())
	if err != nil {
		return 0, err
	}
	defer b.Close()
	if b.Signer != "" {
		out.say("Signed by %s / 签名者：%s", b.Signer, b.Signer)
	} else {
		out.say("WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证")
	}
	for _, product := range bundle.Profiles {
		result, err := b.Product(product, filepath.Join(svc.Store.Base, "fusion-packages"))
		if err != nil {
			return 0, err
		}
		out.say("%-7s %v: verified / 已校验", product, result["release_version"])
		out.event("product", map[string]any{"product": product, "release_version": result["release_version"]})
	}
	out.say("Bundle check passed; no device was used / 安装包检查通过，未使用设备")
	return out.done("completed", exitCompleted, "", nil), nil
}

func backup(svc *service.Service, out *output, serial string, allowUnsigned bool) (int, error) {
	device, client, err := ready(svc, out, serial, allowUnsigned)
	if err != nil {
		return 0, err
	}
	record, err := svc.Store.Create(svc.Package, device, map[string]any{"method": "backup"}, map[string]any{})
	if err != nil {
		return 0, err
	}
	ctx := &txn.Context{Store: svc.Store, Record: record, Emit: func(kind string, data any) {
		if kind == "transaction" || kind == "transfer" {
			out.event(kind, map[string]any{"data": data})
		}
	}}
	client.Log = func(message string) { ctx.Log(message, "debug", "transport") }
	if err := service.Backup(ctx, client, device); err != nil {
		ctx.Record["error"] = map[string]any{"message": err.Error()}
		ctx.Stage("backup", "failed", nil)
		return 0, err
	}
	directory := filepath.Join(ctx.Directory(), "backup")
	ctx.Record["result"] = map[string]any{"backup_directory": directory}
	if err := ctx.Stage("complete", "completed", nil); err != nil {
		return 0, err
	}
	out.say("Backups / 备份: %s", directory)
	return out.done("completed", exitCompleted, "", map[string]any{"transaction": record["id"],
		"result": map[string]any{"backup_directory": directory}}), nil
}
