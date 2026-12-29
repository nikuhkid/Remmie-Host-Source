// Remmie's optional local relay. The original caddy.exe remains the fallback.
package main

import (
	"crypto/hmac"
	"crypto/sha1"
	"encoding/base64"
	"encoding/binary"
	"fmt"
	"io"
	"net"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"github.com/caddyserver/caddy/v2"
	caddycmd "github.com/caddyserver/caddy/v2/cmd"
	_ "github.com/caddyserver/caddy/v2/modules/standard"
	_ "github.com/mholt/caddy-l4"
	"github.com/mholt/caddy-l4/layer4"
	"github.com/pion/turn/v5"
	"golang.org/x/net/netutil"
)

func init() {
	caddy.RegisterModule(TurnApp{})
	caddy.RegisterModule(StunMatcher{})
}

// StunMatcher reads only the fixed STUN header, before any slow HTTP matcher.
// TURN ChannelData is only sent after the initial Allocate request has routed
// the entire TCP connection; it is never reclassified packet by packet.
type StunMatcher struct{}

func (StunMatcher) CaddyModule() caddy.ModuleInfo {
	return caddy.ModuleInfo{ID: "layer4.matchers.remmie_stun", New: func() caddy.Module { return new(StunMatcher) }}
}

func (*StunMatcher) Match(cx *layer4.Connection) (bool, error) {
	b := make([]byte, 8)
	_, err := io.ReadFull(cx, b)
	if err != nil { return false, err }
	return b[0]&0xc0 == 0 && binary.BigEndian.Uint32(b[4:]) == 0x2112a442, nil
}

// TurnApp never forwards to arbitrary Internet peers: the peer is this host's
// LAN address. Only the client-to-home leg uses TURN/TCP or TURN/TLS.
type TurnApp struct {
	Listen string `json:"listen"`
	RelayAddress string `json:"relay_address"`
	Secret string `json:"secret"`
	server *turn.Server
	listener net.Listener
	allocations atomic.Int32
}

func (TurnApp) CaddyModule() caddy.ModuleInfo {
	return caddy.ModuleInfo{ID: "remmie_turn", New: func() caddy.Module { return new(TurnApp) }}
}

func (a *TurnApp) Start() error {
	ip := net.ParseIP(a.RelayAddress)
	addr, err := net.ResolveTCPAddr("tcp4", a.Listen)
	if err != nil || addr == nil || !addr.IP.IsLoopback() || ip == nil || len(a.Secret) < 32 {
		return fmt.Errorf("invalid local TURN configuration")
	}
	a.listener, err = net.ListenTCP("tcp4", addr)
	if err != nil { return err }
	a.listener = netutil.LimitListener(a.listener, 32)
	a.server, err = turn.NewServer(turn.ServerConfig{
		Realm: "remmie",
		AuthHandler: func(r *turn.RequestAttributes) (string, []byte, bool) {
			parts := strings.SplitN(r.Username, ":", 2)
			if len(parts) != 2 || len(parts[1]) < 16 || len(parts[1]) > 128 { return "", nil, false }
			expires, e := strconv.ParseInt(parts[0], 10, 64)
			now := time.Now().Unix()
			if e != nil || expires < now || expires > now+43260 { return "", nil, false }
			mac := hmac.New(sha1.New, []byte(a.Secret)); mac.Write([]byte(r.Username))
			credential := base64.StdEncoding.EncodeToString(mac.Sum(nil))
			return r.Username, turn.GenerateAuthKey(r.Username, "remmie", credential), true
		},
		QuotaHandler: func(string, string, net.Addr) bool { return a.allocations.Load() < 16 },
		EventHandler: turn.EventHandler{
			OnAllocationCreated: func(net.Addr, net.Addr, string, string, string, net.Addr, int) { a.allocations.Add(1) },
			OnAllocationDeleted: func(net.Addr, net.Addr, string, string, string) { a.allocations.Add(-1) },
		},
		ListenerConfigs: []turn.ListenerConfig{{
			Listener: a.listener,
			RelayAddressGenerator: &turn.RelayAddressGeneratorStatic{RelayAddress: ip, Address: a.RelayAddress},
			PermissionHandler: func(_ net.Addr, peer net.IP) bool { return peer.Equal(ip) },
		}},
	})
	if err != nil { a.listener.Close() }
	return err
}

func (a *TurnApp) Stop() error {
	if a.server != nil { return a.server.Close() }
	if a.listener != nil { return a.listener.Close() }
	return nil
}

func main() { caddycmd.Main() }

var _ caddy.App = (*TurnApp)(nil)
var _ layer4.ConnMatcher = (*StunMatcher)(nil)
