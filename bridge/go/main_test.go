package main

import (
	"encoding/json"
	"testing"
)

const vless = `{"protocol":"vless","streamSettings":{"network":"xhttp","security":"reality"}}`

func TestPrivateConfigDropsListenersAndDirectOutbounds(t *testing.T) {
	input := `{
		"inbounds":[{"listen":"0.0.0.0","port":10809,"protocol":"http"}],
		"api":{"tag":"api"},
		"routing":{"rules":[{"outboundTag":"direct"}]},
		"outbounds":[{"protocol":"freedom","tag":"direct"},` + vless + `]
	}`
	sanitized, err := privateConfig([]byte(input))
	if err != nil {
		t.Fatal(err)
	}

	var output map[string]json.RawMessage
	if err := json.Unmarshal(sanitized, &output); err != nil {
		t.Fatal(err)
	}
	if len(output) != 2 || output["log"] == nil || string(output["outbounds"]) != "["+vless+"]" {
		t.Fatalf("unexpected Xray configuration: %s", sanitized)
	}
}

func TestPrivateConfigRequiresOneMatchingOutbound(t *testing.T) {
	for _, input := range []string{
		`{"outbounds":[{"protocol":"freedom"}]}`,
		`{"outbounds":[` + vless + `,` + vless + `]}`,
		`invalid JSON`,
	} {
		if _, err := privateConfig([]byte(input)); err == nil {
			t.Fatalf("accepted %q", input)
		}
	}
}
