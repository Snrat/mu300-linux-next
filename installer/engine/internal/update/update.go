// Package update updates or rolls back an installed MU300 Fusion device over SSH: tools/fusion_remote.py.
//
// --update puts only the device model's files of the signed bundle in a small ZIP, uploads it with the
// bundle's own device updater (fusion-update) to the Linux partition, and runs `fusion-update apply
// --bundle ZIP --reboot` there in the background; extension packages given here are uploaded too. It
// follows the device's status until the device restarts, then reads the new version. --rollback runs
// `fusion-update rollback --reboot` the same way. Nothing on the device changes before the user types yes,
// and the device verifies everything again itself.
//
// Unlike R2, the updater uploaded is checked against the digests the signed catalog lists for it (contract
// D25): the bundle's fusion-update/ folder is not otherwise covered by the signature.
package update

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"
	"unicode"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/bundle"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/decimal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fusionver"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
)

const (
	Disk        = "/mnt/mu300-disk"
	State       = Disk + "/.fusion-update"
	Upload      = State + "/upload"
	UpdaterDir  = Upload + "/updater"
	Log         = Upload + "/remote.log"
	Extensions  = Upload + "/extensions"
	DefaultHost = "192.168.77.1"
	spare       = 1600 << 20 // the device needs about 1.5 GB besides the upload
)

// UpdaterFiles are the device updater's files, in upload order (fusion_remote.UPDATER_FILES).
var UpdaterFiles = []string{"fusion-update", "mu300-update", "fusion_update.py", "fusion_signature.py",
	"fusion_index.py", "fusion_components.py", "fusion_extensions.py", "extension.py", "fusion-signers"}

// ErrDeclined is the user's no: nothing on the device was changed.
var ErrDeclined = errors.New("cancelled; nothing was changed")

func remoteError(format string, args ...any) error {
	return fault.New(fault.Remote, "%s", fmt.Sprintf(format, args...))
}

// File is one file of the device updater.
type File struct {
	Name string
	Data []byte
}

// LoadUpdater reads the bundle's fusion-update/ files and checks each against the signed catalog's list.
func LoadUpdater(open bundle.Opener, catalog *bundle.Catalog) ([]File, error) {
	listed, ok := catalog.Updater()
	if !ok || len(listed) != len(UpdaterFiles) {
		return nil, fault.New(fault.Invalid, "this bundle's signed catalog does not list its device updater (fusion-update/); "+
			"update with a newer Fusion bundle / 包的签名目录没有列出设备端更新程序，请用更新的 Fusion 包")
	}
	var files []File
	for _, name := range UpdaterFiles {
		want, ok := listed[name]
		if !ok {
			return nil, fault.New(fault.Invalid, "this bundle's signed catalog does not list fusion-update/%s / 签名目录缺少 fusion-update/%s", name, name)
		}
		r, err := open("fusion-update/"+name, 16<<20)
		if err != nil {
			return nil, fault.New(fault.Invalid, "fusion-update/%s is missing; extract the whole Fusion ZIP again", name)
		}
		data, err := io.ReadAll(io.LimitReader(r, 16<<20+1))
		r.Close()
		if err != nil {
			return nil, err
		}
		if sum := sha256.Sum256(data); hex.EncodeToString(sum[:]) != want {
			return nil, fault.New(fault.Invalid, "fusion-update/%s differs from the signed catalog; extract the whole Fusion ZIP again / "+
				"fusion-update/%s 与签名目录不符，请重新完整解压", name, name)
		}
		files = append(files, File{name, data})
	}
	return files, nil
}

// Bundle is what --update sends: the signed catalog, its exact bytes and signature, and the allowed-signers
// list written next to them in the ZIP (the device checks the catalog with its own uploaded list).
type Bundle struct {
	Open    bundle.Opener
	Catalog *bundle.Catalog
	Raw     []byte
	Armored string
	Signers string
	Signer  string
}

// Session is one --update or --rollback.
type Session struct {
	Host     string
	Password func(prompt string) (string, error) // FUSION_ANS_SSH_PASSWORD
	Confirm  func(prompt string) (string, error) // FUSION_ANS_CONFIRM
	Attempts int                                 // password tries: 3 interactive, 1 with answers
	Open     func(password string) (Conn, error)
	Say      func(line string)
	Sleep    func(time.Duration)
	Now      func() time.Time
	TempDir  string // where the model ZIP is prepared ("": the system's)
}

func (s *Session) say(format string, args ...any) { s.Say(fmt.Sprintf(format, args...)) }

func authFailure(err error) bool {
	kind := fault.Of(err)
	return kind == fault.Authentication || kind == fault.Permission
}

// connect is fusion_remote.connect: a wrong password is asked again (ATTEMPTS tries), anything else stops.
func (s *Session) connect() (Conn, string, error) {
	attempts := max(s.Attempts, 1)
	for attempt := range attempts {
		password, err := s.Password(fmt.Sprintf("SSH password of root@%s / %s 的 root 密码: ", s.Host, s.Host))
		if err != nil {
			return nil, "", err
		}
		conn, err := s.Open(password)
		if err == nil {
			return conn, password, nil
		}
		if !authFailure(err) || attempt == attempts-1 {
			return nil, "", remoteError("cannot log in to %s: %s / 无法登录 %s", s.Host, err.Error(), s.Host)
		}
		s.say("Wrong password, try again / 密码错误，请重试")
	}
	return nil, "", remoteError("cannot log in to %s", s.Host)
}

func clip(text string, n int) string {
	runes := []rune(text)
	if len(runes) > n {
		runes = runes[:n]
	}
	return string(runes)
}

func checked(c Conn, command, what string) (string, error) {
	status, out, errText, err := c.Run(command)
	if err != nil {
		return "", err
	}
	if status != 0 {
		detail := errText
		if detail == "" {
			detail = out
		}
		return "", remoteError("%s failed on the device: %s", what, clip(strings.TrimSpace(detail), 400))
	}
	return out, nil
}

func pyText(v any) string {
	switch x := v.(type) {
	case nil:
		return "None"
	case string:
		return x
	case bool:
		if x {
			return "True"
		}
		return "False"
	case json.Number:
		return x.String()
	}
	data, _ := json.Marshal(v)
	return string(data)
}

// decodeObject is json.loads of a JSON object (numbers kept as written), nothing after it but space.
func decodeObject(text string) (map[string]any, bool) {
	decoder := json.NewDecoder(strings.NewReader(text))
	decoder.UseNumber()
	var parsed map[string]any
	if decoder.Decode(&parsed) != nil || parsed == nil {
		return nil, false
	}
	var rest json.RawMessage
	if decoder.Decode(&rest) != io.EOF {
		return nil, false
	}
	return parsed, true
}

func firstField(text, what string) (string, error) {
	fields := strings.Fields(text)
	if len(fields) == 0 {
		return "", fault.New(fault.OutOfRange, "list index out of range")
	}
	return fields[0], nil
}

// device is fusion_remote.device: the profile, private version and free KiB of the running Fusion system.
func device(c Conn) (any, string, int64, error) {
	out, err := checked(c, "cat /etc/mu300/release.json", "reading the installed release")
	if err != nil {
		return nil, "", 0, err
	}
	record, ok := decodeObject(out)
	if !ok {
		return nil, "", 0, fault.New(fault.Invalid, "the installed release record is not a JSON object")
	}
	if _, err := checked(c, "test -d "+Disk+"/openwrt", "finding the Linux partition"); err != nil {
		return nil, "", 0, err
	}
	out, err = checked(c, "df -k "+Disk+" | awk 'NR==2 {print $4}'", "reading free space")
	if err != nil {
		return nil, "", 0, err
	}
	field, err := firstField(out, "free space")
	if err != nil {
		return nil, "", 0, err
	}
	free, err := decimal.Int(field)
	if err != nil {
		return nil, "", 0, err
	}
	private, _ := record["private_version"].(string)
	if private == "" {
		image, _ := record["image_version"].(string)
		_, private, _ = strings.Cut(image, "-")
	}
	return record["profile"], private, free, nil
}

// modelZip is fusion_remote.model_zip: the catalog, its signature, the signers and only PROFILE's
// components, stored.
func modelZip(b *Bundle, profile, target string) error {
	product := b.Catalog.Products[profile]
	set := map[string]bool{}
	for _, f := range product.Files {
		set[f.SHA256] = true
	}
	for _, p := range product.RootFSParts {
		set[p] = true
	}
	wanted := make([]string, 0, len(set))
	for sha := range set {
		wanted = append(wanted, sha)
	}
	sort.Strings(wanted)
	f, err := os.OpenFile(target, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()
	w := zip.NewWriter(f)
	stamp := time.Date(1980, 1, 1, 0, 0, 0, 0, time.UTC)
	member := func(name string) (io.Writer, error) {
		return w.CreateHeader(&zip.FileHeader{Name: name, Method: zip.Store, Modified: stamp})
	}
	for _, item := range [][2]string{{bundle.CatalogName, string(b.Raw)}, {"fusion-bundle.json.sig", b.Armored},
		{"fusion-signers", b.Signers}} {
		out, err := member(item[0])
		if err != nil {
			return err
		}
		if _, err := io.WriteString(out, item[1]); err != nil {
			return err
		}
	}
	for _, sha := range wanted {
		size := b.Catalog.Components[sha]
		r, err := b.Open("components/"+sha, size)
		if err != nil {
			return fault.New(fault.Invalid, "Missing or invalid Fusion bundle member: components/%s", sha)
		}
		out, err := member("components/" + sha)
		if err != nil {
			r.Close()
			return err
		}
		digest := sha256.New()
		_, err = io.Copy(io.MultiWriter(out, digest), r)
		r.Close()
		if err != nil {
			return err
		}
		if hex.EncodeToString(digest.Sum(nil)) != sha {
			return remoteError("bundle component %s is damaged; extract the ZIP again", sha)
		}
	}
	if err := w.Close(); err != nil {
		return err
	}
	return f.Close()
}

func sha256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func sha256File(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	digest := sha256.New()
	if _, err := io.Copy(digest, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(digest.Sum(nil)), nil
}

func putFile(c Conn, local, remote string) error {
	f, err := os.Open(local)
	if err != nil {
		return err
	}
	defer f.Close()
	return c.Put(f, remote)
}

// uploadUpdater is fusion_remote.upload_updater: every file is compared on the device before anything runs.
func uploadUpdater(c Conn, files []File) error {
	if _, err := checked(c, "rm -rf "+Upload+" && mkdir -p "+UpdaterDir, "preparing the upload folder"); err != nil {
		return err
	}
	for _, f := range files {
		if err := c.Put(strings.NewReader(string(f.Data)), UpdaterDir+"/"+f.Name); err != nil {
			return err
		}
	}
	paths := make([]string, len(files))
	for i, f := range files {
		paths[i] = sh.Quote(UpdaterDir + "/" + f.Name)
	}
	sums, err := checked(c, "sha256sum "+strings.Join(paths, " "), "checking the updater upload")
	if err != nil {
		return err
	}
	found := map[string]string{}
	for _, line := range sh.Lines(sums) {
		if strings.TrimSpace(line) == "" {
			continue
		}
		fields := strings.FieldsFunc(line, unicode.IsSpace)
		if len(fields) < 2 {
			return fault.New(fault.OutOfRange, "list index out of range")
		}
		sum := fields[0]
		rest := strings.TrimLeftFunc(strings.TrimPrefix(strings.TrimLeftFunc(line, unicode.IsSpace), sum), unicode.IsSpace)
		found[strings.TrimSpace(rest)] = sum
	}
	for _, f := range files {
		if found[UpdaterDir+"/"+f.Name] != sha256Hex(f.Data) {
			return remoteError("the updater file %s arrived damaged; run the command again", f.Name)
		}
	}
	_, err = checked(c, "chmod 755 "+UpdaterDir+"/fusion-update "+UpdaterDir+"/fusion_update.py", "preparing the updater")
	return err
}

// deviceTime is the device's own clock: its status times are compared with it, never with this computer's.
func deviceTime(c Conn) (int64, error) {
	out, err := checked(c, "date +%s", "reading the device clock")
	if err != nil {
		return 0, err
	}
	field, err := firstField(out, "clock")
	if err != nil {
		return 0, err
	}
	return decimal.Int(field)
}

func start(c Conn, arguments string) error {
	environment := "FUSION_UPDATE_LIB=" + UpdaterDir + " MU300_UPDATE_LIB=" + UpdaterDir + "/mu300-update"
	inner := "exec </dev/null >>" + Log + " 2>&1; " + environment + " sh " + UpdaterDir + "/fusion-update " + arguments
	_, err := checked(c, "setsid sh -c "+sh.Quote(inner)+" >/dev/null 2>&1 &", "starting fusion-update")
	return err
}

// statusTime is the status's "time": the whole seconds fusion-update wrote ($(date +%s)).
func statusTime(v any) (int64, error) {
	n, _ := v.(json.Number)
	at, err := n.Int64()
	if err != nil {
		return 0, fault.New(fault.Invalid, "The update status has no valid time / 更新状态的时间无效: %v", v)
	}
	return at, nil
}

// follow is fusion_remote.follow: the final status of OPERATION started at SINCE; nil when the device
// went away (restarting).
func (s *Session) follow(c Conn, operation string, since int64) (map[string]any, error) {
	last := ""
	deadline := s.Now().Add(time.Hour)
	for s.Now().Before(deadline) {
		s.Sleep(2 * time.Second)
		status, out, _, err := c.Run("cat " + State + "/status.json 2>/dev/null")
		if err != nil {
			return nil, nil // the connection drops when the device restarts
		}
		state := map[string]any{}
		if status == 0 && strings.TrimSpace(out) != "" {
			if parsed, ok := decodeObject(out); ok {
				state = parsed
			}
		}
		if op, _ := state["operation"].(string); op != operation {
			continue
		}
		when, present := state["time"]
		if !present {
			when = json.Number("0")
		}
		at, err := statusTime(when)
		if err != nil {
			return nil, err
		}
		if at < since {
			continue
		}
		message, present := state["message"]
		if !present {
			message = ""
		}
		line := "  " + pyText(state["stage"]) + ": " + pyText(message)
		if line != last {
			s.Say(line)
			last = line
		}
		if result, _ := state["result"].(string); result == "done" || result == "failed" {
			return state, nil
		}
	}
	return nil, remoteError("the device did not finish in an hour; its record is in %s", State)
}

// reconnect is the same login once the device is back (a restarted update keeps the password). A device
// presenting another host key stops at once (contract D7).
func (s *Session) reconnect(password string) (Conn, error) {
	s.say("Waiting for the device to restart / 等待设备重启…")
	s.Sleep(20 * time.Second)
	for range 60 {
		c, err := s.Open(password)
		if err == nil {
			return c, nil
		}
		if fault.Of(err) == fault.Recovery {
			return nil, remoteError("%s; the device ran the operation and restarted before this, check it with its "+
				"web page / 设备已执行操作并重启，请用网页检查", err.Error())
		}
		s.Sleep(10 * time.Second)
	}
	return nil, remoteError("the device did not come back over SSH in ten minutes; check it with its web page")
}

func (s *Session) confirm(lines []string) (bool, error) {
	for _, line := range lines {
		s.Say(line)
	}
	answer, err := s.Confirm("Type yes to start / 输入 yes 开始: ")
	if err != nil {
		return false, err
	}
	return strings.TrimSpace(answer) == "yes", nil
}

// Update is fusion_remote.update. EXTENSIONS are extension package files for the new system (the device
// checks them). A bundle is refused before anything is read from the device (D66): the device takes a
// package of each extension it has, so a bundle is for installations, where one of its packages is chosen.
func (s *Session) Update(b *Bundle, updater []File, extensions []string) error {
	names := make([]string, len(extensions))
	seen := map[string]bool{}
	for i, path := range extensions {
		names[i] = filepath.Base(path)
		if extension.IsBundle(path) {
			return remoteError("%s is an extension bundle; --update takes extension packages (*.fusion-ext.zip): the device "+
				"installs its extensions again, and fetches a package it lacks from the catalog / %s 是扩展合集，--update 只接受"+
				"单个扩展包：设备会重新安装已装的扩展，缺少的包从扩展索引下载", names[i], names[i])
		}
		if seen[names[i]] {
			return remoteError("two extension packages have the same file name")
		}
		seen[names[i]] = true
	}
	c, password, err := s.connect()
	if err != nil {
		return err
	}
	version := b.Catalog.Version
	err = func() error {
		defer c.Close()
		profileValue, private, free, err := device(c)
		if err != nil {
			return err
		}
		profile, isText := profileValue.(string)
		if _, ok := b.Catalog.Products[profile]; !isText || !ok {
			return remoteError("this bundle has no image for the device model %s", pyText(profileValue))
		}
		installed, err := fusionver.ReleaseVersion(private)
		if err != nil {
			return err
		}
		next, err := fusionver.VersionKey(version)
		if err != nil {
			return err
		}
		current, err := fusionver.VersionKey(installed)
		if err != nil {
			return err
		}
		if next.Compare(current) <= 0 {
			return remoteError("%s is not newer than the installed %s; use --rollback to go back", version, installed)
		}
		folder, err := os.MkdirTemp(s.TempDir, "fusion-update-")
		if err != nil {
			return err
		}
		defer os.RemoveAll(folder)
		name := fmt.Sprintf("MU300-%s-%s.zip", version, profile)
		target := filepath.Join(folder, name)
		s.say("Preparing the %s files of %s / 正在准备本机型文件…", profile, version)
		if err := modelZip(b, profile, target); err != nil {
			return err
		}
		info, err := os.Stat(target)
		if err != nil {
			return err
		}
		size := info.Size()
		for _, path := range extensions {
			info, err := os.Stat(path)
			if err != nil {
				return err
			}
			size += info.Size()
		}
		if free*1024 < size+spare {
			return remoteError("not enough free space on the Linux partition (the upload plus about 1.5 GB)")
		}
		lines := []string{
			fmt.Sprintf("Device / 设备: root@%s · %s", s.Host, profile),
			fmt.Sprintf("Installed / 当前版本: %s", installed),
			fmt.Sprintf("Update to / 升级到: %s (signed by %s, upload %d MiB)", version, b.Signer, size>>20),
		}
		if len(names) > 0 {
			lines = append(lines, "Extension packages for the new system / 给新系统的扩展包: "+strings.Join(names, ", "))
		}
		lines = append(lines, "Settings, accounts, vendor files and your packages are kept, installed extensions are "+
			"installed again; the old system stays for --rollback. The device restarts when it is done. / "+
			"设置、账号、厂商文件和自装软件包会保留，已装扩展会重新安装；旧系统保留可回退；完成后设备会重启。")
		ok, err := s.confirm(lines)
		if err != nil {
			return err
		}
		if !ok {
			s.say("Cancelled; nothing was changed / 已取消，设备未改动")
			return ErrDeclined
		}
		if err := uploadUpdater(c, updater); err != nil {
			return err
		}
		remoteZip := Upload + "/" + name
		if err := putFile(c, target, remoteZip); err != nil {
			return err
		}
		out, err := checked(c, "sha256sum "+remoteZip, "checking the upload")
		if err != nil {
			return err
		}
		local, err := sha256File(target)
		if err != nil {
			return err
		}
		if field, err := firstField(out, "upload"); err != nil {
			return err
		} else if field != local {
			return remoteError("the upload arrived damaged; run --update again")
		}
		arguments := ""
		if len(extensions) > 0 {
			if _, err := checked(c, "mkdir -p "+Extensions, "preparing the upload folder"); err != nil {
				return err
			}
		}
		for i, path := range extensions {
			if err := putFile(c, path, Extensions+"/"+names[i]); err != nil {
				return err
			}
			out, err := checked(c, "sha256sum "+Extensions+"/"+sh.Quote(names[i]), "checking the upload")
			if err != nil {
				return err
			}
			local, err := sha256File(path)
			if err != nil {
				return err
			}
			if field, err := firstField(out, "upload"); err != nil {
				return err
			} else if field != local {
				return remoteError("the upload arrived damaged; run --update again")
			}
			arguments += " --extension " + sh.Quote(Extensions+"/"+names[i])
		}
		since, err := deviceTime(c)
		if err != nil {
			return err
		}
		if err := start(c, "apply --bundle "+remoteZip+arguments+" --reboot"); err != nil {
			return err
		}
		s.say("Installing on the device; keep it powered / 正在设备上安装，请保持供电")
		state, err := s.follow(c, "apply", since)
		if err != nil {
			return err
		}
		if result, _ := state["result"].(string); state != nil && result == "failed" {
			_, log, _, _ := c.Run("tail -n 20 " + Log)
			return remoteError("the device stopped: %s; nothing was switched unless it says so. Its record: %s/status.json and %s\n%s",
				pyText(state["message"]), State, Log, log)
		}
		return nil
	}()
	if err != nil {
		return err
	}
	c, err = s.reconnect(password)
	if err != nil {
		return err
	}
	err = func() error {
		defer c.Close()
		_, private, _, err := device(c)
		if err != nil {
			return err
		}
		if !strings.HasPrefix(private, version+"-r") {
			return remoteError("the device runs %s after the restart, not %s; it may have fallen back - check it before "+
				"anything else", private, version)
		}
		_, err = checked(c, "rm -rf "+Upload, "removing the upload")
		return err
	}()
	if err != nil {
		return err
	}
	s.say("Updated to %s / 已升级到 %s", version, version)
	return nil
}

// Rollback is fusion_remote.rollback.
func (s *Session) Rollback(updater []File) error {
	c, password, err := s.connect()
	if err != nil {
		return err
	}
	err = func() error {
		defer c.Close()
		_, private, _, err := device(c)
		if err != nil {
			return err
		}
		status, out, _, err := c.Run("test -s " + State + "/rollback/plan.json && test -d " + Disk + "/openwrt.old && " +
			"cat " + Disk + "/openwrt.old/etc/mu300/image-version")
		if err != nil {
			return err
		}
		if status != 0 {
			return remoteError("this device keeps no previous version to go back to / 设备没有可回退的上一版本")
		}
		previous := strings.TrimSpace(out)
		ok, err := s.confirm([]string{fmt.Sprintf("Device / 设备: root@%s", s.Host),
			fmt.Sprintf("Installed / 当前版本: %s", private), fmt.Sprintf("Roll back to / 回退到: %s", previous),
			"The previous system and its boot are restored, then the device restarts. / 将恢复上一版本的系统和启动镜像，然后重启。"})
		if err != nil {
			return err
		}
		if !ok {
			s.say("Cancelled; nothing was changed / 已取消，设备未改动")
			return ErrDeclined
		}
		if err := uploadUpdater(c, updater); err != nil {
			return err
		}
		since, err := deviceTime(c)
		if err != nil {
			return err
		}
		if err := start(c, "rollback --reboot"); err != nil {
			return err
		}
		state, err := s.follow(c, "rollback", since)
		if err != nil {
			return err
		}
		if result, _ := state["result"].(string); state != nil && result == "failed" {
			return remoteError("the device stopped: %s; its record: %s/status.json", pyText(state["message"]), State)
		}
		return nil
	}()
	if err != nil {
		return err
	}
	c, err = s.reconnect(password)
	if err != nil {
		return err
	}
	var now string
	err = func() error {
		defer c.Close()
		_, private, _, err := device(c)
		if err != nil {
			return err
		}
		now = private
		_, err = checked(c, "rm -rf "+Upload, "removing the upload")
		return err
	}()
	if err != nil {
		return err
	}
	s.say("Rolled back; the device runs %s / 已回退，设备当前版本 %s", now, now)
	return nil
}
