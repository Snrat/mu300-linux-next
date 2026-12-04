package adb

import (
	"bytes"
	"os"
	"os/exec"
	"regexp"
	"strconv"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

// Backup copies whole partitions to this computer through one shell-owned staging directory per
// operation (transport.Adb's backup_partition, _backup_directory, _pull_backup and cleanup_backup):
// device dd into the staging file, its SHA-256 compared with a second read of the source, adb pull,
// the pulled bytes compared again.
type Backup struct {
	*Client
	// Staging is the device directory, "" until the first partition needs it.
	Staging string
	// SaveStaging records the staging directory in the transaction before it is made, and "" once removed.
	SaveStaging func(string) error
	// Boundary stops at a requested cancellation; Transfer reports the pulled bytes.
	Boundary func() error
	Transfer func(name string, done, total int64, since time.Time)
	// Warn logs what does not stop the operation.
	Warn func(string)
}

var backupNames = regexp.MustCompile(`^(misc|metadata|(?:boot|init_boot|uboot|sml|teecfg|trustos|vbmeta|dtbo|vendor_boot)_[ab])$`)

func (b *Backup) directory(total int64) (string, error) {
	free, err := b.free()
	if err != nil {
		return "", err
	}
	if free < total+(64<<20) {
		return "", fault.New(fault.Invalid, "Insufficient Android staging space for backup / Android 备份临时空间不足")
	}
	if b.Staging == "" {
		b.Staging = "/data/local/tmp/openwrt-backup-" + token(12)
		if b.SaveStaging != nil {
			if err := b.SaveStaging(b.Staging); err != nil {
				return "", err
			}
		}
		if _, err := b.Shell("umask 077; mkdir "+b.Staging, false, DefaultTimeout); err != nil {
			return "", err
		}
	}
	return b.Staging, nil
}

func first(text string) string {
	if fields := pystr.Split(text); len(fields) > 0 {
		return fields[0]
	}
	return ""
}

// Partition backs up partition NAME into DESTINATION.
func (b *Backup) Partition(name, destination string) error {
	if !backupNames.MatchString(name) {
		return fault.New(fault.Invalid, "Unsupported backup partition")
	}
	source := "/dev/block/by-name/" + name
	total := int64(4096)
	if name != "misc" {
		out, err := b.Shell("blockdev --getsize64 "+source, true, DefaultTimeout)
		if err != nil {
			return err
		}
		if total, err = strconv.ParseInt(pystr.Strip(out), 10, 64); err != nil {
			return fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
		}
	}
	if total <= 0 {
		return fault.New(fault.Invalid, "%s", "Invalid backup partition size: "+name)
	}
	if name == "metadata" && total > 256<<20 {
		return fault.New(fault.Invalid, "Unexpected metadata partition size")
	}
	directory, err := b.directory(total)
	if err != nil {
		return err
	}
	remote := directory + "/" + name + ".img"
	local := destination + ".partial"
	b.log("Backing up %s: %d bytes; device dd -> adb pull", name, total)
	defer func() {
		if _, err := b.Shell("rm -f "+remote, true, DefaultTimeout); err != nil && b.Warn != nil {
			b.Warn("Backup staging cleanup: " + err.Error())
		}
		os.Remove(local)
	}()
	command := "dd if=" + source + " of=" + remote + " bs=4M"
	original := "cat " + source
	if name == "misc" {
		command = "dd if=" + source + " of=" + remote + " bs=4096 count=1"
		original = "dd if=" + source + " bs=4096 count=1 2>/dev/null"
	}
	if _, err := b.Shell("set -e; umask 077; "+command+"; chmod 644 "+remote, true, 120*time.Second); err != nil {
		return err
	}
	out, err := b.Shell("sha256sum "+remote, true, 120*time.Second)
	if err != nil {
		return err
	}
	expected := first(out)
	if out, err = b.Shell("(set -o pipefail; "+original+") | sha256sum", true, 120*time.Second); err != nil {
		return err
	}
	if !sha256Hex.MatchString(expected) || expected != first(out) {
		return fault.New(fault.Invalid, "%s", "Device backup checksum mismatch / 设备临时备份校验失败: "+name)
	}
	if err := b.pull(remote, local, total, name); err != nil {
		return err
	}
	if digest, _, err := fileSHA256(local); err != nil || digest != expected {
		return fault.New(fault.Invalid, "%s", "Computer backup checksum mismatch / 电脑备份校验失败: "+name)
	}
	if err := syncFile(local); err != nil {
		return err
	}
	if err := os.Rename(local, destination); err != nil {
		return err
	}
	b.log("Backup verified: %s, %d bytes, SHA256 %s", name, total, expected)
	return nil
}

// pull runs adb pull, following the local file's growth: a pull that grows past the partition or sends
// nothing for 45 seconds stops.
func (b *Backup) pull(remote, local string, total int64, name string) error {
	argv := []string{}
	if b.Serial != "" {
		argv = append(argv, "-s", b.Serial)
	}
	cmd := exec.Command(b.Exe, append(argv, "pull", remote, local)...)
	hide(cmd)
	var stdout, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	if err := cmd.Start(); err != nil {
		return fault.New(fault.Connection, "ADB pull failed / ADB 拉取失败: %v", err)
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	defer func() {
		if cmd.ProcessState == nil {
			cmd.Process.Kill()
			<-done
		}
	}()
	since := time.Now()
	lastChange, previous := since, int64(-1)
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for {
		if b.Boundary != nil {
			if err := b.Boundary(); err != nil {
				return err
			}
		}
		var finished bool
		var result error
		select {
		case result = <-done:
			finished = true
		case <-ticker.C:
		}
		received := int64(0)
		if info, err := os.Stat(local); err == nil {
			received = info.Size()
		}
		if received > total {
			return fault.New(fault.Invalid, "Backup is larger than the selected partition / 备份大小超出分区范围")
		}
		if received != previous {
			lastChange, previous = time.Now(), received
			if b.Transfer != nil {
				b.Transfer("backup/"+name, received, total, since)
			}
		}
		if finished {
			if result != nil {
				detail := stderr.Bytes()
				if len(detail) > 2000 {
					detail = detail[len(detail)-2000:]
				}
				return fault.New(fault.Connection, "%s", "ADB pull failed / ADB 拉取失败: "+Decode(detail))
			}
			b.log("%s", Decode(stdout.Bytes())+Decode(stderr.Bytes()))
			if received != total {
				return fault.New(fault.Invalid, "%s", "Incomplete backup / 备份文件不完整: "+name)
			}
			return nil
		}
		if time.Since(lastChange) > 45*time.Second {
			return fault.New(fault.Timeout, "ADB pull received no data for 45 seconds / ADB 拉取 45 秒未收到数据")
		}
	}
}

// Cleanup removes the staging directory (it is empty by then).
func (b *Backup) Cleanup() {
	if b.Staging == "" {
		return
	}
	if _, err := b.Shell("rmdir "+b.Staging, false, DefaultTimeout); err != nil {
		if b.Warn != nil {
			b.Warn("Backup staging directory cleanup: " + err.Error())
		}
		return
	}
	if b.SaveStaging != nil {
		if err := b.SaveStaging(""); err != nil && b.Warn != nil {
			b.Warn("Backup staging directory cleanup: " + err.Error())
		}
	}
	b.Staging = ""
}
