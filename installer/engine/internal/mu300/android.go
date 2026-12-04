package mu300

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"os"
	"path"
	"path/filepath"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// Host is what the installation needs of the operation that runs it (the backend's GUI adapter).
type Host interface {
	// Boundary stops at a requested cancellation.
	Boundary() error
	// Stage moves the record to a running STAGE.
	Stage(stage string) error
	// Reboot records that the device restarts into the stage the installation armed (adapter.reboot).
	Reboot() error
	// Action runs one device write under the effect ledger (not repeatable once started); the effect
	// records the operation's result.
	Action(name string, op func() (any, error)) (any, error)
	// Transfer reports upload progress.
	Transfer(name string, done, total int64, since time.Time)
	// Log writes the installer's own output to the debug log.
	Log(message string)
	// ApproveModel requires the saved approval for a model that differs from the package's.
	ApproveModel(model, board, platform, name string, warning *profile.Warning) error
	// ValidatePlan stops when the actual target, data wipe, capacity or free-range start (GAPSTART, nil
	// when not checked) differs from the confirmed plan.
	ValidatePlan(target string, wipe bool, capacity int64, gapStart *int64) error
	// LegacyBackup copies the operation's verified computer backup for this installation (named after the
	// time and the CID) after checking that STORAGE is still the backed-up one; returns its folder.
	LegacyBackup(storage storage.Inventory, serial, slot string) (string, error)
	// NoteHotspot records the hotspot decision (and a generated password among the secrets).
	NoteHotspot(plan Hotspot) error
	// Saved records the resumable transaction at PATH in the operation's record (its phase; TOKEN is
	// kept out of logs).
	Saved(path, phase, token string) error
	// GenericDevice is the device identity an earlier preparation approved, nil before the first.
	GenericDevice() map[string]any
	// SetGenericDevice records the device identity of a generic payload.
	SetGenericDevice(identity map[string]any) error
	// EffectDone reports a verified effect of the record.
	EffectDone(name string) bool
	// Directory is the operation's folder (its verified backup is the folder backup in it).
	Directory() string
}

// Args are the installation's options (adapter.args_for).
type Args struct {
	Serial  string
	WifiKey string // the hotspot password: the user's with SSID, else the one the plan generated
	SSID    string // the hotspot name the user chose (D28), "" for Android's or a generated one
	APN     string // the APN the user chose (D28), "" for the SIM's default
	GrowFS  bool
	// Extensions are the extension packages the installation places in the image (D29).
	Extensions []StagedExtension
	// FormatUserdata is the confirmed plan's choice to erase Android data.
	FormatUserdata bool
	Profile        string // the package's profile ("mu300-family", "u30pro", "f50pro")
}

// Android is the selected Android device with its private staging directory (desktop/installer.py's
// Android): the plain shell or su for commands, verified chunked uploads, binary reads through the
// transport, and the run.sh wrapper for the package's device scripts.
type Android struct {
	Client *adb.Client // the operation's bound transport, root verified
	Host   Host
	Root   string // the package
	Args   Args

	Serial, Model, Profile, Slot, Linux string
	P, T, BB                            string // staging directory, its work directory, the staged busybox
	su                                  bool

	VendorChecksum string
	GenericBase    []byte
	VendorIdentity map[string]any
	Native         bool // the package writes U30 Pro / F50 Pro native boot containers

	shrinkMiB int64 // the root size an offline shrink installs, set when no free range holds it
	resuming  bool  // a resumed two-stage installation
}

func tokenHex(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

// NewAndroid selects the device, verifies su, identifies the model and Android slot and makes the
// staging directory (Android.__init__).
func NewAndroid(client *adb.Client, host Host, root string, args Args) (*Android, error) {
	a := &Android{Client: client, Host: host, Root: root, Args: args}
	out, err := client.LegacyCall(adb.LegacyTimeout, "devices", "-l")
	if err != nil {
		return nil, err
	}
	var serials []string
	for _, line := range pystr.SplitLines(adb.Decode(out)) {
		if fields := pystr.Split(line); len(fields) >= 2 && fields[1] == "device" {
			serials = append(serials, fields[0])
		}
	}
	switch {
	case args.Serial != "":
		a.Serial = args.Serial
	case len(serials) == 1:
		a.Serial = serials[0]
	default:
		return nil, fault.New(fault.Invalid, "%s", "Specify --serial; expected one online Android device: "+pyList(serials))
	}
	online := false
	for _, s := range serials {
		online = online || s == a.Serial
	}
	if !online {
		return nil, fault.New(fault.Invalid, "%s", "Android is not online: "+a.Serial)
	}
	if a.Client.Serial != a.Serial {
		return nil, fault.New(fault.Invalid, "Binary read device differs from the selected device")
	}
	id, err := a.Shell("id -u", false)
	if err != nil {
		return nil, err
	}
	if pystr.Strip(id) != "0" {
		a.su = true
		if id, err = a.Shell("id -u", true); err != nil {
			return nil, err
		}
		if pystr.Strip(id) != "0" {
			return nil, fault.New(fault.Invalid, "Grant the Android su permission and retry")
		}
	}
	model, err := a.Shell("getprop ro.product.model; getprop ro.product.device", true)
	if err != nil {
		return nil, err
	}
	platform, err := a.Shell("getprop ro.board.platform", true)
	if err != nil {
		return nil, err
	}
	names := pystr.SplitLines(pystr.Strip(model))
	first, second := "", ""
	if len(names) > 0 {
		first = names[0]
	}
	if len(names) > 1 {
		second = names[1]
	}
	name, warning := profile.Android(first, second, pystr.Strip(platform), args.Profile)
	if warning != nil {
		if err := host.ApproveModel(first, second, pystr.Strip(platform), name, warning); err != nil {
			return nil, err
		}
	}
	a.Profile, a.Model = name, pystr.Strip(model)
	slot, err := a.Shell("getprop ro.boot.slot_suffix", true)
	if err != nil {
		return nil, err
	}
	a.Slot = strings.TrimPrefix(pystr.Strip(slot), "_")
	switch a.Slot {
	case "a":
		a.Linux = "b"
	case "b":
		a.Linux = "a"
	default:
		return nil, fault.New(fault.Invalid, "Cannot identify Android slot")
	}
	a.P = "/data/local/tmp/mu300-desktop-" + tokenHex(6)
	a.T, a.BB = a.P+"/work", a.P+"/busybox"
	if _, err := a.Shell("mkdir -p "+a.T+"; chown 2000:2000 "+a.P+" "+a.T+"; chmod 700 "+a.P, true); err != nil {
		return nil, err
	}
	return a, nil
}

func pyList(items []string) string {
	quoted := make([]string, len(items))
	for i, s := range items {
		quoted[i] = pystr.Repr(s)
	}
	return "[" + strings.Join(quoted, ", ") + "]"
}

// Shell runs SCRIPT through su when ROOT (and the plain shell is not root), else the plain shell.
func (a *Android) Shell(script string, root bool) (string, error) {
	return a.Client.LegacyShell(script, root, a.su, adb.LegacyTimeout)
}

func firstField(text string) (string, error) {
	fields := pystr.Split(text)
	if len(fields) == 0 {
		return "", fault.New(fault.OutOfRange, "list index out of range")
	}
	return fields[0], nil
}

func fileDigest(name string) (string, int64, error) {
	f, err := os.Open(name)
	if err != nil {
		return "", 0, err
	}
	defer f.Close()
	h := sha256.New()
	n, err := io.Copy(h, f)
	return hex.EncodeToString(h.Sum(nil)), n, err
}

// Push uploads LOCAL as NAME in the staging directory (Android.push through the backend's push_chunks):
// the parent made private to the shell user, the file sent in verified 8 MiB chunks and checked whole.
func (a *Android) Push(local, name string) (string, error) {
	remote := a.P + "/" + name
	parent := pystr.ShlexQuote(path.Dir(remote))
	if _, err := a.Shell("mkdir -p "+parent+"; chown 2000:2000 "+parent+"; chmod 700 "+parent, true); err != nil {
		return "", err
	}
	return remote, a.pushChunks(local, remote)
}

func (a *Android) pushChunks(local, remote string) error {
	info, err := os.Stat(local)
	if err != nil {
		return err
	}
	total, since := info.Size(), time.Now()
	if _, err := a.Shell("rm -f "+pystr.ShlexQuote(remote), true); err != nil {
		return err
	}
	source, err := os.Open(local)
	if err != nil {
		return err
	}
	defer source.Close()
	temp, err := os.MkdirTemp("", "fusion-push-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(temp)
	chunkPath := filepath.Join(temp, "chunk")
	part := remote + ".upload-chunk"
	buffer := make([]byte, 8<<20)
	var done int64
	for {
		n, err := io.ReadFull(source, buffer)
		if n == 0 {
			break
		}
		if err != nil && err != io.ErrUnexpectedEOF {
			return err
		}
		if err := a.Host.Boundary(); err != nil {
			return err
		}
		chunk := buffer[:n]
		if err := os.WriteFile(chunkPath, chunk, 0o600); err != nil {
			return err
		}
		if _, err := a.Client.LegacyCall(adb.LegacyTimeout, "push", chunkPath, part); err != nil {
			return err
		}
		out, err := a.Shell("sha256sum "+pystr.ShlexQuote(part), true)
		if err != nil {
			return err
		}
		got, err := firstField(out)
		if err != nil {
			return err
		}
		sum := sha256.Sum256(chunk)
		if got != hex.EncodeToString(sum[:]) {
			return fault.New(fault.Invalid, "Transfer chunk checksum failed / 传输块校验失败")
		}
		if _, err := a.Shell("cat "+pystr.ShlexQuote(part)+" >> "+pystr.ShlexQuote(remote)+" && rm -f "+pystr.ShlexQuote(part), true); err != nil {
			return err
		}
		done += int64(n)
		a.Host.Transfer(filepath.Base(local), done, total, since)
		if n < len(buffer) {
			break
		}
	}
	out, err := a.Shell("sha256sum "+pystr.ShlexQuote(remote), true)
	if err != nil {
		return err
	}
	got, err := firstField(out)
	if err != nil {
		return err
	}
	want, _, err := fileDigest(local)
	if err != nil {
		return err
	}
	if got != want {
		return fault.New(fault.Invalid, "Transfer checksum failed / 传输校验失败")
	}
	return nil
}

// Put uploads DATA as NAME (through a temporary file named upload).
func (a *Android) Put(data []byte, name string) (string, error) {
	temp, err := os.MkdirTemp("", "fusion-put-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(temp)
	local := filepath.Join(temp, "upload")
	if err := os.WriteFile(local, data, 0o600); err != nil {
		return "", err
	}
	return a.Push(local, name)
}

// transferBudget is the installer's time limit for one pull (Android.download): slow links must not
// inherit the short metadata-read limit.
const transferBudget = 888 * time.Second

// Download writes the root COMMAND's verified binary output to DESTINATION (Android.download; EXPECTED < 0:
// unknown size, at most 16 MiB).
func (a *Android) Download(command, destination string, expected int64) error {
	if a.Client.Su == nil {
		return fault.New(fault.Invalid, "Root has not been verified / 尚未验证 root")
	}
	_, err := a.Client.PullBinaryWithin(command, destination, expected, 16<<20, transferBudget)
	return err
}

// Read is the root COMMAND's verified binary output through the transport (EXPECTED < 0: unknown size).
func (a *Android) Read(command string, expected int64) ([]byte, error) {
	directory, err := os.MkdirTemp("", "fusion-read-")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(directory)
	local := filepath.Join(directory, "read.bin")
	if err := a.Download(command, local, expected); err != nil {
		return nil, err
	}
	data, err := os.ReadFile(local)
	if err != nil {
		return nil, err
	}
	if expected >= 0 && int64(len(data)) != expected {
		return nil, fault.New(fault.Invalid, "Binary read size mismatch / 二进制读取大小不符")
	}
	return data, nil
}

// Run runs BODY as run.sh in the device's initial mount namespace with the staged busybox first on PATH
// (Android.run). With EFFECT it is that ledger effect, at the transfer_install stage.
func (a *Android) Run(body, effect string) (string, error) {
	if effect != "" {
		if err := a.Host.Stage("transfer_install"); err != nil {
			return "", err
		}
		result, err := a.Host.Action(effect, func() (any, error) { return a.Run(body, "") })
		out, _ := result.(string)
		return out, err
	}
	script := "#!/system/bin/sh\nset -eu\nP=" + a.P + "\nT=" + a.T + "\nBB=" + a.BB +
		"\nexport MU300_PAYLOAD_DIR=$P MU300_INSTALL_TMP=$T MU300_BUSYBOX=$BB MU300_KEEP_PAYLOAD=1\nmkdir -p \"$T/bin\"\n\"$BB\" --install -s \"$T/bin\"\nexport PATH=\"$T/bin:$PATH\"\n" +
		body + "\n"
	if a.VendorChecksum != "" {
		// the rootfs helper consumes the same verified private staging tree
		script = strings.Replace(script, "mkdir -p \"$T/bin\"",
			"export MU300_VENDOR_STAGE=\"$P/vendor\" MU300_VENDOR_SHA="+a.VendorChecksum+"\nmkdir -p \"$T/bin\"", 1)
	}
	remote, err := a.Put([]byte(script), "run.sh")
	if err != nil {
		return "", err
	}
	out, err := a.Shell(a.BB+" nsenter -t 1 -m "+a.BB+" sh "+remote, true)
	if err != nil {
		return "", err
	}
	a.Host.Log(out)
	return out, nil
}

// Live is the 32-byte A/B boot-control record in misc.
func (a *Android) Live() ([]byte, error) {
	data, err := a.Read("dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 2>/dev/null", -1)
	if err != nil {
		return nil, err
	}
	if len(data) != 32 {
		return nil, fault.New(fault.Invalid, "Incomplete misc read")
	}
	return data, nil
}

// Flash writes IMAGE to the Linux slot's boot and BC to misc, each read back and restored on a mismatch
// (Android._flash), as the effect boot-and-misc-<the image's SHA-256 prefix>. A native package writes
// IMAGE's native containers instead (NativeFlash, with the operation's backup).
func (a *Android) Flash(image, bc []byte) error {
	sum := sha256.Sum256(image)
	_, err := a.Host.Action("boot-and-misc-"+hex.EncodeToString(sum[:])[:16], func() (any, error) {
		if a.Native {
			return nil, a.NativeFlash(filepath.Join(a.Host.Directory(), "backup"), image, bc, NativeOptions{})
		}
		if _, err := a.Put(image, "boot-desktop.img"); err != nil {
			return nil, err
		}
		if _, err := a.Put(bc, "misc-linux.bin"); err != nil {
			return nil, err
		}
		return a.Run(`[ "$(getprop ro.boot.slot_suffix)" = "_`+a.Slot+`" ]
"$BB" sh "$P/android-bootchain.sh" sync "$T/bootchain-backup"
dev=/dev/block/by-name/boot_`+a.Linux+`
[ "$(blockdev --getsize64 "$dev")" -eq "$(stat -c %s "$P/boot-desktop.img")" ]
dd if="$dev" of="$T/boot-before.img" bs=1048576
dd if="$P/boot-desktop.img" of="$dev" bs=1048576 conv=fsync
dd if="$dev" of="$T/boot-check.img" bs=1048576
if ! cmp -s "$P/boot-desktop.img" "$T/boot-check.img"; then
    dd if="$T/boot-before.img" of="$dev" bs=1048576 conv=fsync
    dd if="$dev" of="$T/boot-check.img" bs=1048576
    cmp -s "$T/boot-before.img" "$T/boot-check.img" || echo 'BOOT RESTORE FAILED; do not switch slots'
    exit 1
fi
dd if=/dev/block/by-name/misc of="$T/misc-before.bin" bs=1 skip=2048 count=32
dd if="$P/misc-linux.bin" of=/dev/block/by-name/misc bs=1 seek=2048 conv=notrunc,fsync
dd if=/dev/block/by-name/misc of="$T/misc-check.bin" bs=1 skip=2048 count=32
if ! cmp -s "$P/misc-linux.bin" "$T/misc-check.bin"; then
    dd if="$T/misc-before.bin" of=/dev/block/by-name/misc bs=1 seek=2048 conv=notrunc,fsync
    exit 1
fi
echo 'BOOT-VERIFIED; OpenWrt selected'
`, "")
	})
	return err
}
