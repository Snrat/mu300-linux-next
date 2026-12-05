package window

import (
	"path/filepath"
	"runtime"
	"unsafe"

	"golang.org/x/sys/windows"
)

const pickerAvailable = true

var (
	comdlg32                = windows.NewLazySystemDLL("comdlg32.dll")
	shell32                 = windows.NewLazySystemDLL("shell32.dll")
	procCoTaskMemFree       = windows.NewLazySystemDLL("ole32.dll").NewProc("CoTaskMemFree")
	procGetOpenFileName     = comdlg32.NewProc("GetOpenFileNameW")
	procGetSaveFileName     = comdlg32.NewProc("GetSaveFileNameW")
	procSHBrowseForFolder   = shell32.NewProc("SHBrowseForFolderW")
	procSHGetPathFromIDList = shell32.NewProc("SHGetPathFromIDListW")
)

// openFileName is OPENFILENAMEW.
type openFileName struct {
	structSize      uint32
	owner           uintptr
	instance        uintptr
	filter          *uint16
	customFilter    *uint16
	maxCustomFilter uint32
	filterIndex     uint32
	file            *uint16
	maxFile         uint32
	fileTitle       *uint16
	maxFileTitle    uint32
	initialDir      *uint16
	title           *uint16
	flags           uint32
	fileOffset      uint16
	fileExtension   uint16
	defExt          *uint16
	custData        uintptr
	hook            uintptr
	templateName    *uint16
	reserved        uintptr
	reserved2       uint32
	flagsEx         uint32
}

// browseInfo is BROWSEINFOW.
type browseInfo struct {
	owner       uintptr
	root        uintptr
	displayName *uint16
	title       *uint16
	flags       uint32
	callback    uintptr
	lParam      uintptr
	image       int32
}

const (
	ofnNoChangeDir    = 0x8
	ofnPathMustExist  = 0x800
	ofnFileMustExist  = 0x1000
	ofnExplorer       = 0x80000
	bifReturnOnlyFS   = 0x1
	bifEditBox        = 0x10
	bifNewDialogStyle = 0x40
	coinitApartment   = 0x2
)

// filterOf is a picker filter for PATTERN (e.g. *.zip) and all files: pairs separated by NULs.
func filterOf(pattern string) *uint16 {
	var out []uint16
	add := func(s string) {
		u, _ := windows.UTF16FromString(s)
		out = append(out, u...)
	}
	if pattern != "" {
		add(pattern)
		add(pattern)
	}
	add("*.*")
	add("*.*")
	out = append(out, 0)
	return &out[0]
}

// pick shows the system's picker, modal to OWNER, starting at CURRENT.
func pick(owner uintptr, kind pickKind, current, pattern string) (string, bool) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	if kind == pickFolder {
		windows.CoInitializeEx(0, coinitApartment)
		defer windows.CoUninitialize()
		display := make([]uint16, windows.MAX_PATH)
		info := browseInfo{owner: owner, displayName: &display[0], flags: bifReturnOnlyFS | bifEditBox | bifNewDialogStyle}
		pidl, _, _ := procSHBrowseForFolder.Call(uintptr(unsafe.Pointer(&info)))
		if pidl == 0 {
			return "", false
		}
		defer procCoTaskMemFree.Call(pidl)
		path := make([]uint16, windows.MAX_PATH+1)
		if ok, _, _ := procSHGetPathFromIDList.Call(pidl, uintptr(unsafe.Pointer(&path[0]))); ok == 0 {
			return "", false
		}
		return windows.UTF16ToString(path), true
	}
	buffer := make([]uint16, 32768)
	if current != "" {
		name, _ := windows.UTF16FromString(filepath.Base(current))
		copy(buffer, name)
	}
	var initial *uint16
	if current != "" {
		initial, _ = windows.UTF16PtrFromString(filepath.Dir(current))
	}
	ofn := openFileName{owner: owner, filter: filterOf(pattern), filterIndex: 1, file: &buffer[0],
		maxFile: uint32(len(buffer)), initialDir: initial, flags: ofnExplorer | ofnNoChangeDir | ofnPathMustExist}
	ofn.structSize = uint32(unsafe.Sizeof(ofn))
	proc := procGetSaveFileName
	if kind == pickOpen {
		ofn.flags |= ofnFileMustExist
		proc = procGetOpenFileName
	}
	if ok, _, _ := proc.Call(uintptr(unsafe.Pointer(&ofn))); ok == 0 {
		return "", false
	}
	return windows.UTF16ToString(buffer), true
}
