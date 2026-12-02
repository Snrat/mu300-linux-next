package sig

import (
	"encoding/base64"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type vector struct {
	Name      string `json:"name"`
	Message   string `json:"message"`
	Armored   string `json:"armored"`
	Signers   string `json:"signers"`
	Namespace string `json:"namespace"`
	Now       string `json:"now"`
	Expect    struct {
		Principal *string `json:"principal"`
		Error     *string `json:"error"`
		Exact     bool    `json:"exact"`
	} `json:"expect"`
}

func loadVectors(t *testing.T) []vector {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Vectors []vector `json:"vectors"`
	}
	if err := json.Unmarshal(data, &file); err != nil {
		t.Fatal(err)
	}
	if len(file.Vectors) < 40 {
		t.Fatalf("only %d vectors", len(file.Vectors))
	}
	return file.Vectors
}

// Every vector was decided by installer/backend/fusion_signature.py; the port must agree with each one.
func TestVectorsAgreeWithPython(t *testing.T) {
	for _, v := range loadVectors(t) {
		t.Run(v.Name, func(t *testing.T) {
			message, err := base64.StdEncoding.DecodeString(v.Message)
			if err != nil {
				t.Fatal(err)
			}
			now, err := time.Parse(time.RFC3339, v.Now)
			if err != nil {
				t.Fatal(err)
			}
			principal, err := Verify(message, v.Armored, v.Signers, v.Namespace, now)
			switch {
			case v.Expect.Principal != nil:
				if err != nil || principal != *v.Expect.Principal {
					t.Fatalf("want principal %q, got %q, %v", *v.Expect.Principal, principal, err)
				}
			case err == nil:
				t.Fatalf("want error %q, got principal %q", *v.Expect.Error, principal)
			case v.Expect.Exact && err.Error() != *v.Expect.Error:
				t.Fatalf("want error %q, got %q", *v.Expect.Error, err.Error())
			}
		})
	}
}

func TestReleaseVectorsArePresent(t *testing.T) {
	var real int
	for _, v := range loadVectors(t) {
		if strings.HasPrefix(v.Name, "release: ") {
			real++
		}
	}
	if real < 6 {
		t.Fatalf("the real signed release files are missing from the vectors (%d)", real)
	}
}

func TestCheckBundleUnsigned(t *testing.T) {
	if _, err := CheckBundle([]byte("{}"), nil, "", false, time.Time{}); err == nil ||
		!strings.Contains(err.Error(), "--allow-unsigned") {
		t.Fatalf("an unsigned bundle must be refused by default: %v", err)
	}
	if p, err := CheckBundle([]byte("{}"), nil, "", true, time.Time{}); err != nil || p != "" {
		t.Fatalf("an explicitly allowed unsigned bundle: %q %v", p, err)
	}
	bad := "not a signature"
	if _, err := CheckBundle([]byte("{}"), &bad, "", true, time.Time{}); err == nil {
		t.Fatal("a signature that does not verify must be refused even when unsigned bundles are allowed")
	}
}

func TestRepositorySignersParse(t *testing.T) {
	data, err := os.ReadFile(filepath.Join("..", "..", "..", "backend", "fusion-signers"))
	if err != nil {
		t.Fatal(err)
	}
	entries, err := AllowedSigners(string(data))
	if err != nil || len(entries) == 0 {
		t.Fatalf("installer/backend/fusion-signers: %v (%d entries)", err, len(entries))
	}
	for _, ns := range []string{NamespaceBundle, NamespaceIndex, NamespaceExtension, NamespaceExtensions} {
		if !strings.Contains(entries[0].Options["namespaces"], ns) {
			t.Errorf("the release key does not list %s", ns)
		}
	}
}

func TestSignersAreTheRepositorys(t *testing.T) {
	data, err := os.ReadFile("../../../backend/fusion-signers")
	if err != nil {
		t.Fatal(err)
	}
	if string(data) != Signers {
		t.Fatal("internal/sig/fusion-signers differs from installer/backend/fusion-signers; copy it")
	}
	if _, err := AllowedSigners(Signers); err != nil {
		t.Fatal(err)
	}
}
