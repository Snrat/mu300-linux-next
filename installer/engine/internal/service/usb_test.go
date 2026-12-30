package service

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// The cases of the backend's test_usb_config.py, and when a switch counts as done. The time is synctest's: it
// passes only while prepareUSB sleeps, never while an adb runs.

// fakeUSB in the environment makes this test binary adb for the usbDevice in that file.
const fakeUSB = "FUSION_SERVICE_TEST_USB"

const usbSerial, usbBoot = "SELECTED", "same-boot"

// usbDevice is a device during the USB switch.
type usbDevice struct {
	Before string // sys.usb.config before the switch
	Drops  bool   // the link drops before setprop's exit status is back
	Root   string // what `id -u` prints, "0" when empty
	Rounds []usbRound
}

// usbRound is what one `adb devices` and the commands after it find; the last round repeats.
type usbRound struct {
	Devices             string // the listed devices, a line each
	Broken              bool   // the link drops under the command
	Config, State, Boot string
}

// answerUSB is adb for the device in the file STATE; every command is logged next to it.
func answerUSB(state string, args []string) int {
	var d usbDevice
	raw, err := os.ReadFile(state)
	if err == nil {
		err = json.Unmarshal(raw, &d)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	command := args[len(args)-1]
	if args[0] == "devices" {
		command = "devices"
	}
	log, _ := os.OpenFile(state+".log", os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	fmt.Fprintf(log, "%q\n", command)
	log.Close()
	raw, _ = os.ReadFile(state + ".log")
	var now usbRound
	if n := min(strings.Count(string(raw), "\"devices\"\n"), len(d.Rounds)); n > 0 {
		now = d.Rounds[n-1]
	}
	dropped := func() int {
		fmt.Fprintln(os.Stderr, "error: device '"+usbSerial+"' not found")
		return 1
	}
	switch {
	case command == "devices":
		fmt.Printf("List of devices attached\n%s\n", now.Devices)
	case strings.Contains(command, "setprop "):
		if d.Drops {
			return dropped()
		}
	case strings.Contains(command, "printf "):
		if now.Broken {
			return dropped()
		}
		fmt.Printf("CONFIG=%s\nSTATE=%s\nBOOT=%s\n", now.Config, now.State, now.Boot)
	case strings.Contains(command, "getprop sys.usb.config"):
		fmt.Println(d.Before)
	case strings.Contains(command, "id -u"):
		if d.Root == "" {
			d.Root = "0"
		}
		fmt.Println(d.Root)
	default:
		return 1
	}
	return 0
}

func TestMain(m *testing.M) {
	if state := os.Getenv(fakeUSB); state != "" {
		os.Exit(answerUSB(state, os.Args[1:]))
	}
	os.Exit(m.Run())
}

// usbRun is what one prepareUSB did.
type usbRun struct {
	notices  []string
	commands []string
	took     time.Duration
	err      error
}

// count is the number of commands that contain TEXT.
func (r usbRun) count(text string) int {
	n := 0
	for _, command := range r.commands {
		if strings.Contains(command, text) {
			n++
		}
	}
	return n
}

// attach is an adb client for D, and the commands it got so far.
func (d usbDevice) attach(t *testing.T) (*adb.Client, func() []string) {
	t.Helper()
	state := filepath.Join(t.TempDir(), "device.json")
	raw, err := json.Marshal(d)
	if err == nil {
		err = os.WriteFile(state, raw, 0o600)
	}
	exe, failed := os.Executable()
	if err = errors.Join(err, failed); err != nil {
		t.Fatal(err)
	}
	t.Setenv(fakeUSB, state)
	t.Setenv("GORACE", "atexit_sleep_ms=0") // with -race every adb would wait a second before it exits
	su := "su"
	return &adb.Client{Exe: exe, Serial: usbSerial, Su: &su}, func() []string {
		raw, _ := os.ReadFile(state + ".log")
		return strings.Split(strings.TrimSpace(string(raw)), "\n")
	}
}

// prepare runs prepareUSB on D; BOUNDARY gets the number of the call, nil never stops.
func (d usbDevice) prepare(t *testing.T, bootID string, boundary func(call int) error) usbRun {
	t.Helper()
	client, commands := d.attach(t)
	var run usbRun
	synctest.Test(t, func(t *testing.T) {
		calls, started := 0, time.Now()
		run.err = prepareUSB(client, bootID, func(code string) { run.notices = append(run.notices, code) }, func() error {
			calls++
			if boundary == nil {
				return nil
			}
			return boundary(calls)
		})
		run.took = time.Since(started)
	})
	run.commands = commands()
	return run
}

const ready = usbSerial + "\tdevice"

// answers is a round in which the device answers with these properties.
func answers(config, state string) usbRound {
	return usbRound{Devices: ready, Config: config, State: state, Boot: usbBoot}
}

var (
	oldLink = answers("rndis,adb", "rndis,mtp,adb") // setprop is done, Android has not switched yet
	newLink = answers("rndis,adb", "rndis,adb")
	gone    = usbRound{}
)

// want checks a finished switch: ready after ROUNDS rounds, with a single write.
func (r usbRun) want(t *testing.T, name string, rounds int) {
	t.Helper()
	if r.err != nil || !reflect.DeepEqual(r.notices, []string{"usb_preparing", "usb_ready"}) {
		t.Errorf("%s: %v, notices %q", name, r.err, r.notices)
	}
	if n := r.count("setprop "); n != 1 {
		t.Errorf("%s: %d writes", name, n)
	}
	if n := r.count("devices"); n != rounds {
		t.Errorf("%s: ready after %d rounds (%v), want %d", name, n, r.took, rounds)
	}
}

// refused checks a switch that stopped with TEXT after WRITES writes.
func (r usbRun) refused(t *testing.T, name, text string, writes int) {
	t.Helper()
	if fault.Of(r.err) != fault.USBPreparation || !strings.Contains(r.err.Error(), text) {
		t.Errorf("%s: %v, want %q", name, r.err, text)
	}
	if n := r.count("setprop "); n != writes {
		t.Errorf("%s: %d writes, want %d", name, n, writes)
	}
	if writes > 0 && !reflect.DeepEqual(r.notices, []string{"usb_preparing", "usb_prepare_failed"}) {
		t.Errorf("%s: notices %q", name, r.notices)
	}
}

func TestWithoutMTP(t *testing.T) {
	for value, want := range map[string]string{
		"rndis,mtp,adb": "rndis,adb", "mtp,ecm,adb": "ecm,adb", "ncm,mtp,adb": "ncm,adb",
		"diag,serial_cdev,mtp,adb": "diag,serial_cdev,adb", "mtp,adb": "adb", "mtp": "adb", "ecm,mtp": "ecm,adb",
		" mtp, ecm, adb\n": "ecm,adb", "ecm,MTP,adb": "ecm,adb",
		"rndis,adb": "", "ecm,adb": "", "ncm,diag,adb": "", "adb": "",
	} {
		if got, err := withoutMTP(value); err != nil || got != want {
			t.Errorf("%q: got %q, %v, want %q", value, got, err, want)
		}
	}
	for _, value := range []string{"", "mtp,,adb", "mtp;reboot", "mtp,$(reboot)", "none,mtp,adb", strings.Repeat("x", 256)} {
		if got, err := withoutMTP(value); fault.Of(err) != fault.USBPreparation {
			t.Errorf("%q: got %q, %v", value, got, err)
		}
	}
}

func TestSameFunctions(t *testing.T) {
	for value, want := range map[string]bool{
		"rndis,adb": true, "adb,rndis": true, " ADB, rndis\n": true,
		"": false, "none": false, "adb": false, "mtp,adb": false, "rndis,mtp,adb": false,
	} {
		if got := sameFunctions(value, "rndis,adb"); got != want {
			t.Errorf("%q: got %v", value, got)
		}
	}
}

func TestUSBIsLeftAlone(t *testing.T) {
	stop := func() error { return nil }
	notify := func(code string) { t.Errorf("notice %s", code) }
	// None of these connections may cost a command: this adb does not exist.
	for _, serial := range []string{"", "192.0.2.1:5555", "[::1]:5555", "adb-device._adb-tls-connect._tcp"} {
		if err := prepareUSB(&adb.Client{Exe: "no-such-adb", Serial: serial}, usbBoot, notify, stop); err != nil {
			t.Errorf("%q: %v", serial, err)
		}
	}
	if err := prepareUSB(&adb.Client{Exe: "no-such-adb", Serial: usbSerial}, usbBoot, notify, stop); fault.Of(err) != fault.USBPreparation {
		t.Errorf("without root: %v", err)
	}
	run := usbDevice{Before: "ecm,adb"}.prepare(t, usbBoot, nil)
	if run.err != nil || len(run.commands) != 1 || run.notices != nil {
		t.Errorf("no MTP: %v, commands %q, notices %q", run.err, run.commands, run.notices)
	}
	usbDevice{Before: "mtp;reboot"}.prepare(t, usbBoot, nil).refused(t, "invalid property", "Invalid USB composition", 0)
	usbDevice{Before: "mtp,adb"}.prepare(t, "", nil).refused(t, "unknown boot", "Cannot verify device identity", 0)
}

func TestUSBReconnection(t *testing.T) {
	for _, drops := range []bool{false, true} {
		d := usbDevice{Before: "rndis,mtp,adb", Drops: drops, Rounds: []usbRound{gone, {Devices: "OTHER\tdevice"},
			{Devices: usbSerial + "\toffline"}, {Devices: usbSerial + "\tunauthorized"}, newLink}}
		run := d.prepare(t, usbBoot, nil)
		run.want(t, fmt.Sprintf("setprop drops %v", drops), 6)
		if n := run.count("setprop sys.usb.config rndis,adb'"); n != 1 {
			t.Errorf("setprop drops %v: commands %q", drops, run.commands)
		}
	}
	run := usbDevice{Before: "rndis,mtp,adb", Rounds: []usbRound{{Devices: ready, Broken: true}, answers("", ""), newLink}}.
		prepare(t, usbBoot, nil)
	run.want(t, "empty properties after a broken command", 3)
	run = usbDevice{Before: "rndis,mtp,adb", Rounds: []usbRound{answers("adb,rndis", "ADB,rndis")}}.prepare(t, usbBoot, nil)
	run.want(t, "reordered functions", 2)
}

// setprop only queues the switch: the old link still answers for a while.
func TestUSBOldLinkIsNotReady(t *testing.T) {
	for name, c := range map[string]struct {
		rounds []usbRound
		want   int
	}{
		"drops after the second round": {[]usbRound{oldLink, oldLink, gone, gone, newLink}, 6},
		"drops under a command":        {[]usbRound{oldLink, oldLink, {Devices: ready, Broken: true}, newLink}, 5},
		"comes back with MTP":          {[]usbRound{oldLink, oldLink, oldLink, gone, answers("rndis,mtp,adb", "rndis,mtp,adb")}, 6},
		"switches between two rounds":  {[]usbRound{oldLink, newLink}, 3},
	} {
		usbDevice{Before: "rndis,mtp,adb", Rounds: c.rounds}.prepare(t, usbBoot, nil).want(t, name, c.want)
	}
}

// MTP that stays and properties that lag never block a working ADB: without any sign of the switch it is ready
// once five seconds passed.
func TestUSBStaleProperties(t *testing.T) {
	for name, c := range map[string]struct {
		round usbRound
		took  time.Duration
	}{
		"MTP stays":           {answers("rndis,mtp,adb", "rndis,mtp,adb"), 5 * time.Second},
		"no properties":       {answers("", ""), 5 * time.Second},
		"MTP stays in config": {answers("mtp,adb", "rndis,adb"), 500 * time.Millisecond},
		"other config":        {answers("rndis", "rndis,adb"), 500 * time.Millisecond},
	} {
		run := usbDevice{Before: "rndis,mtp,adb", Rounds: []usbRound{c.round}}.prepare(t, usbBoot, nil)
		run.want(t, name, int(c.took/(500*time.Millisecond))+1)
		if run.took != c.took {
			t.Errorf("%s: took %v, want %v", name, run.took, c.took)
		}
	}
	for _, network := range []string{"ecm", "ncm", "rndis", "vendor_network"} {
		target := network + ",diag,adb"
		run := usbDevice{Before: network + ",diag,mtp,adb", Rounds: []usbRound{answers(target, target)}}.prepare(t, usbBoot, nil)
		run.want(t, network, 2)
		if run.count("setprop sys.usb.config "+target+"'") != 1 {
			t.Errorf("%s: commands %q", network, run.commands)
		}
	}
}

func TestUSBRefused(t *testing.T) {
	// Each round takes 20 more seconds here, so that the two minutes are over soon.
	slow := func(int) error { time.Sleep(20 * time.Second); return nil }
	run := usbDevice{Before: "mtp,adb", Rounds: []usbRound{{Devices: "OTHER\tdevice"}}}.prepare(t, usbBoot, slow)
	run.refused(t, "another device", "timed out", 1)
	if run.count("printf ") != 0 {
		t.Errorf("another device: commands %q", run.commands)
	}
	usbDevice{Before: "mtp,adb", Rounds: []usbRound{{Devices: ready, State: "adb"}}}.prepare(t, usbBoot, slow).
		refused(t, "no boot ID", "timed out", 1)
	usbDevice{Before: "mtp,adb", Rounds: []usbRound{gone, {Devices: ready, State: "adb", Boot: "other-boot"}}}.prepare(t, usbBoot, nil).
		refused(t, "another boot", "Device rebooted or changed", 1)
	usbDevice{Before: "mtp,adb", Root: "2000", Rounds: []usbRound{answers("adb", "adb")}}.prepare(t, usbBoot, nil).
		refused(t, "no root", "Root is unavailable", 1)
}

func TestUSBCancelled(t *testing.T) {
	cancelled := errors.New("cancelled")
	for call, writes := range map[int]int{1: 0, 2: 0, 3: 1, 5: 1} {
		run := usbDevice{Before: "rndis,mtp,adb", Rounds: []usbRound{gone}}.prepare(t, usbBoot, func(n int) error {
			if n == call {
				return cancelled
			}
			return nil
		})
		if run.err != cancelled || run.count("setprop ") != writes {
			t.Errorf("at call %d: %v, %d writes, want %d", call, run.err, run.count("setprop "), writes)
		}
		if call > 1 && !reflect.DeepEqual(run.notices, []string{"usb_preparing", "usb_prepare_failed"}) {
			t.Errorf("at call %d: notices %q", call, run.notices)
		}
	}
}

// prepareTransport switches once in each Android boot, and never while a maintenance writer or another device is
// in its place.
func TestPrepareTransport(t *testing.T) {
	client, commands := usbDevice{Before: "ecm,adb"}.attach(t)
	s := &Service{}
	s.run.client, s.run.usbPrepared = client, map[string]bool{}
	device := func(boot, cid string) *txn.Device {
		return &txn.Device{Serial: usbSerial, BootID: boot, CID: cid, Profile: "test", Slot: "b"}
	}
	r := &txn.Record{Device: *device(usbBoot, "storage"), Stage: "backup"}
	ctx := &txn.Context{Record: r}
	step := func(name string, d *txn.Device, want int) {
		t.Helper()
		if err := s.prepareTransport(ctx, d); err != nil {
			t.Errorf("%s: %v", name, err)
		}
		run := usbRun{commands: commands()}
		if n := run.count("getprop sys.usb.config"); n != want {
			t.Errorf("%s: read the USB composition %d times, want %d", name, n, want)
		}
	}
	if err := s.prepareTransport(ctx, device(usbBoot, "other")); fault.Of(err) != fault.Recovery {
		t.Errorf("another storage: %v", err)
	}
	for _, stage := range []string{"openwrt_boot", "verify_capacity", "uninstall_offline", "expand_offline", "verify_android"} {
		r.Stage = stage
		step(stage, device(usbBoot, "storage"), 0)
	}
	r.Stage = "backup"
	for _, state := range []string{"started", "gpt-committed"} {
		r.OnlineShrink = &txn.OnlineShrink{State: state}
		step("online shrink "+state, device(usbBoot, "storage"), 0)
	}
	r.OnlineShrink, r.Unsafe = nil, true
	step("unsafe", device(usbBoot, "storage"), 0)
	r.Unsafe = false
	step("first", device(usbBoot, "storage"), 1)
	step("again", device(usbBoot, "storage"), 1)
	step("next boot", device("next-boot", "storage"), 2)
}
