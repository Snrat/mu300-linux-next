package boot

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
)

// RepairTool is one maintenance tool of the repair manifest: its path under the repair folder and SHA-256.
type RepairTool struct{ Name, SHA256 string }

// ErrNoRepairTools is a repair manifest without its "sha256" object.
var ErrNoRepairTools = errors.New("the repair manifest has no sha256 object")

// RepairTools reads the repair manifest (desktop/files/boot/repair/manifest.json): the tools of its
// "sha256" object, in the manifest's order. Invalid JSON, a tool listed twice or a checksum that is not
// text is an error; a manifest that is not an object or has no such object is ErrNoRepairTools.
func RepairTools(data []byte) ([]RepairTool, error) {
	if !json.Valid(data) {
		return nil, errors.New("not valid JSON")
	}
	var top map[string]json.RawMessage
	if json.Unmarshal(data, &top) != nil || top["sha256"] == nil {
		return nil, ErrNoRepairTools
	}
	d := json.NewDecoder(bytes.NewReader(top["sha256"]))
	if open, err := d.Token(); err != nil || open != json.Delim('{') {
		return nil, ErrNoRepairTools
	}
	seen := map[string]bool{}
	var tools []RepairTool
	for d.More() {
		token, err := d.Token()
		if err != nil {
			return nil, err
		}
		name := token.(string)
		var sum string
		if err := d.Decode(&sum); err != nil {
			return nil, fmt.Errorf("the checksum of %q is not text", name)
		}
		if seen[name] {
			return nil, fmt.Errorf("%q is listed twice", name)
		}
		seen[name] = true
		tools = append(tools, RepairTool{name, sum})
	}
	return tools, nil
}
