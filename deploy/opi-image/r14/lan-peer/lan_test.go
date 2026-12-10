package main

import (
	"context"
	"github.com/pion/webrtc/v4"
	"golang.org/x/net/websocket"
	"os"
	"strings"
	"testing"
	"time"
)

func TestLanPanelLimits(t *testing.T) {
	if !validCall("robot.move", map[string]any{"vx": 0.3, "vy": -0.3, "vyaw": 1.5}) || validCall("robot.move", map[string]any{"vx": 3.0, "vy": 0.0, "vyaw": 0.0}) || validCall("system.pairingPin", nil) || validCall("net.connect", nil) {
		t.Fatal("unexpected LAN method policy")
	}
}

// The fixture supplies synthetic camera frames and fake robot IPC. No live hardware.
func TestLanProtocolFixture(t *testing.T) {
	if os.Getenv("DUCK_LAN_SIM") != "1" {
		t.Skip("isolated LAN test only")
	}
	ws, e := websocket.Dial("ws://127.0.0.1:8443/", "", "http://127.0.0.1:8080")
	if e != nil {
		t.Fatal(e)
	}
	defer ws.Close()
	ws.SetDeadline(time.Now().Add(12 * time.Second))
	read := func() map[string]any {
		r := map[string]any{}
		if e := websocket.JSON.Receive(ws, &r); e != nil {
			t.Fatal(e)
		}
		return r
	}
	send := func(m map[string]any) {
		if e := websocket.JSON.Send(ws, m); e != nil {
			t.Fatal(e)
		}
	}
	if read()["type"] != "welcome" {
		t.Fatal("welcome")
	}
	send(map[string]any{"type": "list"})
	if read()["type"] != "list" {
		t.Fatal("list")
	}
	send(map[string]any{"type": "startSession", "peerId": "duck-lan"})
	sess := read()["sessionId"]
	o := read()["sdp"].(map[string]any)
	pc, e := webrtc.NewPeerConnection(webrtc.Configuration{})
	if e != nil {
		t.Fatal(e)
	}
	defer pc.Close()
	got := make(chan bool, 1)
	frames := make(chan bool, 1)
	pc.OnDataChannel(func(dc *webrtc.DataChannel) {
		dc.OnOpen(func() { dc.SendText(`{"jsonrpc":"2.0","id":7,"method":"robot.mode","params":{}}`) })
		dc.OnMessage(func(m webrtc.DataChannelMessage) {
			if strings.Contains(string(m.Data), `"mode":"walk"`) {
				select {
				case got <- true:
				default:
				}
			}
		})
	})
	pc.OnTrack(func(track *webrtc.TrackRemote, _ *webrtc.RTPReceiver) {
		for i := 0; i < 8; {
			pkt, _, err := track.ReadRTP()
			if err != nil {
				return
			}
			if pkt.Marker {
				i++
			}
		}
		frames <- true
	})
	if e = pc.SetRemoteDescription(webrtc.SessionDescription{Type: webrtc.SDPTypeOffer, SDP: o["sdp"].(string)}); e != nil {
		t.Fatal(e)
	}
	a, e := pc.CreateAnswer(nil)
	if e != nil {
		t.Fatal(e)
	}
	g := webrtc.GatheringCompletePromise(pc)
	if e = pc.SetLocalDescription(a); e != nil {
		t.Fatal(e)
	}
	<-g
	send(map[string]any{"type": "peer", "sessionId": sess, "sdp": pc.LocalDescription()})
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	for i := 0; i < 2; i++ {
		select {
		case <-got:
			got = nil
		case <-frames:
			frames = nil
		case <-ctx.Done():
			t.Fatalf("control/video missing: control=%t video=%t", got == nil, frames == nil)
		}
	}
}

// Status works while robotd is down. Concurrent clients cannot start two jobs;
// exact parameter shapes forbid a caller-selected command or unit.
func TestWorkbenchServiceAdmission(t *testing.T) {
	entered := make(chan string, 3)
	finish := make(chan struct{})
	s := &lanServices{run: func(op string) (map[string]any, error) {
		entered <- op
		if op != "status" {
			<-finish
		}
		return map[string]any{"robotd": "inactive"}, nil
	}}
	type response struct {
		v map[string]any
		e error
	}
	out := make(chan response, 8)
	reply := func(v map[string]any, e error) { out <- response{v, e} }
	if s.request("system.exec", nil, reply) {
		t.Fatal("unexpected method")
	}
	for _, p := range []map[string]any{nil, {"confirmed": false}, {"confirmed": true, "unit": "other"}} {
		if !s.request("duck.services.enable", p, reply) || (<-out).e == nil {
			t.Fatal("invalid enable accepted")
		}
	}
	s.request("duck.robotd.start", map[string]any{"unit": "other"}, reply)
	if (<-out).e == nil {
		t.Fatal("selected unit accepted")
	}
	s.request("duck.services.enable", map[string]any{"confirmed": true}, reply)
	if <-entered != "enable" {
		t.Fatal("wrong dispatch")
	}
	s.request("duck.robotd.start", nil, reply)
	if (<-out).e == nil {
		t.Fatal("second write allowed")
	}
	s.request("duck.services.status", nil, reply)
	if <-entered != "status" {
		t.Fatal("wrong status dispatch")
	}
	st := <-out
	if st.e != nil || st.v["changing"] != true || st.v["robotd"] != "inactive" {
		t.Fatal(st)
	}
	close(finish)
	if (<-out).e != nil {
		t.Fatal("enable failed")
	}
	s.request("duck.robotd.start", nil, reply)
	if <-entered != "start" || (<-out).e != nil {
		t.Fatal("start not dispatched")
	}
}
