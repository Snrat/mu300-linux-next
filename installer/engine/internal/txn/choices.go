package txn

import (
	"encoding/json"
	"math"
	"regexp"
	"sort"
	"strconv"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// Choices are what the user chose for an operation: the plan request's "choices", kept in the record.
// A text option is "" and a switch false while it is not chosen, and the record then leaves it out; only
// grow, which is on unless switched off, and erase_card, a decision once made, keep an explicit false.
type Choices struct {
	// AllowUnsignedExtensions accepts unsigned extension packages (D29).
	AllowUnsignedExtensions bool `json:"allow_unsigned_extensions,omitempty"`
	// APN is the mobile data APN the installation sets (D28).
	APN string `json:"apn,omitempty"`
	// Extensions are the extension package files the image gets (D29), and the bundles ExtensionIDs choose
	// from (D66).
	Extensions []string `json:"extensions,omitempty"`
	// ExtensionIDs are the packages the image gets from the bundles in Extensions (G8, D66).
	ExtensionIDs []string `json:"extension_ids,omitempty"`
	// EraseCard is nil until the user chose, for a removal whose root is on the TF card, whether the card
	// is erased too (INSTALLER-MIGRATION 7.6, G9c-3); erasing it is confirmed with ERASE (D3).
	EraseCard *bool `json:"erase_card,omitempty"`
	// Grow is nil (on) unless the user chose whether OpenWrt grows its filesystem over the partition.
	Grow *bool `json:"grow,omitempty"`
	// Host is the address of the installed OpenWrt, when the user gave one.
	Host string `json:"host,omitempty"`
	// HotspotSSID is the hotspot name the installation sets (D28).
	HotspotSSID string `json:"hotspot_ssid,omitempty"`
	Method      string `json:"method"`
	// RepairBoot lets a temporary boot repair the installed boot first.
	RepairBoot bool `json:"repair_boot,omitempty"`
	// ShrinkStrategy "format" erases Android's data instead of shrinking it online.
	ShrinkStrategy string `json:"shrink_strategy,omitempty"`
	// SizeGiB is the OpenWrt size as the request wrote it, "" for the default (4 GiB).
	SizeGiB json.Number `json:"size_gib,omitempty"`
	// Wipe erases Android's data.
	Wipe bool `json:"wipe,omitempty"`
}

// Size is the OpenWrt size in GiB.
func (c Choices) Size() float64 {
	if c.SizeGiB == "" {
		return 4
	}
	size, _ := strconv.ParseFloat(c.SizeGiB.String(), 64)
	return size
}

// Grows reports whether OpenWrt grows its filesystem over the whole partition.
func (c Choices) Grows() bool { return c.Grow == nil || *c.Grow }

// SizeChoice is SIZE GiB as the size_gib choice: the number as JSON writes it (for the sizes a plan accepts).
func SizeChoice(size float64) json.Number { return json.Number(strconv.FormatFloat(size, 'f', -1, 64)) }

func errSize() error {
	return fault.New(fault.Invalid, "Size must be a positive number / 容量必须为正数")
}

func errExtensions() error {
	return fault.New(fault.Invalid, "extensions must list extension package files / extensions 必须列出扩展包文件")
}

func errExtensionIDs() error {
	return fault.New(fault.Invalid, "extension_ids must list different extension ids / extension_ids 必须列出互不相同的扩展 id")
}

// extensionID is an extension's id as a package's manifest and the catalog write it.
var extensionID = regexp.MustCompile(`^[a-z][a-z0-9_-]{0,31}$`)

// validIDs reports a list of different extension ids.
func validIDs(ids []string) bool {
	seen := map[string]bool{}
	for _, id := range ids {
		if !extensionID.MatchString(id) || seen[id] {
			return false
		}
		seen[id] = true
	}
	return true
}

// positiveSize reports a size that is a finite positive number.
func positiveSize(n json.Number) bool {
	size, err := strconv.ParseFloat(n.String(), 64)
	return err == nil && !math.IsInf(size, 0) && !math.IsNaN(size) && size > 0
}

// Check refuses choices no plan can use: a size that is not a positive number, or an extension without
// its file. (ParseChoices checks the same, with the types of the request's values.)
func (c Choices) Check() error {
	if c.SizeGiB != "" && !positiveSize(c.SizeGiB) {
		return errSize()
	}
	for _, name := range c.Extensions {
		if name == "" {
			return errExtensions()
		}
	}
	if !validIDs(c.ExtensionIDs) {
		return errExtensionIDs()
	}
	if c.EraseCard != nil && c.Method != "uninstall" {
		return errEraseCard()
	}
	return nil
}

func errEraseCard() error {
	return fault.New(fault.Invalid, "erase_card applies to a removal only / erase_card 只用于卸载")
}

// ParseChoices is the Choices of a decoded JSON object (numbers as json.Number), checked as a whole: an
// unknown key or a value of the wrong type is refused (contract D36).
func ParseChoices(v any) (Choices, error) {
	m, ok := v.(map[string]any)
	if !ok {
		return Choices{}, fault.New(fault.Attribute, "the choices are not an object")
	}
	if _, present := m["method"]; !present {
		return Choices{}, fault.MissingKey("method")
	}
	keys := make([]string, 0, len(m))
	for key := range m {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	var c Choices
	for _, key := range keys {
		value := m[key]
		switch key {
		case "method", "apn", "hotspot_ssid", "host", "shrink_strategy":
			text, ok := value.(string)
			if !ok {
				return Choices{}, fault.New(fault.Invalid, "%s must be text / %s 必须是文本", key, key)
			}
			switch key {
			case "method":
				c.Method = text
			case "apn":
				c.APN = text
			case "hotspot_ssid":
				c.HotspotSSID = text
			case "host":
				c.Host = text
			default:
				c.ShrinkStrategy = text
			}
		case "wipe", "repair_boot", "grow", "erase_card":
			flag, ok := value.(bool)
			if !ok {
				return Choices{}, fault.New(fault.Invalid, "%s must be true or false / %s 必须是 true 或 false", key, key)
			}
			switch key {
			case "wipe":
				c.Wipe = flag
			case "repair_boot":
				c.RepairBoot = flag
			case "erase_card":
				c.EraseCard = &flag
			default:
				c.Grow = &flag
			}
		case "allow_unsigned_extensions":
			if value != true {
				return Choices{}, fault.New(fault.Invalid, "allow_unsigned_extensions accepts only true / allow_unsigned_extensions 只接受 true")
			}
			c.AllowUnsignedExtensions = true
		case "extensions":
			list, ok := value.([]any)
			files := make([]string, 0, len(list))
			for _, item := range list {
				name, isText := item.(string)
				if !isText || name == "" {
					ok = false
					break
				}
				files = append(files, name)
			}
			if !ok {
				return Choices{}, errExtensions()
			}
			c.Extensions = files
		case "extension_ids":
			list, ok := value.([]any)
			ids := make([]string, 0, len(list))
			for _, item := range list {
				id, isText := item.(string)
				if !isText {
					ok = false
					break
				}
				ids = append(ids, id)
			}
			if !ok || !validIDs(ids) {
				return Choices{}, errExtensionIDs()
			}
			c.ExtensionIDs = ids
		case "size_gib":
			n, ok := value.(json.Number)
			if !ok || !positiveSize(n) {
				return Choices{}, errSize()
			}
			c.SizeGiB = n
		default:
			return Choices{}, fault.New(fault.Invalid, "Unknown choice / 未知的选项: %s", key)
		}
	}
	if c.EraseCard != nil && c.Method != "uninstall" {
		return Choices{}, errEraseCard()
	}
	return c, nil
}
