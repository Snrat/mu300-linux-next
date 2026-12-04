package service

import (
	"io"
	"os"
	"path/filepath"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// pushChunks is transport.push_chunks through the root shell: LOCAL sent to REMOTE in verified 8 MiB
// chunks, with the operation's cancellation points and progress, and checked whole.
func pushChunks(ctx *txn.Context, c *adb.Client, local, remote string) error {
	info, err := os.Stat(local)
	if err != nil {
		return err
	}
	total, since := info.Size(), time.Now()
	shell := func(script string) (string, error) { return c.Shell(script, true, adb.DefaultTimeout) }
	firstField := func(out string) string {
		if fields := pystr.Split(out); len(fields) > 0 {
			return fields[0]
		}
		return ""
	}
	if _, err := shell("rm -f " + pystr.ShlexQuote(remote)); err != nil {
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
	chunkPath, part := filepath.Join(temp, "chunk"), remote+".upload-chunk"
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
		if ctx != nil {
			if err := ctx.Boundary(); err != nil {
				return err
			}
		}
		if err := os.WriteFile(chunkPath, buffer[:n], 0o600); err != nil {
			return err
		}
		if _, err := c.Call(adb.DefaultTimeout, true, "push", chunkPath, part); err != nil {
			return err
		}
		out, err := shell("sha256sum " + pystr.ShlexQuote(part))
		if err != nil {
			return err
		}
		if firstField(out) != sha(buffer[:n]) {
			return fault.New(fault.Invalid, "Transfer chunk checksum failed / 传输块校验失败")
		}
		if _, err := shell("cat " + pystr.ShlexQuote(part) + " >> " + pystr.ShlexQuote(remote) + " && rm -f " + pystr.ShlexQuote(part)); err != nil {
			return err
		}
		done += int64(n)
		if ctx != nil {
			ctx.Transfer(filepath.Base(local), done, total, since)
		}
		if n < len(buffer) {
			break
		}
	}
	out, err := shell("sha256sum " + pystr.ShlexQuote(remote))
	if err != nil {
		return err
	}
	data, err := os.ReadFile(local)
	if err != nil {
		return err
	}
	if firstField(out) != sha(data) {
		return fault.New(fault.Invalid, "Transfer checksum failed / 传输校验失败")
	}
	return nil
}
