package service

import (
	"os"
	"path/filepath"
)

// listing is os.scandir: the entries of DIR in the order the file system returns them, unsorted.
func listing(dir string) ([]os.DirEntry, error) {
	f, err := os.Open(dir)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	return f.ReadDir(-1)
}

// rglobFiles is [p for p in Path(root).rglob('*') if p.is_file()] in Python 3.12's order, as paths
// relative to ROOT with slashes. Python lists every directory in file-system order: ROOT, then the
// subdirectories of each directory in turn as a top-down walk reaches it (symbolic links to directories
// are not descended), and from each the entries that are files (links followed).
func rglobFiles(root string) ([]string, error) {
	starts := []string{""}
	stack := []string{""}
	for len(stack) > 0 {
		dir := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		entries, err := listing(filepath.Join(root, filepath.FromSlash(dir)))
		if err != nil {
			continue // walk() skips a directory it cannot read
		}
		var subdirs []string
		for _, e := range entries {
			if e.IsDir() { // a DirEntry does not follow links, like is_dir(follow_symlinks=False)
				subdirs = append(subdirs, joinSlash(dir, e.Name()))
			}
		}
		starts = append(starts, subdirs...)
		for i := len(subdirs) - 1; i >= 0; i-- {
			stack = append(stack, subdirs[i])
		}
	}
	var files []string
	for _, dir := range starts {
		entries, err := listing(filepath.Join(root, filepath.FromSlash(dir)))
		if err != nil {
			continue
		}
		for _, e := range entries {
			name := joinSlash(dir, e.Name())
			if info, err := os.Stat(filepath.Join(root, filepath.FromSlash(name))); err == nil && info.Mode().IsRegular() {
				files = append(files, name)
			}
		}
	}
	return files, nil
}

func joinSlash(dir, name string) string {
	if dir == "" {
		return name
	}
	return dir + "/" + name
}
