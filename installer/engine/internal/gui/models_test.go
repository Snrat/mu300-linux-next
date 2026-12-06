package gui

import (
	"encoding/json"
	"os"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Every Android profile and product of the model table has the models the pages show, and no internal name
// reaches the pages (a bundle listed "f50pro, mu300, u30pro": the user read "mu300" as a model).
func TestModelsNameEveryProfileAndProduct(t *testing.T) {
	data, err := os.ReadFile("../profile/models.json")
	if err != nil {
		t.Fatal(err)
	}
	var table struct {
		Rules []struct {
			Profile string `json:"profile"`
		} `json:"rules"`
		NativeProfiles []string `json:"native_profiles"`
		Products       map[string]struct {
			PerName []string `json:"per_name"`
			Product string   `json:"product"`
		} `json:"products"`
	}
	if err := json.Unmarshal(data, &table); err != nil {
		t.Fatal(err)
	}
	for _, r := range table.Rules {
		if _, ok := androidModels[r.Profile]; !ok {
			t.Errorf("Android profile %s has no model name", r.Profile)
		}
	}
	products := []string{}
	for _, p := range table.Products {
		products = append(products, p.PerName...)
		if p.Product != "" {
			products = append(products, p.Product)
		}
	}
	for _, product := range products {
		if names := Chinese.productNames(product); len(names) == 0 || names[0] == product {
			t.Errorf("product %s has no models", product)
		}
	}

	zh := Chinese.BundleModels([]string{"f50pro", "mu300", "u30pro"})
	if zh != "MU300、F50、V50、U30 Air、M3、U30 Pro、M3 Pro、F50 Pro" {
		t.Errorf("bundle: %s", zh)
	}
	if en := English.BundleModels([]string{"u30pro"}); en != "U30 Pro, M3 Pro" {
		t.Errorf("bundle: %s", en)
	}
	for _, text := range []string{zh, Chinese.ProductModels("mu300"), Chinese.ProductModels("f50pro")} {
		for _, internal := range []string{"mu300", "u30pro", "f50pro"} {
			if strings.Contains(text, internal) {
				t.Errorf("%q shows the internal name %s", text, internal)
			}
		}
	}

	if got := Chinese.DeviceModel(&txn.Device{Model: "MU5352", Profile: "u30air"}); got != "U30 Air" {
		t.Errorf("U30 Air: %s", got)
	}
	if got := English.DeviceModel(&txn.Device{Model: "MU300", Profile: "f50"}); got != "F50 (MU300)" {
		t.Errorf("F50: %s", got)
	}
	// not recognised: the model the device reports, not the family's internal name
	if got := Chinese.DeviceModel(&txn.Device{Model: "ZTE X9", Profile: "mu300-family"}); got != "ZTE X9" {
		t.Errorf("unrecognised: %s", got)
	}
	if Chinese.DeviceModel(nil) != "" {
		t.Error("no device: no model")
	}
}
