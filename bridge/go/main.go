package main

/*
#include <stdlib.h>
*/
import "C"

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"os"
	"sync"

	xnet "github.com/xtls/xray-core/common/net"
	"github.com/xtls/xray-core/core"
	_ "github.com/xtls/xray-core/main/distro/all"
)

var engine struct {
	sync.Mutex
	instance *core.Instance
}

//export codex_xray_start
func codex_xray_start(path *C.char) *C.char {
	engine.Lock()
	defer engine.Unlock()
	if engine.instance != nil {
		return C.CString("Xray is already running")
	}
	data, err := os.ReadFile(C.GoString(path))
	if err != nil {
		return C.CString("cannot read the Xray client config: " + err.Error())
	}
	config, err := privateConfig(data)
	if err != nil {
		return C.CString(err.Error())
	}
	instance, err := core.StartInstance("json", config)
	if err != nil {
		return C.CString("cannot initialize the VLESS/XHTTP/REALITY outbound")
	}
	engine.instance = instance
	return nil
}

// Use a single outbound and no inbounds. Rebuilding the root also prevents an
// imported Happ profile from starting its API, listeners, or routing rules.
func privateConfig(data []byte) ([]byte, error) {
	var input struct {
		Outbounds []json.RawMessage
	}
	if err := json.Unmarshal(data, &input); err != nil {
		return nil, errors.New("the Xray client config must be valid JSON")
	}

	var selected json.RawMessage
	for _, raw := range input.Outbounds {
		var outbound struct {
			Protocol       string
			StreamSettings struct {
				Network  string
				Security string
			}
		}
		if err := json.Unmarshal(raw, &outbound); err != nil {
			return nil, errors.New("invalid Xray outbound")
		}
		if outbound.Protocol != "vless" ||
			outbound.StreamSettings.Network != "xhttp" ||
			outbound.StreamSettings.Security != "reality" {
			continue
		}
		if selected != nil {
			return nil, errors.New("select exactly one VLESS outbound using XHTTP and REALITY")
		}
		selected = raw
	}
	if selected == nil {
		return nil, errors.New("expected a VLESS outbound using XHTTP and REALITY")
	}
	return json.Marshal(map[string]any{
		"outbounds": []json.RawMessage{selected},
		"log":       map[string]string{"loglevel": "warning"},
	})
}

//export codex_xray_connect
func codex_xray_connect(fd C.int, host *C.char, port C.ushort) *C.char {
	// Ownership of fd transfers to Go on every return path.
	file := os.NewFile(uintptr(fd), "codex-xray")
	if file == nil {
		return C.CString("invalid Xray socket descriptor")
	}
	local, err := net.FileConn(file)
	file.Close()
	if err != nil {
		return C.CString("cannot open private Xray socket: " + err.Error())
	}

	engine.Lock()
	instance := engine.instance
	engine.Unlock()
	if instance == nil {
		local.Close()
		return C.CString("Xray is not running")
	}
	destination := xnet.TCPDestination(xnet.ParseAddress(C.GoString(host)), xnet.Port(port))
	go relay(instance, local, destination)
	return nil
}

func relay(instance *core.Instance, local net.Conn, destination xnet.Destination) {
	defer local.Close()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	upstream, err := core.Dial(ctx, instance, destination)
	if err != nil {
		// Only the local handshake sees this message. Avoid exposing profile data.
		local.Write([]byte{1})
		return
	}
	defer upstream.Close()
	if _, err := local.Write([]byte{0}); err != nil {
		return
	}

	// Closing either connection on return wakes the other copy. HTTP and
	// WebSocket use full-duplex streams and keep the write side open.
	done := make(chan struct{}, 1)
	go func() {
		io.Copy(upstream, local)
		done <- struct{}{}
	}()
	go func() {
		io.Copy(local, upstream)
		done <- struct{}{}
	}()
	<-done
}

func main() {}
