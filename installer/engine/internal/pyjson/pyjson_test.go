package pyjson

import "testing"

// The expected texts are json.dumps(value, sort_keys=True, separators=(',', ':')) from CPython 3.14.
func TestDumpsMatchesPython(t *testing.T) {
	cases := []struct{ in, want string }{
		{`{"b":1,"a":[true,false,null,0,-0,12345678901234567890],"\u00e9":"x"}`,
			`{"a":[true,false,null,0,0,12345678901234567890],"b":1,"\u00e9":"x"}`},
		{`{"s":"quote\" back\\ nl\n tab\t cr\r bs\b ff\f del\u007f nul\u0000 \u00e9 \u4e2d \u2028 \ud83d\ude00"}`,
			`{"s":"quote\" back\\ nl\n tab\t cr\r bs\b ff\f del\u007f nul\u0000 \u00e9 \u4e2d \u2028 \ud83d\ude00"}`},
		{`{"f":[0.1,1.0,100.0,1e16,1.5e-07,0.0001,-0.0,123456789.125,2.5e300]}`,
			`{"f":[0.1,1.0,100.0,1e+16,1.5e-07,0.0001,-0.0,123456789.125,2.5e+300]}`},
		{`{"z":{},"y":[],"x":{"b":{"d":1,"c":2},"a":""}}`,
			`{"x":{"a":"","b":{"c":2,"d":1}},"y":[],"z":{}}`},
	}
	for _, c := range cases {
		v, err := Decode([]byte(c.in))
		if err != nil {
			t.Fatal(err)
		}
		got, err := Dumps(v)
		if err != nil || got != c.want {
			t.Errorf("%s:\n got %s %v\nwant %s", c.in, got, err, c.want)
		}
	}
}

func TestDuplicateKeysKeepFirstPositionAndLastValue(t *testing.T) {
	v, err := Decode([]byte(`{"a":1,"b":2,"a":3}`))
	if err != nil {
		t.Fatal(err)
	}
	o := v.(*Object)
	if len(o.Keys) != 2 || o.Keys[0] != "a" || o.Values["a"].(interface{ String() string }).String() != "3" {
		t.Fatalf("%v %v", o.Keys, o.Values)
	}
}

func TestNumberKinds(t *testing.T) {
	v, _ := Decode([]byte(`[420, 420.0, 4.2e2, true, "420"]`))
	list := v.([]any)
	for i, want := range []bool{true, true, true, false, false} {
		if Equals(list[i], 420) != want {
			t.Errorf("item %d: Equals %v", i, !want)
		}
	}
	if !IsInt(list[0]) || IsInt(list[1]) || IsInt(list[2]) {
		t.Error("only a literal without fraction or exponent is a Python int")
	}
}
