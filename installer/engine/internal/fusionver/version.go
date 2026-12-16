// Package fusionver has the version rules of Fusion releases: what a build's version names, and which is newer.
package fusionver

import (
	"regexp"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// The release version rules of installer/backend/fusion_index.py.
var (
	versionRE = regexp.MustCompile(`^fusion-([0-9]+(?:\.[0-9]+){2})(?:-([a-z0-9][a-z0-9.]*))?$`)
	privateRE = regexp.MustCompile(`^(fusion-[0-9]+(?:\.[0-9]+){2}(?:-[a-z0-9][a-z0-9.]*)?)-r[0-9]{8}\.[0-9]{6}(?:-.+)?$`)
)

// Key is version_key: the numbers, then a release above its suffixed builds, then the suffix.
type Key struct {
	numbers []string // digits without leading zeros
	final   bool     // no suffix
	suffix  string
}

// VersionKey is fusion_index.version_key.
func VersionKey(version string) (Key, error) {
	m := versionRE.FindStringSubmatch(version)
	if m == nil {
		return Key{}, fault.New(fault.Invalid, "Not a Fusion release version: %q", version)
	}
	var numbers []string
	for _, part := range strings.Split(m[1], ".") {
		part = strings.TrimLeft(part, "0")
		numbers = append(numbers, part)
	}
	return Key{numbers: numbers, final: m[2] == "", suffix: m[2]}, nil
}

// Compare orders two keys as Python orders their tuples.
func (k Key) Compare(o Key) int {
	for i := range k.numbers {
		a, b := k.numbers[i], o.numbers[i]
		if len(a) != len(b) {
			if len(a) < len(b) {
				return -1
			}
			return 1
		}
		if c := strings.Compare(a, b); c != 0 {
			return c
		}
	}
	if k.final != o.final {
		if o.final {
			return -1
		}
		return 1
	}
	return strings.Compare(k.suffix, o.suffix)
}

// ReleaseVersion is fusion_index.release_version: fusion-1.0.0 from a build's private version.
func ReleaseVersion(private string) (string, error) {
	m := privateRE.FindStringSubmatch(private)
	if m == nil {
		return "", fault.New(fault.Invalid, "Not a Fusion build version: %q", private)
	}
	if _, err := VersionKey(m[1]); err != nil {
		return "", err
	}
	return m[1], nil
}
