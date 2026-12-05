// Package evidence ports backend/install_evidence.py's read-only proof of an installed system: a minimal
// ext4 reader for its marker files (Ext4), and the checks that tie the GPT, the Linux boot and those
// markers to one installation.
package evidence

import (
	"encoding/binary"
	"fmt"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// Reader returns LENGTH bytes of the partition at OFFSET.
type Reader func(offset, length int64) ([]byte, error)

// Ext4 is Ext4Evidence: regular marker files and their directories of an idle ext4, read within a 4 MiB
// budget. Symlinks, special files, sparse or indirect files and unknown layouts are refused.
type Ext4 struct {
	read      Reader
	capacity  int64
	limit     int64 // the filesystem's end, once known
	remaining int64
	cache     map[[2]int64][]byte

	Super         []byte
	NeedsRecovery bool
	BlockSize     int64
	Blocks        uint64
	inodes        uint32
	perGroup      uint32
	inodeSize     int64
	descSize      int64
}

func le16(b []byte, at int) uint32 { return uint32(binary.LittleEndian.Uint16(b[at:])) }
func le32(b []byte, at int) uint32 { return binary.LittleEndian.Uint32(b[at:]) }

// FilesystemLimit is the filesystem's size in bytes.
func (e *Ext4) FilesystemLimit() int64 { return e.limit }

// NewExt4 reads and checks the superblock. PENDING accepts a journal that needs recovery (the caller then
// replays it and reads again).
func NewExt4(read Reader, capacity int64, pending bool) (*Ext4, error) {
	e := &Ext4{read: read, capacity: capacity, remaining: 4 << 20, cache: map[[2]int64][]byte{}}
	sb, err := e.raw(1024, 1024)
	if err != nil {
		return nil, err
	}
	e.Super = sb
	if sb[56] != 0x53 || sb[57] != 0xef {
		return nil, fault.New(fault.Invalid, "OpenWrt partition is not ext4")
	}
	log, incompat, state := le32(sb, 24), le32(sb, 96), le16(sb, 58)
	e.NeedsRecovery = incompat&4 != 0
	if log > 2 || incompat&^uint32(0x2|4|0x40|0x80|0x200|0x2000) != 0 {
		return nil, fault.New(fault.Invalid, "Unsupported ext4 layout / ext4 布局不受支持: incompat=0x%x, block_shift=%d", incompat, log)
	}
	if state != 1 {
		return nil, fault.New(fault.Invalid, "OpenWrt ext4 reports filesystem errors; journal-only recovery is insufficient / OpenWrt ext4 记录了文件系统错误，不能只靠日志回放修复")
	}
	if e.NeedsRecovery && !pending {
		return nil, fault.New(fault.Invalid, "OpenWrt ext4 journal needs recovery / OpenWrt ext4 日志需要回放")
	}
	if e.NeedsRecovery && (le32(sb, 92)&4 == 0 || le32(sb, 224) == 0) {
		return nil, fault.New(fault.Invalid, "Missing internal ext4 journal / 缺少 ext4 内部日志")
	}
	e.BlockSize = 1024 << log
	e.Blocks = uint64(le32(sb, 4))
	if incompat&0x80 != 0 {
		e.Blocks |= uint64(le32(sb, 336)) << 32
	}
	e.inodes, e.perGroup, e.inodeSize = le32(sb, 0), le32(sb, 40), int64(le16(sb, 88))
	e.descSize = 32
	if incompat&0x80 != 0 {
		e.descSize = int64(le16(sb, 254))
	}
	zero := true
	for _, b := range sb[104:120] {
		zero = zero && b == 0
	}
	if e.Blocks == 0 || e.Blocks > uint64(capacity)/uint64(e.BlockSize) || e.Blocks*uint64(e.BlockSize) > uint64(capacity) ||
		e.inodes == 0 || e.perGroup == 0 || e.inodeSize < 128 || e.inodeSize > e.BlockSize ||
		e.inodeSize&(e.inodeSize-1) != 0 || e.descSize != 32 && e.descSize != 64 || zero {
		return nil, fault.New(fault.Invalid, "Invalid OpenWrt filesystem geometry or identity")
	}
	e.limit = int64(e.Blocks) * e.BlockSize
	return e, nil
}

func (e *Ext4) raw(offset, size int64) ([]byte, error) {
	limit := e.capacity
	if e.limit != 0 {
		limit = e.limit
	}
	if offset < 0 || size <= 0 || offset+size > limit {
		return nil, fault.New(fault.Invalid, "Filesystem read exceeds the OpenWrt partition")
	}
	key := [2]int64{offset, size}
	if data, ok := e.cache[key]; ok {
		return data, nil
	}
	e.remaining -= size
	if e.remaining < 0 {
		return nil, fault.New(fault.Invalid, "Installation evidence exceeds the metadata read limit")
	}
	data, err := e.read(offset, size)
	if err != nil {
		return nil, err
	}
	if int64(len(data)) != size {
		return nil, fault.New(fault.Invalid, "Incomplete OpenWrt metadata read")
	}
	e.cache[key] = data
	return data, nil
}

func (e *Ext4) block(number uint64) ([]byte, error) {
	if number == 0 || number >= e.Blocks {
		return nil, fault.New(fault.Invalid, "Invalid OpenWrt metadata block")
	}
	return e.raw(int64(number)*e.BlockSize, e.BlockSize)
}

func (e *Ext4) inode(number uint32) ([]byte, error) {
	if number < 1 || number > e.inodes {
		return nil, fault.New(fault.Invalid, "Invalid OpenWrt inode")
	}
	group, index := int64((number-1)/e.perGroup), int64((number-1)%e.perGroup)
	first := int64(1)
	if e.BlockSize == 1024 {
		first = 2
	}
	desc, err := e.raw(first*e.BlockSize+group*e.descSize, e.descSize)
	if err != nil {
		return nil, err
	}
	table := uint64(le32(desc, 8))
	if e.descSize == 64 {
		table |= uint64(le32(desc, 40)) << 32
	}
	if table == 0 || table >= e.Blocks {
		return nil, fault.New(fault.Invalid, "Invalid OpenWrt inode table")
	}
	return e.raw(int64(table)*e.BlockSize+index*e.inodeSize, e.inodeSize)
}

const (
	typeDirectory = 0o040000
	typeRegular   = 0o100000
	typeSymlink   = 0o120000
)

// contents is the data of a regular file, directory or symlink (KIND), at most LIMIT bytes and never
// empty. A short symlink's target is the inode's own block map (a fast symlink).
func (e *Ext4) contents(inode []byte, kind uint32, limit int64) ([]byte, error) {
	if le16(inode, 0)&0o170000 != kind || le16(inode, 26) == 0 {
		return nil, fault.New(fault.Invalid, "Installation evidence must use regular files and directories, without symlinks / 安装标记路径必须是普通目录和文件，不能是符号链接")
	}
	size := int64(le32(inode, 4)) | int64(le32(inode, 108))<<32
	if size <= 0 || size > limit {
		return nil, fault.New(fault.Invalid, "Installation evidence file is empty or too large")
	}
	if kind == typeSymlink && size < 60 && le32(inode, 32)&(0x80000|0x10000000) == 0 && le32(inode, 28) == 0 {
		return append([]byte(nil), inode[40:40+size]...), nil
	}
	count := (size + e.BlockSize - 1) / e.BlockSize
	pointers := map[int64]uint64{}
	flags := le32(inode, 32)
	if flags&(0x4|0x800|0x100000|0x10000000) != 0 {
		return nil, fault.New(fault.Invalid, "Unsupported OpenWrt evidence inode flags")
	}
	if flags&0x80000 == 0 { // old files may use direct block pointers
		if count > 12 {
			return nil, fault.New(fault.Invalid, "Unsupported indirect evidence file")
		}
		for n := int64(0); n < count; n++ {
			pointers[n] = uint64(le32(inode, 40+int(n)*4))
		}
	} else {
		visited := map[uint64]bool{}
		var extents func(raw []byte, expected int) error
		extents = func(raw []byte, expected int) error {
			magic, used, maximum, depth := le16(raw, 0), int(le16(raw, 2)), int(le16(raw, 4)), int(le16(raw, 6))
			if magic != 0xf30a || used <= 0 || used > maximum || maximum > (len(raw)-12)/12 || depth > 4 ||
				expected >= 0 && depth != expected {
				return fault.New(fault.Invalid, "Invalid OpenWrt extent tree")
			}
			for at := 12; at < 12+used*12; at += 12 {
				logical := int64(le32(raw, at))
				if depth > 0 {
					next := uint64(le32(raw, at+4)) | uint64(le16(raw, at+8))<<32
					if visited[next] {
						return fault.New(fault.Invalid, "Repeated OpenWrt extent node")
					}
					visited[next] = true
					child, err := e.block(next)
					if err != nil {
						return err
					}
					if err := extents(child, depth-1); err != nil {
						return err
					}
					continue
				}
				length := int64(le16(raw, at+4))
				physical := uint64(le16(raw, at+6))<<32 | uint64(le32(raw, at+8))
				if length <= 0 || length > 32768 {
					return fault.New(fault.Invalid, "Unwritten OpenWrt evidence extent")
				}
				if physical == 0 || physical+uint64(length) > e.Blocks {
					return fault.New(fault.Invalid, "OpenWrt extent exceeds the filesystem")
				}
				for n := logical; n < min(logical+length, count); n++ {
					if _, seen := pointers[n]; seen {
						return fault.New(fault.Invalid, "Overlapping OpenWrt extents")
					}
					pointers[n] = physical + uint64(n-logical)
				}
			}
			return nil
		}
		if err := extents(inode[40:100], -1); err != nil {
			return nil, err
		}
	}
	if int64(len(pointers)) != count {
		return nil, fault.New(fault.Invalid, "Installation evidence contains sparse or missing blocks")
	}
	for n := range pointers {
		if n < 0 || n >= count {
			return nil, fault.New(fault.Invalid, "Installation evidence contains sparse or missing blocks")
		}
	}
	out := make([]byte, 0, count*e.BlockSize)
	for n := int64(0); n < count; n++ {
		data, err := e.block(pointers[n])
		if err != nil {
			return nil, err
		}
		out = append(out, data...)
	}
	return out[:size], nil
}

// children is a directory's entries by name.
func (e *Ext4) children(node []byte) (map[string]uint32, error) {
	content, err := e.contents(node, typeDirectory, 256<<10)
	if err != nil {
		return nil, err
	}
	found := map[string]uint32{}
	for at := int64(0); at < int64(len(content)); {
		if int64(len(content))-at < 8 {
			return nil, fault.New(fault.Invalid, "Truncated OpenWrt directory")
		}
		number, length, namelen := le32(content, int(at)), int64(le16(content, int(at)+4)), int64(content[at+6])
		if length < 8 || length%4 != 0 || length > e.BlockSize-at%e.BlockSize || at+length > int64(len(content)) ||
			namelen > length-8 {
			return nil, fault.New(fault.Invalid, "Invalid OpenWrt directory entry")
		}
		name := string(content[at+8 : at+8+namelen])
		if number != 0 {
			if _, dup := found[name]; dup {
				return nil, fault.New(fault.Invalid, "Ambiguous OpenWrt directory entry")
			}
			found[name] = number
		}
		at += length
	}
	return found, nil
}

func (e *Ext4) node(path string) ([]byte, error) {
	node, err := e.inode(2)
	if err != nil {
		return nil, err
	}
	for _, component := range strings.Split(path, "/") {
		found, err := e.children(node)
		if err != nil {
			return nil, err
		}
		number, ok := found[component]
		if !ok {
			return nil, fault.New(fault.Invalid, "Missing or ambiguous installed-system marker / 安装标记缺失或存在重名: %s", path)
		}
		if node, err = e.inode(number); err != nil {
			return nil, err
		}
	}
	return node, nil
}

// Directory lists the entries of the directory at PATH.
func (e *Ext4) Directory(path string) (map[string]uint32, error) {
	node, err := e.node(path)
	if err != nil {
		return nil, err
	}
	return e.children(node)
}

// File is the regular file at PATH, at most LIMIT bytes.
func (e *Ext4) File(path string, limit int64) ([]byte, error) {
	node, err := e.node(path)
	if err != nil {
		return nil, err
	}
	return e.contents(node, typeRegular, limit)
}

// String names the filesystem for logs.
func (e *Ext4) String() string { return fmt.Sprintf("ext4 %d×%d", e.Blocks, e.BlockSize) }
