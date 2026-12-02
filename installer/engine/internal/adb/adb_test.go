package adb

import (
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/vectortest"
)

type vector struct {
	Name    string            `json:"name"`
	Value   string            `json:"value"`
	Secrets []string          `json:"secrets"`
	Expect  vectortest.Expect `json:"expect"`
}

func load(t *testing.T) map[string][]vector {
	var v map[string][]vector
	vectortest.Load(t, "testdata/vectors.json", &v)
	return v
}

// TestTransportVectors: adb_endpoint, wireless_serial, shlex.quote and diagnostics.redact as the backend
// decides them (installer/engine/vectors/generate.py transport).
func TestTransportVectors(t *testing.T) {
	v := load(t)
	for _, c := range v["endpoint"] {
		got, err := Endpoint(c.Value)
		vectortest.Check(t, "endpoint "+c.Name, c.Expect, got, err)
	}
	for _, c := range v["wireless"] {
		vectortest.Check(t, "wireless "+c.Name, c.Expect, WirelessSerial(c.Value), nil)
	}
	for _, c := range v["quote"] {
		vectortest.Check(t, "quote "+c.Name, c.Expect, pystr.ShlexQuote(c.Value), nil)
	}
	for _, c := range v["redact"] {
		vectortest.Check(t, "redact "+c.Name, c.Expect, txn.Redact(c.Value, c.Secrets), nil)
	}
	if len(v["endpoint"]) == 0 || len(v["redact"]) == 0 {
		t.Fatal("no transport vectors")
	}
}

func TestDecodeReplacesEachInvalidByte(t *testing.T) {
	if got := Decode([]byte("ok\xff\xfeé")); got != "ok��é" {
		t.Errorf("Decode = %q", got)
	}
}

func TestCommandAddsTheSerialExceptForServerCommands(t *testing.T) {
	c := &Client{Serial: "S"}
	for args, want := range map[string]string{"shell": "-s S shell", "devices": "devices", "connect": "connect",
		"disconnect": "disconnect", "pull": "-s S pull"} {
		got := c.Command(args)
		if joined := join(got); joined != want {
			t.Errorf("%s: %q", args, joined)
		}
	}
}

func join(list []string) string {
	out := ""
	for i, s := range list {
		if i > 0 {
			out += " "
		}
		out += s
	}
	return out
}
