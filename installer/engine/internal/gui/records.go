package gui

import (
	"os"
	"path/filepath"
	"strings"
)

// The record manager: the records with their size, export, import, delete and diagnostics (the React
// interface's record manager; the engine's protocol commands).

func (m *Model) loadEntries() {
	m.do(func() func() {
		entries, err := m.B.RecordEntries()
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.Entries, m.EntriesLoaded = entries, true
		}
	})
}

func (m *Model) entry(id string) *RecordEntry {
	for i := range m.Entries {
		if m.Entries[i].Record.ID == id {
			return &m.Entries[i]
		}
	}
	return nil
}

// TotalBytes is the size of every record's files.
func (m *Model) TotalBytes() int64 {
	var total int64
	for _, e := range m.Entries {
		total += e.Bytes
	}
	return total
}

// defaultExportPath suggests a ZIP in the user's documents (or home) folder named after the record.
func (m *Model) defaultExportPath(id string) string {
	e := m.entry(id)
	if e == nil {
		return ""
	}
	name := e.Record.Device.Model
	if name == "" {
		name = m.Lang.ProductModels(e.Record.Package.Profile)
	}
	name = strings.Map(func(r rune) rune {
		if r < 0x20 || strings.ContainsRune(`<>:"/\|?*`, r) {
			return '-'
		}
		return r
	}, name)
	folder, err := os.UserHomeDir()
	if err != nil {
		folder = "."
	}
	if documents := filepath.Join(folder, "Documents"); isDir(documents) {
		folder = documents
	}
	return filepath.Join(folder, "Fusion-record-"+name+"-"+e.Record.Short()+".zip")
}

func isDir(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.IsDir()
}

func (m *Model) export() {
	id, path := m.Exporting.Record.ID, strings.TrimSpace(m.ExportPath)
	m.do(func() func() {
		written, err := m.B.Export(id, path)
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.Exporting = nil
			m.Say("success", "records.exported", written)
		}
	})
}

func (m *Model) importRecord() {
	path := strings.TrimSpace(m.ImportPath)
	m.do(func() func() {
		s, err := m.B.Import(path)
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.ImportPath = ""
			m.transaction(s)
			m.Say("success", "records.imported")
			m.loadEntries()
		}
	})
}

func (m *Model) deleteRecord() {
	id := m.Deleting.Record.ID
	m.do(func() func() {
		err := m.B.Delete(id)
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.Deleting = nil
			kept := m.Entries[:0]
			for _, e := range m.Entries {
				if e.Record.ID != id {
					kept = append(kept, e)
				}
			}
			m.Entries = kept
			var records []*Snapshot
			for _, r := range m.Records {
				if r.ID != id {
					records = append(records, r)
				}
			}
			m.Records = records
			m.Say("success", "records.deleted")
		}
	})
}
