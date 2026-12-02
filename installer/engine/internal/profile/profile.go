// Package profile identifies the Fusion model of an Android device from its properties.
//
// The rules are data (models.json, embedded); the code only knows the kinds of rule. They port
// installer/backend/model_compat.py (mu300_android, fusion_profile): a device that does not match the
// selected package is not refused outright but reported with a Warning, which the user has to answer
// with an explicit "yes" (AGENTS.md: a model-name mismatch is a typed yes decision, not an allowlist).
package profile

import (
	_ "embed"
	"encoding/json"
	"errors"
	"regexp"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

//go:embed models.json
var modelsJSON []byte

type match struct {
	Platform   string   `json:"platform"`
	NamesAll   []string `json:"names_all"`
	NamesExact []string `json:"names_exact"`
}

type rule struct {
	Profile        string   `json:"profile"`
	NamesAny       []string `json:"names_any"`
	NamesFullmatch []string `json:"names_fullmatch"`
	TextSearch     string   `json:"text_search"`
	Match          match    `json:"match"`
	ExpectedBoard  *string  `json:"expected_board"`

	fullmatch []*regexp.Regexp
	search    *regexp.Regexp
}

type models struct {
	Rules            []*rule             `json:"rules"`
	UnmatchedProfile string              `json:"unmatched_profile"`
	NativeProfiles   []string            `json:"native_profiles"`
	ExpectedModels   map[string][]string `json:"expected_models"`
	Products         struct {
		UMS9632 struct {
			PerName []string `json:"per_name"`
		} `json:"ums9632"`
		UMS9620 struct {
			Profiles []string `json:"profiles"`
			Product  string   `json:"product"`
		} `json:"ums9620"`
	} `json:"products"`
}

var data = mustLoad()

func mustLoad() *models {
	var m models
	if err := json.Unmarshal(modelsJSON, &m); err != nil {
		panic("profile: models.json: " + err.Error())
	}
	for _, r := range m.Rules {
		for _, p := range r.NamesFullmatch {
			r.fullmatch = append(r.fullmatch, regexp.MustCompile(`^(?:`+p+`)$`))
		}
		if r.TextSearch != "" {
			r.search = regexp.MustCompile(r.TextSearch)
		}
	}
	return &m
}

// Warning describes a device that does not match the expected profile (model_compat's warning dict).
type Warning struct {
	ExpectedProfile string   `json:"expected_profile"`
	ExpectedModels  []string `json:"expected_models"`
	ExpectedBoard   *string  `json:"expected_board"`
	ActualModel     string   `json:"actual_model"`
	ActualBoard     string   `json:"actual_board"`
	ActualPlatform  string   `json:"actual_platform"`
}

func has(list []string, item string) bool {
	for _, v := range list {
		if v == item {
			return true
		}
	}
	return false
}

func (r *rule) applies(names []string, text string) bool {
	for _, n := range names {
		if has(r.NamesAny, n) {
			return true
		}
		for _, re := range r.fullmatch {
			if re.MatchString(n) {
				return true
			}
		}
	}
	return r.search != nil && r.search.MatchString(text)
}

func (r *rule) matches(names []string, platform string) bool {
	if r.Match.Platform != "" && platform != r.Match.Platform {
		return false
	}
	for _, n := range r.Match.NamesAll {
		if !has(names, n) {
			return false
		}
	}
	if r.Match.NamesExact != nil {
		if len(names) != len(r.Match.NamesExact) {
			return false
		}
		for i := range names {
			if names[i] != r.Match.NamesExact[i] {
				return false
			}
		}
	}
	return true
}

// Android returns the profile of an Android identity and, when it is not the expected one, a Warning.
// expected is "mu300-family" (any UMS9620 MU300 model) or a native profile ("u30pro", "f50pro").
func Android(model, board, platform, expected string) (string, *Warning) {
	names := []string{strings.ToUpper(pystr.Strip(model)), strings.ToUpper(pystr.Strip(board))}
	text := model + "\n" + board
	stripped := pystr.Strip(platform) // the warning keeps the platform as reported, like model_compat
	profile, matched := data.UnmatchedProfile, false
	var expectedBoard *string
	for _, r := range data.Rules {
		if r.applies(names, text) {
			profile, matched, expectedBoard = r.Profile, r.matches(names, stripped), r.ExpectedBoard
			break
		}
	}
	if has(data.NativeProfiles, expected) {
		matched = matched && profile == expected
	} else {
		matched = matched && !has(data.NativeProfiles, profile)
	}
	if matched {
		return profile, nil
	}
	models := data.ExpectedModels["default"]
	if m, ok := data.ExpectedModels[expected]; ok {
		models = m
	}
	return profile, &Warning{ExpectedProfile: expected, ExpectedModels: append([]string(nil), models...),
		ExpectedBoard: expectedBoard, ActualModel: model, ActualBoard: board, ActualPlatform: platform}
}

// ErrUnknown is returned when the properties do not identify exactly one Fusion product.
var ErrUnknown = errors.New("Device does not uniquely match a Fusion profile / 无法唯一识别融合版机型")

// Product returns the Fusion payload ("mu300", "u30pro" or "f50pro") for ro.product.model,
// ro.product.device and ro.board.platform.
func Product(model, board, platform string) (string, error) {
	model, board, platform = pystr.Strip(model), pystr.Strip(board), pystr.Strip(platform)
	if model == "" || board == "" || platform == "" {
		return "", errors.New("Android did not report the model, board and SoC")
	}
	switch platform {
	case "ums9632":
		found := map[string]bool{}
		for _, name := range []string{model, board} {
			for _, p := range data.Products.UMS9632.PerName {
				if _, w := Android(name, "", platform, p); w == nil {
					found[p] = true
				}
			}
		}
		if len(found) == 1 {
			for p := range found {
				return p, nil
			}
		}
	case "ums9620":
		if p, w := Android(model, board, platform, data.UnmatchedProfile); w == nil && has(data.Products.UMS9620.Profiles, p) {
			return data.Products.UMS9620.Product, nil
		}
	}
	return "", ErrUnknown
}
