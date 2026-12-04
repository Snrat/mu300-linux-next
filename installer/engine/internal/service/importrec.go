package service

import (
	"bytes"
	"crypto/subtle"
	"encoding/json"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// constantEqual is secrets.compare_digest for text.
func constantEqual(a, b string) bool { return subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1 }

// purePath is a lexical path as pathlib's PurePosixPath or PureWindowsPath parses it: an anchor (the
// drive and root) and the parts, "." and empty parts dropped, ".." kept.
type purePath struct {
	anchor  string
	parts   []string
	windows bool
}

var windowsDrive = regexp.MustCompile(`^(?:[A-Za-z]:|\\\\[^\\]+\\[^\\]+)`)

func parsePure(value string, windows bool) purePath {
	p := purePath{windows: windows}
	separator := "/"
	if windows {
		value = strings.ReplaceAll(value, "/", `\`)
		separator = `\`
		p.anchor = windowsDrive.FindString(value)
		value = value[len(p.anchor):]
	}
	if strings.HasPrefix(value, separator) {
		p.anchor += separator
	}
	for _, part := range strings.Split(value, separator) {
		if part != "" && part != "." {
			p.parts = append(p.parts, part)
		}
	}
	return p
}

func (p purePath) key(text string) string {
	if p.windows {
		return strings.ToLower(text)
	}
	return text
}

// relativeTo is PurePath.relative_to: the parts of P below ROOT, or false when ROOT does not contain it.
func (p purePath) relativeTo(root purePath) ([]string, bool) {
	if p.key(p.anchor) != p.key(root.anchor) || len(p.parts) < len(root.parts) {
		return nil, false
	}
	for i, part := range root.parts {
		if p.key(p.parts[i]) != p.key(part) {
			return nil, false
		}
	}
	return p.parts[len(root.parts):], true
}

// pathRelocator is recovery_records.path_relocator: strings naming ORIGINAL or a path inside it (the
// exporting computer's record folder) are moved under TARGET; the rest stay as they are.
func pathRelocator(original, target string) func(any) (any, error) {
	windows := windowsDrive.MatchString(original)
	roots := []purePath{parsePure(original, windows)}
	native := !windows && runtime.GOOS != "windows" || windows && runtime.GOOS == "windows"
	if native {
		if _, err := os.Stat(original); err == nil {
			if resolved := resolveLoose(original); resolved != original {
				roots = append(roots, parsePure(resolved, windows))
			}
		}
	}
	var relocate func(any) (any, error)
	relocate = func(value any) (any, error) {
		switch v := value.(type) {
		case map[string]any:
			out := make(map[string]any, len(v))
			for k, item := range v {
				moved, err := relocate(item)
				if err != nil {
					return nil, err
				}
				out[k] = moved
			}
			return out, nil
		case []any:
			out := make([]any, len(v))
			for i, item := range v {
				moved, err := relocate(item)
				if err != nil {
					return nil, err
				}
				out[i] = moved
			}
			return out, nil
		case string:
			parsed := parsePure(v, windows)
			for _, root := range roots {
				if rest, ok := parsed.relativeTo(root); ok {
					for _, part := range rest {
						if part == ".." {
							return nil, fault.New(fault.Invalid, "Recovery path escapes its record / 恢复路径超出记录目录")
						}
					}
					return filepath.Join(append([]string{target}, rest...)...), nil
				}
			}
		}
		return value, nil
	}
	return relocate
}

// copyTree is shutil.copytree(SOURCE, DESTINATION, dirs_exist_ok=True) without the import owner file:
// links are followed, as copytree does by default.
func copyTree(source, destination string) error {
	entries, err := os.ReadDir(source)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(destination, 0o700); err != nil {
		return err
	}
	for _, entry := range entries {
		if entry.Name() == ".record-import-owner.json" {
			continue
		}
		from, to := filepath.Join(source, entry.Name()), filepath.Join(destination, entry.Name())
		info, err := os.Stat(from)
		if err != nil {
			return err
		}
		if info.IsDir() {
			if err := copyTree(from, to); err != nil {
				return err
			}
			continue
		}
		in, err := os.Open(from)
		if err != nil {
			return err
		}
		out, err := os.OpenFile(to, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, info.Mode().Perm())
		if err != nil {
			in.Close()
			return err
		}
		_, err = io.Copy(out, in)
		in.Close()
		if cerr := out.Close(); err == nil {
			err = cerr
		}
		if err != nil {
			return err
		}
		os.Chtimes(to, info.ModTime(), info.ModTime())
	}
	return nil
}

// importRecord is recovery_records.import_record: the record folder SOURCE copied byte for byte into
// TARGET through a staging folder; only the record's paths (and those of its legacy transaction) are
// rewritten for this computer.
func importRecord(source, target string, record map[string]any) (map[string]any, error) {
	source = resolveLoose(source)
	if _, err := os.Lstat(target); err == nil {
		return nil, fault.New(fault.Invalid, "Transaction already exists / 此安装记录已存在")
	}
	target = resolveLoose(target)
	original, _ := record["data_directory"].(string)
	if original == "" {
		original = source
	}
	relocate := pathRelocator(original, target)
	moved, err := relocate(record)
	if err != nil {
		return nil, err
	}
	restored := moved.(map[string]any)
	restored["data_directory"] = target
	var relative string
	var legacyData any
	if legacy, _ := restored["legacy"].(string); legacy != "" {
		rel, err := filepath.Rel(target, resolveLoose(legacy))
		if err != nil || !within(filepath.Join(target, rel), target) {
			return nil, fault.New(fault.Invalid, "%s is not in the subpath of %s", pyRepr(resolveLoose(legacy)), pyRepr(target))
		}
		relative = rel
		path := resolveLoose(filepath.Join(source, relative))
		if info, err := os.Stat(path); !within(path, source) || err != nil || !info.Mode().IsRegular() {
			return nil, fault.New(fault.Invalid, "Recovery legacy record is missing / 恢复备份缺少旧安装记录")
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		d := json.NewDecoder(bytes.NewReader(data))
		d.UseNumber()
		var value any
		if err := d.Decode(&value); err != nil {
			return nil, fault.New(fault.Invalid, "Invalid legacy record JSON: %v", err)
		}
		if legacyData, err = relocate(value); err != nil {
			return nil, err
		}
	}
	staging := filepath.Join(filepath.Dir(target), filepath.Base(target)+".importing")
	if within(resolveLoose(staging), source) || within(source, resolveLoose(staging)) {
		return nil, fault.New(fault.Invalid, "Recovery source overlaps its destination / 恢复源与目标记录目录重叠")
	}
	owner := filepath.Join(staging, ".record-import-owner.json")
	id, _ := record["id"].(string)
	identity := map[string]any{"component": "recovery-record-import", "transaction": id}
	if info, err := os.Lstat(staging); err == nil {
		unrecognized := fault.New(fault.Invalid, "Unrecognized interrupted record import / 无法识别中断的记录导入目录")
		if info.Mode()&fs.ModeSymlink != 0 || filepath.Dir(resolveLoose(staging)) != filepath.Dir(target) {
			return nil, unrecognized
		}
		data, err := os.ReadFile(owner)
		var saved map[string]any
		if err != nil || json.Unmarshal(data, &saved) != nil || len(saved) != 2 ||
			saved["component"] != identity["component"] || saved["transaction"] != id {
			return nil, unrecognized
		}
		if err := os.RemoveAll(staging); err != nil {
			return nil, err
		}
	}
	if err := os.MkdirAll(staging, 0o700); err != nil {
		return nil, err
	}
	if err := txn.AtomicJSON(owner, identity); err != nil {
		return nil, err
	}
	if err := copyTree(source, staging); err != nil {
		return nil, err
	}
	if relative != "" {
		if err := txn.AtomicJSON(filepath.Join(staging, relative), legacyData); err != nil {
			return nil, err
		}
	}
	restored["revision"] = intValue(restored["revision"]) + 1
	restored["updated"] = txn.Now()
	if err := txn.AtomicJSON(filepath.Join(staging, "transaction.json"), restored); err != nil {
		return nil, err
	}
	if err := os.Rename(staging, target); err != nil {
		return nil, err
	}
	return restored, nil
}

// pyRepr is repr() of a path's text, for the one message that quotes paths.
func pyRepr(text string) string { return "'" + text + "'" }

func intValue(v any) int64 {
	switch n := v.(type) {
	case json.Number:
		i, _ := n.Int64()
		return i
	case int64:
		return n
	case int:
		return int64(n)
	case float64:
		return int64(n)
	}
	return 0
}
