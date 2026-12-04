package txn

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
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
	Space        *omap.Map
	OnlineShrink *omap.Map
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

// ordered is the device as written.
func (d Device) ordered() *omap.Map {
	m := omap.Of("serial", d.Serial)
	if d.Listed {
		for _, kv := range [][2]any{{"model", d.Model}, {"board", d.Board}, {"system", d.System}, {"slot", d.Slot},
			{"root", d.Root}} {
			m.Set(kv[0].(string), kv[1])
		}
	}
	m.Set("readiness", d.Readiness)
	if d.Listed {
		m.Set("boot_id", d.BootID)
	}
	if !d.Ready() {
		return m
	}
	m.Set("platform", d.Platform)
	m.Set("profile", d.Profile)
	if d.ModelMismatch != nil {
		m.Set("model_mismatch", d.ModelMismatch)
	}
	m.Set("cid", d.CID)
	m.Set("storage", d.Storage)
	m.Set("encrypted", d.Encrypted)
	m.Set("encryption_state", d.EncryptionState)
	m.Set("encryption_type", d.EncryptionType)
	m.Set("existing", d.Existing)
	if d.TF == "" {
		m.Set("tf", nil)
	} else {
		m.Set("tf", d.TF)
	}
	m.Set("userdata_bytes", d.UserdataBytes)
	m.Set("free_bytes", d.FreeBytes)
	if d.TFIdentity != nil {
		m.Set("tf_bytes", d.TFBytes)
		m.Set("tf_identity", d.TFIdentity)
	}
	if d.GPT != nil {
		m.Set("gpt", d.GPT)
	}
	if d.Space != nil {
		m.Set("space", d.Space)
	}
	if d.OnlineShrink != nil {
		m.Set("online_shrink", d.OnlineShrink)
	}
	return m
}

// MarshalJSON writes the device's keys in their order (the encoder that writes the record decides the
// escaping, as for any ordered map).
func (d Device) MarshalJSON() ([]byte, error) { return d.ordered().MarshalJSON() }

// UnmarshalJSON reads a device as MarshalJSON writes it; an unknown key or a value of another type is an
// error. The storage inventory keeps its order and its integers.
func (d *Device) UnmarshalJSON(data []byte) error {
	var m omap.Map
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
	for _, key := range m.Keys() {
		value := m.Value(key)
		ok := true
		switch {
		case text[key] != nil:
			*text[key], ok = value.(string)
		case flags[key] != nil:
			*flags[key], ok = value.(bool)
		case sizes[key] != nil:
			n, isNumber := value.(json.Number)
			size, err := n.Int64()
			*sizes[key], ok = size, isNumber && err == nil
		case key == "tf":
			if value != nil {
				read.TF, ok = value.(string)
			}
		case key == "storage":
			var inventory *omap.Map
			if inventory, ok = value.(*omap.Map); ok {
				read.Storage = storage.NewInventory()
				for _, k := range inventory.Keys() {
					item := inventory.Value(k)
					// the inventory's integers are int64, as the probe set them
					if n, isNumber := item.(json.Number); isNumber {
						i, err := n.Int64()
						item, ok = i, ok && err == nil
					}
					read.Storage.Set(k, item)
				}
			}
		case key == "space" || key == "online_shrink":
			var object *omap.Map
			if object, ok = value.(*omap.Map); ok {
				if key == "space" {
					read.Space = object
				} else {
					read.OnlineShrink = object
				}
			}
		case key == "model_mismatch":
			read.ModelMismatch = &profile.Warning{}
			ok = typed(value, read.ModelMismatch)
		case key == "tf_identity":
			read.TFIdentity = &TFIdentity{}
			ok = typed(value, read.TFIdentity)
		case key == "gpt":
			read.GPT = &gpt.Space{}
			ok = typed(value, read.GPT)
		default:
			return fmt.Errorf("device: unknown key %q", key)
		}
		if !ok {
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

// typed decodes VALUE (an ordered map read back) into TARGET, strictly.
func typed(value any, target any) bool {
	object, ok := value.(*omap.Map)
	if !ok {
		return false
	}
	data, err := object.MarshalJSON()
	if err != nil {
		return false
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	return d.Decode(target) == nil
}
