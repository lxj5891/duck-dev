// Standalone LAN transport for the upstream mediad web client on the A733.
// The page, signalling and data channel have no dependency on account services.
package main

import (
	"bufio"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/pion/webrtc/v4"
	"golang.org/x/net/websocket"
)

type lanServer struct {
	services *lanServices
	page     []byte
	active   chan struct{}
	pagePort string
	robot    string
	name     string
}

func localAddr(r *http.Request) bool {
	host, _, err := net.SplitHostPort(r.Host)
	addr, ok := r.Context().Value(http.LocalAddrContextKey).(net.Addr)
	if err != nil || !ok {
		return false
	}
	lip, _, _ := net.SplitHostPort(addr.String())
	rip, _, _ := net.SplitHostPort(r.RemoteAddr)
	peer := net.ParseIP(rip)
	dst := net.ParseIP(host)
	return dst != nil && dst.Equal(net.ParseIP(lip)) && (peer.IsPrivate() || peer.IsLoopback() || peer.IsLinkLocalUnicast())
}
func (s *lanServer) home(w http.ResponseWriter, r *http.Request) {
	if !localAddr(r) {
		http.Error(w, "local address required", 403)
		return
	}
	if r.URL.Path != "/" || (r.Method != "GET" && r.Method != "HEAD") {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Frame-Options", "DENY")
	w.Write(s.page)
}
func (s *lanServer) signal(w http.ResponseWriter, r *http.Request) {
	h, _, _ := net.SplitHostPort(r.Host)
	origin, err := url.Parse(r.Header.Get("Origin"))
	if !localAddr(r) || err != nil || origin.Scheme != "http" || origin.Host != net.JoinHostPort(h, s.pagePort) || origin.Path != "" || r.URL.Path != "/" {
		http.Error(w, "local console origin required", 403)
		return
	}
	select {
	case s.active <- struct{}{}:
		defer func() { <-s.active }()
	default:
		http.Error(w, "controller busy", 409)
		return
	}
	websocket.Handler(s.session).ServeHTTP(w, r)
}

type sigMsg struct {
	Type    string                     `json:"type"`
	Peer    string                     `json:"peerId"`
	Session string                     `json:"sessionId"`
	SDP     *webrtc.SessionDescription `json:"sdp"`
	ICE     *webrtc.ICECandidateInit   `json:"ice"`
}

func (s *lanServer) session(ws *websocket.Conn) {
	defer ws.Close()
	ws.MaxPayloadBytes = 65536
	ws.SetDeadline(time.Now().Add(15 * time.Second))
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	var nonce [16]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		return
	}
	id := hex.EncodeToString(nonce[:])
	pID := "duck-lan"
	send := func(v any) bool { return websocket.JSON.Send(ws, v) == nil }
	if !send(map[string]any{"type": "welcome", "peerId": id}) {
		return
	}
	var pc *webrtc.PeerConnection
	defer func() {
		if pc != nil {
			pc.Close()
		}
	}()
	var pending []webrtc.ICECandidateInit
	for {
		var m sigMsg
		if websocket.JSON.Receive(ws, &m) != nil {
			return
		}
		switch m.Type {
		case "list":
			if !send(map[string]any{"type": "list", "producers": []any{map[string]any{"id": pID, "meta": map[string]any{"name": s.name}}}}) {
				return
			}
		case "startSession":
			if m.Peer != pID || pc != nil {
				return
			}
			var err error
			pc, err = webrtc.NewPeerConnection(webrtc.Configuration{})
			if err != nil {
				return
			}
			tr, err := webrtc.NewTrackLocalStaticRTP(webrtc.RTPCodecCapability{MimeType: webrtc.MimeTypeVP8}, "camera", "duck")
			if err != nil {
				return
			}
			sender, err := pc.AddTrack(tr)
			if err != nil {
				return
			}
			go func() {
				b := make([]byte, 1500)
				for {
					if _, _, err := sender.Read(b); err != nil {
						return
					}
				}
			}()
			dc, err := pc.CreateDataChannel("control", nil)
			if err != nil {
				return
			}
			lane := &lanControl{ctx: ctx, path: s.robot, name: s.name, dc: dc, services: s.services}
			defer func() {
				lane.mu.Lock()
				defer lane.mu.Unlock()
				if lane.fast != nil {
					lane.fast.Close()
				}
			}()
			dc.OnMessage(lane.message)
			dc.OnClose(func() { cancel(); ws.Close() })
			var once sync.Once
			pc.OnConnectionStateChange(func(state webrtc.PeerConnectionState) {
				switch state {
				case webrtc.PeerConnectionStateConnected:
					once.Do(func() {
						ws.SetDeadline(time.Time{})
						go func() {
							if err := lanVideo(ctx, tr, func() { lane.frame.Store(time.Now().UnixMilli()) }, os.Getenv("XDG_RUNTIME_DIR")+"/duck-wifi-setup.sock"); err != nil && ctx.Err() == nil {
								fmt.Fprintln(os.Stderr, "LAN video:", err)
							}
						}()
					})
				case webrtc.PeerConnectionStateFailed, webrtc.PeerConnectionStateDisconnected:
					cancel()
					ws.Close()
				}
			})
			offer, err := pc.CreateOffer(nil)
			if err != nil {
				return
			}
			gather := webrtc.GatheringCompletePromise(pc)
			if pc.SetLocalDescription(offer) != nil {
				return
			}
			select {
			case <-gather:
			case <-time.After(5 * time.Second):
			case <-ctx.Done():
				return
			}
			if !send(map[string]any{"type": "sessionStarted", "sessionId": id, "peerId": pID}) || !send(map[string]any{"type": "peer", "sessionId": id, "sdp": pc.LocalDescription()}) {
				return
			}
		case "peer":
			if pc == nil || m.Session != id {
				return
			}
			if m.SDP != nil {
				if m.SDP.Type != webrtc.SDPTypeAnswer || pc.RemoteDescription() != nil || len(m.SDP.SDP) > 48000 || pc.SetRemoteDescription(*m.SDP) != nil {
					return
				}
				for _, c := range pending {
					if pc.AddICECandidate(c) != nil {
						return
					}
				}
				pending = nil
			} else if m.ICE != nil {
				if len(m.ICE.Candidate) > 2048 {
					return
				}
				if pc.RemoteDescription() == nil {
					if len(pending) >= 24 {
						return
					}
					pending = append(pending, *m.ICE)
				} else if pc.AddICECandidate(*m.ICE) != nil {
					return
				}
			} else {
				return
			}
		case "endSession":
			return
		default:
			return
		}
	}
}

type lanControl struct {
	services   *lanServices
	ctx        context.Context
	path, name string
	dc         *webrtc.DataChannel
	sub        atomic.Bool
	frame      atomic.Int64
	mu         sync.Mutex
	fast       net.Conn
	scan       *bufio.Scanner
}
type rpcMsg struct {
	Version string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id"`
	Method  string          `json:"method"`
	Params  map[string]any  `json:"params"`
}

func validCall(m string, p map[string]any) bool {
	num := func(k string, min, max float64) bool { v, ok := p[k].(float64); return ok && v >= min && v <= max }
	switch m {
	case "robot.mode", "robot.health", "robot.init", "robot.stop", "robot.relax", "robot.shutdown":
		return len(p) == 0
	case "hello":
		return len(p) == 1 && num("api_version", 0, 65535)
	case "robot.enable":
		return len(p) == 2 && p["on"] == true && p["toggle"] == true
	case "robot.move":
		return len(p) == 3 && num("vx", -.3, .3) && num("vy", -.3, .3) && num("vyaw", -1.5, 1.5)
	case "robot.look":
		return len(p) == 4 && num("x", 1, 1) && num("y", -.701, .701) && num("z", -.251, .651) && num("neck_pitch", 0, 0)
	case "robot.subscribe":
		return len(p) == 1 && num("hz", 1, 10)
	case "robot.do":
		skill, _ := p["skill"].(string)
		switch skill {
		case "sit_toggle", "ground_pick", "kick_left", "kick_right", "roulade":
			return len(p) == 1
		}
	case "robot.sound":
		tag, _ := p["tag"].(string)
		switch tag {
		case "chirp", "greet", "inquire", "alarm", "peck", "coo":
			return len(p) == 1
		case "wheee":
			_, ok := p["hold"].(bool)
			return len(p) == 2 && ok
		}
	}
	return false
}
func (l *lanControl) send(v any) {
	if b, e := json.Marshal(v); e == nil && l.ctx.Err() == nil {
		l.dc.SendText(string(b))
	}
}

// Fixed service operations live on the single, same-origin LAN controller, independent
// of the robot socket. Never accept an executable, unit or other argument from the client.
type lanServices struct {
	run      func(string) (map[string]any, error)
	changing atomic.Bool
	reading  atomic.Bool
	mu       sync.Mutex
	at       time.Time
	cached   map[string]any
}

func (s *lanServices) request(method string, p map[string]any, reply func(map[string]any, error)) bool {
	action := ""
	switch method {
	case "duck.services.status":
		action = "status"
	case "duck.robotd.start":
		action = "start"
	case "duck.services.enable":
		action = "enable"
	default:
		return false
	}
	if (action == "enable" && (len(p) != 1 || p["confirmed"] != true)) || (action != "enable" && len(p) != 0) {
		reply(nil, errors.New("服务请求参数无效"))
		return true
	}
	if action == "status" {
		if !s.reading.CompareAndSwap(false, true) {
			reply(nil, errors.New("正在读取状态，请稍后刷新"))
			return true
		}
		go func() {
			defer s.reading.Store(false)
			s.mu.Lock()
			cache, at := s.cached, s.at
			s.mu.Unlock()
			var err error
			if cache == nil || time.Since(at) > 2*time.Second {
				cache, err = s.run("status")
				if err == nil {
					s.mu.Lock()
					s.cached = cache
					s.at = time.Now()
					s.mu.Unlock()
				}
			}
			if err != nil {
				reply(nil, err)
				return
			}
			view := map[string]any{"changing": s.changing.Load()}
			for k, v := range cache {
				view[k] = v
			}
			reply(view, nil)
		}()
	} else {
		if !s.changing.CompareAndSwap(false, true) {
			reply(nil, errors.New("已有服务操作正在执行，请稍后刷新"))
			return true
		}
		// Finite, single-flight. Closing the browser does not kill a half-applied operation;
		// a reconnect reads the units again and never replays the button.
		go func() {
			v, e := s.run(action)
			s.mu.Lock()
			s.cached = nil
			s.at = time.Time{}
			s.mu.Unlock()
			s.changing.Store(false)
			reply(v, e)
		}()
	}
	return true
}
func boardServices(path string) *lanServices {
	return &lanServices{run: func(action string) (map[string]any, error) {
		ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
		defer cancel()
		out, e := exec.CommandContext(ctx, "/usr/bin/python3", "-I", path, action).Output()
		if e != nil {
			return nil, errors.New("板端服务管理未完成，请刷新状态")
		}
		var v map[string]any
		if len(out) > 4096 || json.Unmarshal(out, &v) != nil || v == nil {
			return nil, errors.New("板端服务回执无效")
		}
		if msg, ok := v["error"].(string); ok {
			return nil, errors.New(msg)
		}
		return v, nil
	}}
}
func (l *lanControl) message(m webrtc.DataChannelMessage) {
	if !m.IsString || len(m.Data) > 4096 || l.ctx.Err() != nil {
		return
	}
	var q rpcMsg
	if json.Unmarshal(m.Data, &q) != nil || q.Version != "2.0" || len(q.ID) > 32 {
		return
	}
	fail := func(code int, msg string) {
		l.send(map[string]any{"jsonrpc": "2.0", "id": q.ID, "error": map[string]any{"code": code, "message": msg}})
	}
	ok := func(v any) { l.send(map[string]any{"jsonrpc": "2.0", "id": q.ID, "result": v}) }
	if l.services != nil && l.services.request(q.Method, q.Params, func(v map[string]any, e error) {
		if e != nil {
			fail(-32003, e.Error())
		} else {
			ok(v)
		}
	}) {
		return
	}
	if len(q.Params) == 0 {
		switch q.Method {
		case "system.info":
			ok(map[string]any{"name": l.name})
			return
		case "media.video":
			ok(map[string]any{"width": 640, "height": 360, "rotate": 0})
			return
		}
	}
	if !validCall(q.Method, q.Params) {
		fail(-32601, "not available on the LAN console")
		return
	}
	subscription := q.Method == "robot.subscribe"
	if !subscription {
		moving := q.Method == "robot.move" && !(q.Params["vx"] == 0.0 && q.Params["vy"] == 0.0 && q.Params["vyaw"] == 0.0)
		if (moving || q.Method == "robot.enable" || q.Method == "robot.init" || q.Method == "robot.do" || q.Method == "robot.look") && time.Now().UnixMilli()-l.frame.Load() > 2000 {
			fail(-32002, "no fresh camera frame")
			return
		}
		l.mu.Lock()
		defer l.mu.Unlock()
		if l.ctx.Err() != nil {
			return
		}
		if l.fast == nil {
			c, err := (&net.Dialer{Timeout: 200 * time.Millisecond}).DialContext(l.ctx, "unix", l.path)
			if err != nil {
				fail(-32001, "robotd unavailable")
				return
			}
			l.fast = c
			l.scan = bufio.NewScanner(c)
			l.scan.Buffer(make([]byte, 4096), 65536)
		}
		l.fast.SetDeadline(time.Now().Add(450 * time.Millisecond))
		var ack map[string]json.RawMessage
		if _, e := l.fast.Write(append(append([]byte(nil), m.Data...), '\n')); e != nil || !l.scan.Scan() || json.Unmarshal(l.scan.Bytes(), &ack) != nil || string(ack["id"]) != string(q.ID) {
			l.fast.Close()
			l.fast = nil
			fail(-32001, "robotd did not confirm request")
			return
		}
		l.send(ack)
		return
	}
	if !l.sub.CompareAndSwap(false, true) {
		fail(-32600, "already subscribed")
		return
	}
	data := append(append([]byte(nil), m.Data...), '\n')
	go func() {
		defer l.sub.Store(false)
		conn, e := (&net.Dialer{Timeout: 200 * time.Millisecond}).DialContext(l.ctx, "unix", l.path)
		if e != nil {
			fail(-32001, "robotd unavailable")
			return
		}
		defer conn.Close()
		stop := context.AfterFunc(l.ctx, func() { conn.Close() })
		defer stop()
		conn.SetDeadline(time.Now().Add(time.Second))
		scan := bufio.NewScanner(conn)
		scan.Buffer(make([]byte, 4096), 65536)
		if _, err := conn.Write(data); err != nil || !scan.Scan() {
			fail(-32001, "no telemetry")
			return
		}
		var ack map[string]json.RawMessage
		if json.Unmarshal(scan.Bytes(), &ack) != nil || string(ack["id"]) != string(q.ID) {
			fail(-32001, "invalid telemetry reply")
			return
		}
		l.send(ack)
		if ack["error"] != nil {
			return
		}
		for l.ctx.Err() == nil {
			conn.SetReadDeadline(time.Now().Add(3 * time.Second))
			if !scan.Scan() {
				return
			}
			var ev struct {
				Method string `json:"method"`
			}
			if json.Unmarshal(scan.Bytes(), &ev) != nil || ev.Method != "robot.state" {
				return
			}
			if l.dc.BufferedAmount() < 64*1024 {
				l.send(json.RawMessage(scan.Bytes()))
			}
		}
	}()
}
func serveLAN(pagePath string) error {
	page, e := os.ReadFile(pagePath)
	if e != nil {
		return e
	}
	name, _ := os.Hostname()
	if !strings.Contains(string(page), "{{SIGNALLING_PORT}}") || !strings.Contains(string(page), "{{API_VERSION}}") {
		return errors.New("unexpected console asset")
	}
	s := &lanServer{services: boardServices(filepath.Join(filepath.Dir(pagePath), "lan-services.py")), page: []byte(strings.NewReplacer("{{SIGNALLING_PORT}}", "8443", "{{API_VERSION}}", "16").Replace(string(page))), active: make(chan struct{}, 1), pagePort: "8080", robot: "/tmp/robotd.sock", name: name}
	if v := os.Getenv("DUCK_ROBOT_SOCKET"); v != "" {
		s.robot = v
	}
	a, e := net.Listen("tcp4", ":8080")
	if e != nil {
		return e
	}
	defer a.Close()
	b, e := net.Listen("tcp4", ":8443")
	if e != nil {
		return e
	}
	defer b.Close()
	makeServer := func(fn http.HandlerFunc) *http.Server {
		return &http.Server{Handler: fn, ReadHeaderTimeout: 4 * time.Second, IdleTimeout: 15 * time.Second, MaxHeaderBytes: 8192}
	}
	ch := make(chan error, 2)
	go func() { ch <- makeServer(s.signal).Serve(b) }()
	go func() { ch <- makeServer(s.home).Serve(a) }()
	return <-ch
}
