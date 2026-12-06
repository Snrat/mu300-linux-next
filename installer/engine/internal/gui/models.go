package gui

import (
	"sort"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// The pages name models, never the installer's internal names: a package's product ("mu300", "u30pro",
// "f50pro") and the Android profile a device is recognised as (internal/profile/models.json: "u30air", "f50",
// "v50", "u30pro", "f50pro", "mu300-family") are names of the code. "mu300" in particular is a product that
// installs on several models; shown next to "f50pro" it read as one model beside another.

// androidModels are the models of the Android profiles, in Chinese and English.
var androidModels = map[string][2]string{
	"u30air": {"U30 Air", "U30 Air"},
	"f50":    {"F50（MU300）", "F50 (MU300)"},
	"v50":    {"V50", "V50"},
	"u30pro": {"U30 Pro", "U30 Pro"},
	"f50pro": {"F50 Pro", "F50 Pro"},
}

// productModels are the models a product installs on (models.json "expected_models"; the U30 Pro product
// also serves the M3 Pro, MU5358E), in the order the pages list products.
var productModels = []struct {
	product string
	models  []string
}{
	{"mu300", []string{"MU300", "F50", "V50", "U30 Air", "M3"}},
	{"u30pro", []string{"U30 Pro", "M3 Pro"}},
	{"f50pro", []string{"F50 Pro"}},
}

func (l Lang) list(names []string) string {
	if l == English {
		return strings.Join(names, ", ")
	}
	return strings.Join(names, "、")
}

func (l Lang) productNames(product string) []string {
	for _, p := range productModels {
		if p.product == product {
			return p.models
		}
	}
	if product == "" {
		return nil
	}
	return []string{product}
}

// ProductModels are the models PRODUCT (a package's profile) installs on.
func (l Lang) ProductModels(product string) string { return l.list(l.productNames(product)) }

// BundleModels are the models of a bundle's PRODUCTS, every model once, in the products' order.
func (l Lang) BundleModels(products []string) string {
	rank := func(product string) int {
		for i, p := range productModels {
			if p.product == product {
				return i
			}
		}
		return len(productModels)
	}
	sorted := append([]string(nil), products...)
	sort.SliceStable(sorted, func(i, j int) bool { return rank(sorted[i]) < rank(sorted[j]) })
	var names []string
	for _, product := range sorted {
		names = append(names, l.productNames(product)...)
	}
	return l.list(names)
}

// DeviceModel is the model DEVICE was recognised as; its reported model when it was not recognised.
func (l Lang) DeviceModel(device *txn.Device) string {
	if device == nil {
		return ""
	}
	if names, ok := androidModels[device.Profile]; ok {
		if l == English {
			return names[1]
		}
		return names[0]
	}
	return device.Model
}
