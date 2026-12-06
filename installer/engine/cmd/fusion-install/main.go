// Command fusion-install is the MU300 Fusion installer (docs/INSTALLER-CONTRACT.zh-CN.md). This build
// provides the main menu, the installation and removal that keep Android's data (--install, --uninstall),
// the read-only modes, the protocol server and the update over SSH: --devices, --check, --backup,
// --protocol, --update and --rollback. The "Other" menu's modes and --resume follow in phase G3i; until
// then they are refused, never approximated.
package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"os"
	"path/filepath"
	"runtime"
	"runtime/debug"
	"strconv"
	"strings"
	"time"

	"golang.org/x/term"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/bundle"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/questions"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/update"
)

// Exit codes (contract section 4).
const (
	exitCompleted  = 0
	exitFailed     = 1
	exitUsage      = 2
	exitPaused     = 3
	exitUnanswered = 4
	exitDeclined   = 130
)

var readModes = []string{"devices", "check", "backup", "protocol", "update", "rollback", "install", "uninstall", "tf", "part",
	"reinstall-part", "boot-openwrt"}
var laterModes = []string{}

// The main menu (R2's) and the "Other" menu (R2's command-line installer without the userdata image and
// the update, D8, D9). In answers mode the variables take the names; interactively the numbers.
const mainMenu = `1. Install OpenWrt and keep Android's data (recommended) / 安装 OpenWrt，保留 Android 数据（推荐）
2. Remove OpenWrt and give its space back to Android / 卸载 OpenWrt，空间还给 Android
3. Update an installed Fusion OpenWrt to this release (over SSH, settings kept) / 升级已安装的 Fusion OpenWrt（经 SSH，保留设置）
4. Roll back to the version the device kept / 回退到设备保留的上一版本
5. Other: TF card, reinstall, resume, formatting install / 其他：TF 卡、重装、续装、格式化安装`

const otherMenu = `1 TF card / TF 卡
2 Independent internal partition / 独立内置分区
3 Reinstall internal system / 重装独立分区
4 Resume / 续装
5 Boot OpenWrt once / 临时启动 OpenWrt（启动异常可修复，无需重装）`

var mainChoices = []string{"install", "uninstall", "update", "rollback", "other"}
var otherChoices = []string{"tf", "part", "reinstall-part", "resume", "boot-openwrt"}

// menuChoice is ANSWER as one of CHOICES: its name, or its number on the menu.
func menuChoice(answer string, choices []string) (string, bool) {
	answer = strings.TrimSpace(answer)
	if n, err := strconv.Atoi(answer); err == nil && n >= 1 && n <= len(choices) {
		return choices[n-1], true
	}
	for _, c := range choices {
		if c == answer {
			return c, true
		}
	}
	return "", false
}

// exit ends the program; a Ctrl-C before anything is written uses it.
var exit = os.Exit

func isTerminal(in io.Reader) bool {
	f, ok := in.(*os.File)
	return ok && term.IsTerminal(int(f.Fd()))
}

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

// engineCommit is the engine's source commit, when the build recorded it.
func engineCommit() string {
	commit := "unknown"
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, s := range info.Settings {
			if s.Key == "vcs.revision" {
				commit = s.Value
			}
		}
	}
	return commit
}

func version() string {
	return fmt.Sprintf("fusion-install (engine %s, %s)", engineCommit(), runtime.Version())
}

func (o *output) hello(mode string) {
	o.event("hello", map[string]any{"program": "fusion-install", "version": version(), "engine_commit": engineCommit(),
		"mode": mode})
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

// bundledADB is the adb ROOT carries for this computer (tools/), or "" when it has none and the one on PATH
// is found again for every command.
func bundledADB(root string) string {
	exe, err := adb.Find(root)
	if err != nil {
		return ""
	}
	if rel, err := filepath.Rel(root, exe); err != nil || filepath.IsAbs(rel) || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) {
		return ""
	}
	abs, err := filepath.Abs(exe)
	if err != nil {
		return ""
	}
	return abs
}

type extensions []string

func (e *extensions) String() string     { return strings.Join(*e, ",") }
func (e *extensions) Set(v string) error { *e = append(*e, v); return nil }

func main() { exit(run(os.Args[1:], os.Stdin, os.Stdout, os.Stderr)) }

// run is the program; at the end it waits for Enter when asked to (--pause), or by default when it was
// started on its own console on Windows (a double click), unless --no-pause or --json.
func run(args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	code := execute(args, stdin, stdout, stderr)
	given := func(name string) bool { return contains(args, "--"+name) || contains(args, "-"+name) }
	pause := given("pause") || !given("no-pause") && !given("json") && consoleOwnedAlone()
	if pause && isTerminal(stdin) {
		fmt.Fprint(stderr, "Press Enter to close / 按回车键关闭")
		bufio.NewReader(stdin).ReadString('\n')
	}
	return code
}

func execute(args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	// --json: even a usage error ends with the done event, after hello
	jsonRequested := contains(args, "--json") || contains(args, "-json")
	usage := func(message string) int {
		fmt.Fprintln(stderr, "fusion-install:", message)
		if jsonRequested {
			o := &output{json: true, stdout: stdout, text: stderr}
			o.hello("")
			return o.done("usage", exitUsage, message, nil)
		}
		return exitUsage
	}
	// --resume [ID], --resume=ID: the ID is optional, which the flag package cannot express, and it stops at the
	// first argument that is not an option; the ID travels as an internal option
	var rewritten []string
	for i := 0; i < len(args); i++ {
		a := args[i]
		name, value, found := strings.Cut(a, "=")
		switch {
		case found && (name == "--resume" || name == "-resume"):
			rewritten = append(rewritten, "--resume", "--resume-id="+value)
		case (a == "--resume" || a == "-resume") && i+1 < len(args) && !strings.HasPrefix(args[i+1], "-"):
			rewritten = append(rewritten, "--resume", "--resume-id="+args[i+1])
			i++
		default:
			rewritten = append(rewritten, a)
		}
	}
	args = rewritten
	flags := flag.NewFlagSet("fusion-install", flag.ContinueOnError)
	flags.SetOutput(stderr)
	modes := map[string]*bool{}
	for _, m := range append(append([]string{}, readModes...), laterModes...) {
		modes[m] = flags.Bool(m, false, "")
	}
	resume := flags.Bool("resume", false, "continue an unfinished operation: --resume [ID]")
	resumeID := flags.String("resume-id", "", "")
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
	flags.Var(&given, "extension", "an extension package or bundle for an installation or a reinstall, a package for --update (repeatable)")
	sizeText := flags.String("size", "4", "--install, --part: the OpenWrt partition in GiB (asked when not given)")
	address := flags.String("address", "", "wireless ADB address (host[:port]) for --install and --uninstall")
	flags.Bool("pause", false, "wait for Enter at the end")
	flags.Bool("no-pause", false, "never wait for Enter at the end")
	allowUnsignedExtension := flags.Bool("allow-unsigned-extension", false,
		"with --extension for an installation: also accept unsigned packages (only ones you built yourself)")
	if err := flags.Parse(args); err != nil {
		if jsonRequested {
			o := &output{json: true, stdout: stdout, text: stderr}
			o.hello("")
			return o.done("usage", exitUsage, err.Error(), nil)
		}
		return exitUsage
	}
	sizeGiven := false
	flags.Visit(func(f *flag.Flag) { sizeGiven = sizeGiven || f.Name == "size" })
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
	if *resume {
		chosen = append(chosen, "resume")
	}
	if flags.NArg() > 0 || len(chosen) > 1 || *resumeID != "" && !*resume {
		return usage("give one mode at most / 最多给一种模式")
	}
	notYet := func(mode string) int {
		return usage("--" + mode + " is not in this build yet; it provides the main menu's modes, --devices, --check, " +
			"--backup and --protocol / 此版本暂不提供该模式")
	}
	available := func(mode string) bool { return mode == "resume" || contains(readModes, mode) }
	mode := ""
	if len(chosen) == 1 {
		mode = chosen[0]
		if !available(mode) {
			return notYet(mode)
		}
	}
	if len(given) > 0 && mode != "" && !contains(extensionModes, mode) {
		return usage(extensionUsage)
	}
	sizeGiB, err := strconv.ParseFloat(strings.TrimSpace(*sizeText), 64)
	if err != nil || math.IsNaN(sizeGiB) || math.IsInf(sizeGiB, 0) || sizeGiB <= 0 {
		return usage("--size needs a positive number of GiB / --size 需要正数（GiB）")
	}
	// the answers are read (and the secrets leave this process's environment) before anything else runs
	answers, err := questions.Load(*answersFile, *jsonOut)
	if err != nil {
		return usage(err.Error())
	}
	o := opts(*bundlePath, *state, *adbPath, *serial, *address, *host, sizeGiB, *allowUnsigned, given)
	o.sizeGiven, o.resume, o.allowUnsignedExtension = sizeGiven, *resumeID, *allowUnsignedExtension
	if mode == "" {
		if answers == nil && !isTerminal(stdin) {
			return usage("no mode was given and standard input is not a terminal: give a mode, or the answers " +
				"(--answers, FUSION_NONINTERACTIVE=1) / 没有给出模式，且标准输入不是终端")
		}
		out.hello("menu")
		ask := questions.New(answers, stdin, out.text, func(fields map[string]any) { out.event("question", fields) })
		out.say("%s", mainMenu)
		answer, err := ask.Ask("FUSION_ANS_MENU", "Choose / 选择 [1]: ", "install")
		if err == nil && strings.TrimSpace(answer) == "" {
			answer = "install"
		}
		choice, ok := menuChoice(answer, mainChoices)
		if err == nil && choice == "other" {
			out.say("%s", otherMenu)
			answer, err = ask.Ask("FUSION_ANS_OTHER", "Choose / 选择 [1]: ", "tf")
			if err == nil && strings.TrimSpace(answer) == "" {
				answer = "tf"
			}
			choice, ok = menuChoice(answer, otherChoices)
		}
		if err == nil && !ok {
			err = &questions.Unanswered{Name: "FUSION_ANS_MENU", Message: "Not a choice of the menu: " + strings.TrimSpace(answer) +
				" / 不是菜单里的选项"}
		}
		if err != nil {
			if !questions.IsUnanswered(err) {
				err = &questions.Unanswered{Name: "FUSION_ANS_MENU", Message: err.Error()}
			}
			out.say("Fusion installer: %s", err.Error())
			return out.done("unanswered", exitUnanswered, err.Error(), nil)
		}
		if !available(choice) {
			fmt.Fprintln(stderr, "fusion-install: --"+choice+" is not in this build yet / 此版本暂不提供该模式")
			return out.done("usage", exitUsage, "--"+choice+" is not in this build yet", nil)
		}
		return dispatch(choice, session{stdin: stdin, stderr: stderr, out: out, ask: ask}, o)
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
	out.hello("--" + mode)
	ask := questions.New(answers, stdin, out.text, func(fields map[string]any) { out.event("question", fields) })
	return dispatch(mode, session{stdin: stdin, stderr: stderr, out: out, ask: ask}, o)
}

// session is what a mode needs of this run: its input, its outputs and the questions.
type session struct {
	stdin  io.Reader
	stderr io.Writer
	out    *output
	ask    *questions.Asker
}

// options are the command line's options of a mode.
type options struct {
	root, state, adb, serial, address, host string
	size                                    float64
	sizeGiven                               bool // --size was given: --install and --part do not ask it
	allowUnsigned                           bool
	extensions                              []string
	allowUnsignedExtension                  bool   // --allow-unsigned-extension
	resume                                  string // --resume's ID, empty when it was not given
}

func opts(root, state, adb, serial, address, host string, size float64, allowUnsigned bool, extensions []string) options {
	if root == "" {
		root = defaultBundle()
	}
	if state == "" {
		state = filepath.Join(root, "fusion-state")
	}
	return options{root: root, state: state, adb: adb, serial: serial, address: address, host: host, size: size,
		allowUnsigned: allowUnsigned, extensions: extensions}
}

// extensionModes take --extension: an installation or a reinstall places the packages in the image
// (D29; a bundle offers its packages, D66), --update uploads them for the new system.
var extensionModes = []string{"install", "tf", "part", "reinstall-part", "update"}

const extensionUsage = "--extension gives packages to an installation, a reinstall or --update / " +
	"--extension 只用于安装、重装或 --update"

// dispatch runs MODE (after hello) and returns the exit code; every path ends with the done event.
func dispatch(mode string, s session, o options) int {
	out, ask := s.out, s.ask
	if len(o.extensions) > 0 && !contains(extensionModes, mode) {
		// a mode the menu chose
		out.say("Fusion installer: %s", extensionUsage)
		return out.done("usage", exitUsage, extensionUsage, nil)
	}
	if mode == "update" || mode == "rollback" {
		err := remoteMode(mode, o.root, o.host, o.extensions, o.allowUnsigned, ask, out)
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
		return out.done("failed", exitFailed, err.Error(), map[string]any{"error_code": fault.Of(err).String()})
	}
	store, err := txn.Open(o.state)
	if err != nil {
		return out.done("failed", exitFailed, err.Error(), nil)
	}
	svc, err := service.New(o.root, store, nil)
	if err != nil {
		return out.done("failed", exitFailed, err.Error(), nil)
	}
	if o.adb != "" {
		exe, err := filepath.Abs(o.adb)
		if err == nil {
			_, err = os.Stat(exe)
		}
		if err != nil {
			fmt.Fprintln(s.stderr, "fusion-install: ADB executable not found: "+o.adb)
			return out.done("usage", exitUsage, "ADB executable not found: "+o.adb, nil)
		}
		svc.Adb = exe
	} else if exe := bundledADB(svc.PackageRoot); exe != "" {
		// a bundle's product is composed into the state folder, which has no adb: keep the bundle's own, as
		// the graphical installer does
		svc.Adb = exe
	}
	var code int
	switch mode {
	case "install", "uninstall", "resume", "tf", "part", "reinstall-part", "boot-openwrt":
		return drive(mode, svc, s, o)
	case "devices":
		code, err = devices(svc, out)
	case "check":
		code, err = check(svc, out, o.serial, o.allowUnsigned)
	case "backup":
		code, err = backup(svc, out, o.serial, o.allowUnsigned)
	}
	if err != nil {
		out.say("Fusion installer: %s", err.Error())
		return out.done("failed", exitFailed, err.Error(), map[string]any{"error_code": fault.Of(err).String()})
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

// orNull is TEXT, or nil for "" (an absent release version or signer: null in an event, "<nil>" in a line).
func orNull(text string) any {
	if text == "" {
		return nil
	}
	return text
}

// ready selects the package and probes the device for METHOD, as the installer does before planning.
func ready(svc *service.Service, out *output, serial string, allowUnsigned bool) (probe.Device, *adb.Client, error) {
	result, err := svc.SelectPackage(svc.PackageRoot, serial, allowUnsigned)
	if err != nil {
		return nil, nil, err
	}
	if signer := result.Signer; signer != "" {
		out.say("Signed by %s / 签名者：%s", signer, signer)
	} else {
		out.say("WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证")
	}
	out.say("Package / 安装包: %v (%v)", result.Profile, orNull(result.ReleaseVersion))
	out.event("package", map[string]any{"profile": result.Profile, "release_version": orNull(result.ReleaseVersion),
		"signer": orNull(result.Signer), "kernel": result.Kernel})
	selected := result.SelectionSerial
	if selected == "" {
		selected = serial
	}
	device, client, err := svc.Probe(selected, "part")
	if err != nil {
		return nil, nil, err
	}
	public := txn.Public(device)
	out.event("device", map[string]any{"device": public})
	if device.Readiness != "ready" {
		return nil, nil, fault.New(fault.Invalid, "Android is not ready (%v): finish setup, allow USB debugging and grant root, then "+
			"run again / Android 尚未就绪：请完成初始化、授权调试并授予 root 后重试", device.Readiness)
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
	out.say("Device / 设备: %v (%v), Android slot %v", device.Model, device.Profile, device.Slot)
	if warning := device.ModelMismatch; warning != nil {
		out.say("WARNING: the model differs from this package / 警告：机型与安装包不符")
	}
	inventory := device.Storage
	out.say("Storage / 存储: %v %v, userdata %s, free %s, encrypted %v", inventory.Value("STORAGE_KIND"),
		inventory.Value("DISK"), gib(device.UserdataBytes), gib(device.FreeBytes), device.Encrypted)
	if device.Existing == true {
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
		out.say("%-7s %v: verified / 已校验", product, orNull(result.ReleaseVersion))
		out.event("product", map[string]any{"product": product, "release_version": orNull(result.ReleaseVersion)})
	}
	out.say("Bundle check passed; no device was used / 安装包检查通过，未使用设备")
	return out.done("completed", exitCompleted, "", nil), nil
}

func backup(svc *service.Service, out *output, serial string, allowUnsigned bool) (int, error) {
	device, client, err := ready(svc, out, serial, allowUnsigned)
	if err != nil {
		return 0, err
	}
	record, err := svc.Store.Create(*svc.Package, *device, txn.Choices{Method: "backup"}, nil)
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
		ctx.Record.Error = map[string]any{"message": err.Error()}
		ctx.Stage("backup", "failed", nil)
		return 0, err
	}
	directory := filepath.Join(ctx.Directory(), "backup")
	ctx.Record.Result = map[string]any{"backup_directory": directory}
	if err := ctx.Stage("complete", "completed", nil); err != nil {
		return 0, err
	}
	out.say("Backups / 备份: %s", directory)
	return out.done("completed", exitCompleted, "", map[string]any{"transaction": record.ID,
		"result": map[string]any{"backup_directory": directory}}), nil
}
