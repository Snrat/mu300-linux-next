package service

import (
	"regexp"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// StagedExtension is an extension package the installation places in the image (staged_extensions): the
// file that was checked when the plan was made, its name in the image (<id>-<version>.fusion-ext.zip) and
// its SHA-256 then.
type StagedExtension struct {
	File   string
	Name   string
	SHA256 string
}

var (
	stagedName   = regexp.MustCompile(`^[a-z][a-z0-9_-]{0,31}-[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\.fusion-ext\.zip$`)
	stagedSHA256 = regexp.MustCompile(`^[0-9a-f]{64}$`)
)

// pushExtensions uploads the chosen extension packages unchanged, with their checksums (push_extensions):
// android-image.sh, or configure.sh on a TF card, copies them into the image's /etc/mu300/extensions/pending/
// and checks each one; OpenWrt installs them at its first boot. Nothing of them is unpacked or run on
// Android. Each file must still be the one the plan checked.
func (a *Android) pushExtensions() error {
	if len(a.Args.Extensions) == 0 {
		return nil
	}
	var list strings.Builder
	for _, e := range a.Args.Extensions {
		if e.File == "" || !stagedName.MatchString(e.Name) || !stagedSHA256.MatchString(e.SHA256) {
			return fault.New(fault.Invalid, "The record names an extension package it cannot use / 记录里的扩展包信息无效")
		}
		if !isFile(e.File) {
			return fault.New(fault.Invalid, "The extension package chosen for this installation is missing: %s; put it back there and continue / "+
				"本次安装所选的扩展包文件不见了: %s，请放回原处后继续", e.File, e.File)
		}
		sum, err := extension.FileSHA256(e.File)
		if err != nil {
			return err
		}
		if sum != e.SHA256 {
			return fault.New(fault.Invalid, "%s changed after it was imported / 导入后扩展包文件已改变", e.File)
		}
		list.WriteString(e.SHA256 + "  " + e.Name + "\n")
	}
	for _, e := range a.Args.Extensions {
		if _, err := a.Push(e.File, "extensions/"+e.Name); err != nil {
			return err
		}
	}
	_, err := a.Put([]byte(list.String()), "extensions.sha256")
	return err
}
