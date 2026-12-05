package txn

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"sort"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// Device is what the probe found of an Android device: the probe command's result, kept in the record and
// in a backup's identity.json. It is written with the keys of the stage the probe reached, in the order the
// probe learns them (the backend's order, which identity.json keeps byte for byte):
//
//   - not listed or not authorized: serial, readiness;
//   - listed (its properties read): serial, model, board, system, slot, root, readiness, boot_id;
//   - ready (rooted, its storage read): then platform, profile, model_mismatch (on a mismatch), cid,
//     storage, encrypted, encryption_state, encryption_type, existing, tf, userdata_bytes, free_bytes,
//     tf_bytes and tf_identity (a TF card that was read), gpt (when scanned), space (an expansion's
//     reclaimable space) and online_shrink (the online eligibility a plan read).
type Device struct {
	Serial    string
	Readiness string
	// Listed: the device answered, and the fields up to BootID were read.
	Listed               bool
	Model, Board, System string
	Slot                 string
	Root                 bool
	BootID               string
	// The rest is set when Readiness is "ready".
	Platform, Profile string
	ModelMismatch     *profile.Warning
	CID               string
	Storage           storage.Inventory
	Encrypted         bool
	EncryptionState   string
	EncryptionType    string
	Existing          bool
	// TF is the card's partition, "" for none (written as null).
	TF            string
	UserdataBytes int64
	FreeBytes     int64
	// TFBytes is set with TFIdentity, when a TF installation's card was read.
	TFBytes      int64
	TFIdentity   *TFIdentity
	GPT          *gpt.Space
	Space        *Space
	OnlineShrink *OnlineEligibility
}

// TFIdentity is what binds a TF installation to its card: the card's CID, the partition's size in
// sectors and its start (as the kernel reports it).
type TFIdentity struct {
	CID     string `json:"cid"`
	Sectors int64  `json:"sectors"`
	Start   string `json:"start"`
}

// Ready reports a rooted device whose storage was read.
func (d *Device) Ready() bool { return d.Readiness == "ready" }

// field is one key of the device as written.
type field struct {
	key   string
	value any
}

// fields are the device's keys as written, in the order the probe learns them.
func (d Device) fields() []field {
	f := []field{{"serial", d.Serial}}
	if d.Listed {
		f = append(f, field{"model", d.Model}, field{"board", d.Board}, field{"system", d.System}, field{"slot", d.Slot},
			field{"root", d.Root})
	}
	f = append(f, field{"readiness", d.Readiness})
	if d.Listed {
		f = append(f, field{"boot_id", d.BootID})
	}
	if !d.Ready() {
		return f
	}
	f = append(f, field{"platform", d.Platform}, field{"profile", d.Profile})
	if d.ModelMismatch != nil {
		f = append(f, field{"model_mismatch", d.ModelMismatch})
	}
	var tf any
	if d.TF != "" {
		tf = d.TF
	}
	f = append(f, field{"cid", d.CID}, field{"storage", d.Storage}, field{"encrypted", d.Encrypted},
		field{"encryption_state", d.EncryptionState}, field{"encryption_type", d.EncryptionType},
		field{"existing", d.Existing}, field{"tf", tf}, field{"userdata_bytes", d.UserdataBytes},
		field{"free_bytes", d.FreeBytes})
	if d.TFIdentity != nil {
		f = append(f, field{"tf_bytes", d.TFBytes}, field{"tf_identity", d.TFIdentity})
	}
	if d.GPT != nil {
		f = append(f, field{"gpt", d.GPT})
	}
	if d.Space != nil {
		f = append(f, field{"space", d.Space})
	}
	if d.OnlineShrink != nil {
		f = append(f, field{"online_shrink", d.OnlineShrink})
	}
	return f
}

// MarshalJSON writes the device's keys in their order, nothing escaped for HTML (the encoder that writes
// the record decides).
func (d Device) MarshalJSON() ([]byte, error) {
	var b bytes.Buffer
	b.WriteByte('{')
	for n, f := range d.fields() {
		if n > 0 {
			b.WriteByte(',')
		}
		key, err := json.Marshal(f.key)
		if err != nil {
			return nil, err
		}
		var value bytes.Buffer
		e := json.NewEncoder(&value)
		e.SetEscapeHTML(false)
		if err := e.Encode(f.value); err != nil {
			return nil, err
		}
		b.Write(key)
		b.WriteByte(':')
		b.Write(bytes.TrimSuffix(value.Bytes(), []byte{'\n'}))
	}
	b.WriteByte('}')
	return b.Bytes(), nil
}

// UnmarshalJSON reads a device as MarshalJSON writes it; an unknown key, a null or a value of another type
// is an error.
func (d *Device) UnmarshalJSON(data []byte) error {
	var m map[string]json.RawMessage
	if err := json.Unmarshal(data, &m); err != nil {
		return err
	}
	read := Device{}
	text := map[string]*string{"serial": &read.Serial, "readiness": &read.Readiness, "model": &read.Model,
		"board": &read.Board, "system": &read.System, "slot": &read.Slot, "boot_id": &read.BootID,
		"platform": &read.Platform, "profile": &read.Profile, "cid": &read.CID,
		"encryption_state": &read.EncryptionState, "encryption_type": &read.EncryptionType}
	flags := map[string]*bool{"root": &read.Root, "encrypted": &read.Encrypted, "existing": &read.Existing}
	sizes := map[string]*int64{"userdata_bytes": &read.UserdataBytes, "free_bytes": &read.FreeBytes,
		"tf_bytes": &read.TFBytes}
	keys := make([]string, 0, len(m))
	for key := range m {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	for _, key := range keys {
		raw := m[key]
		null := bytes.Equal(bytes.TrimSpace(raw), []byte("null"))
		var err error
		switch {
		case key == "tf":
			if !null {
				err = json.Unmarshal(raw, &read.TF)
			}
		case null:
			err = errors.New("null")
		case text[key] != nil:
			err = json.Unmarshal(raw, text[key])
		case flags[key] != nil:
			err = json.Unmarshal(raw, flags[key])
		case sizes[key] != nil:
			err = json.Unmarshal(raw, sizes[key])
		case key == "storage":
			err = json.Unmarshal(raw, &read.Storage)
		case key == "space":
			read.Space = &Space{}
			err = strict(raw, read.Space)
		case key == "online_shrink":
			read.OnlineShrink = &OnlineEligibility{}
			err = strict(raw, read.OnlineShrink)
		case key == "model_mismatch":
			read.ModelMismatch = &profile.Warning{}
			err = strict(raw, read.ModelMismatch)
		case key == "tf_identity":
			read.TFIdentity = &TFIdentity{}
			err = strict(raw, read.TFIdentity)
		case key == "gpt":
			read.GPT = &gpt.Space{}
			err = strict(raw, read.GPT)
		default:
			return fmt.Errorf("device: unknown key %q", key)
		}
		if err != nil {
			return fmt.Errorf("device: %s is not of its type", key)
		}
		if key == "model" {
			read.Listed = true
		}
	}
	if read.Serial == "" || read.Readiness == "" {
		return errors.New("device: no serial or readiness")
	}
	*d = read
	return nil
}
