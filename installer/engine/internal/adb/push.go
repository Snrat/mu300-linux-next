package adb

import (
	"crypto/sha256"
	"encoding/hex"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

// Upload are the hooks of one PushChunks: Boundary is asked before each chunk (an operation's
// cancellation point), Progress hears the bytes sent; either may be nil.
type Upload struct {
	Boundary func() error
	Progress func(name string, done, total int64, since time.Time)
}

// ChunkSize is the size of one pushed chunk.
const ChunkSize = 8 << 20

// PushChunks sends LOCAL to REMOTE through the verified root shell: REMOTE removed first, then each chunk
// pushed beside it, its SHA-256 checked on the device and appended, and the whole file checked at the
// end. TIMEOUT bounds each command (a large file's final checksum takes its time).
func (c *Client) PushChunks(local, remote string, timeout time.Duration, hooks Upload) error {
	info, err := os.Stat(local)
	if err != nil {
		return err
	}
	total, since := info.Size(), time.Now()
	shell := func(script string) (string, error) { return c.Shell(script, true, timeout) }
	digest := func(out string) string {
		if fields := strings.Fields(out); len(fields) > 0 {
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
	buffer := make([]byte, ChunkSize)
	var done int64
	for {
		n, err := io.ReadFull(source, buffer)
		if n == 0 {
			break
		}
		if err != nil && err != io.ErrUnexpectedEOF {
			return err
		}
		if hooks.Boundary != nil {
			if err := hooks.Boundary(); err != nil {
				return err
			}
		}
		chunk := buffer[:n]
		if err := os.WriteFile(chunkPath, chunk, 0o600); err != nil {
			return err
		}
		if _, err := c.Call(timeout, true, "push", chunkPath, part); err != nil {
			return err
		}
		out, err := shell("sha256sum " + pystr.ShlexQuote(part))
		if err != nil {
			return err
		}
		sum := sha256.Sum256(chunk)
		if digest(out) != hex.EncodeToString(sum[:]) {
			return fault.New(fault.Invalid, "Transfer chunk checksum failed / 传输块校验失败")
		}
		if _, err := shell("cat " + pystr.ShlexQuote(part) + " >> " + pystr.ShlexQuote(remote) + " && rm -f " + pystr.ShlexQuote(part)); err != nil {
			return err
		}
		done += int64(n)
		if hooks.Progress != nil {
			hooks.Progress(filepath.Base(local), done, total, since)
		}
		if n < len(buffer) {
			break
		}
	}
	out, err := shell("sha256sum " + pystr.ShlexQuote(remote))
	if err != nil {
		return err
	}
	// the local file read again: an upload of a file that changed meanwhile fails here
	want, _, err := fileSHA256(local)
	if err != nil {
		return err
	}
	if digest(out) != want {
		return fault.New(fault.Invalid, "Transfer checksum failed / 传输校验失败")
	}
	return nil
}
