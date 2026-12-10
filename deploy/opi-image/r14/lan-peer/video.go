package main

import (
	"bufio"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"github.com/pion/rtp"
	"github.com/pion/webrtc/v4"
	"io"
	"net"
	"os"
	"os/exec"
	"time"
)

func camera(ctx context.Context, dest io.WriteCloser, fallback ...string) {
	defer dest.Close()
	var conn net.Conn
	var dec *json.Decoder
	defer func() {
		if conn != nil {
			conn.Close()
		}
	}()
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	var stamp float64
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
		if conn == nil {
			path := os.Getenv("DUCK_VISION_SOCKET")
			if path == "" {
				path = "/tmp/visiond.sock"
			}
			c, err := net.DialTimeout("unix", path, 300*time.Millisecond)
			if err != nil && len(fallback) == 1 && ctx.Err() == nil {
				c, err = net.DialTimeout("unix", fallback[0], 300*time.Millisecond)
			}
			if err != nil {
				continue
			}
			conn = c
			dec = json.NewDecoder(conn)
		}
		_ = conn.SetDeadline(time.Now().Add(time.Second))
		var res struct {
			Result struct {
				OK    bool
				Stamp float64
				NV12  []byte
			}
		}
		_, err := io.WriteString(conn, "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"vision.rtc_frame\",\"params\":{}}\n")
		if err != nil || dec.Decode(&res) != nil {
			conn.Close()
			conn = nil
			continue
		}
		f := res.Result
		if !f.OK || len(f.NV12) != 640*360*3/2 || f.Stamp == stamp {
			continue
		}
		stamp = f.Stamp
		if _, err := dest.Write(f.NV12); err != nil {
			return
		}
	}
}
func lanVideo(ctx context.Context, track *webrtc.TrackLocalStaticRTP, sent func(), fallback ...string) error {
	args := []string{"-q", "fdsrc", "fd=0", "!", "rawvideoparse", "format=nv12", "width=640", "height=360", "framerate=10/1", "!", "videoconvert", "!", "video/x-raw,format=I420", "!", "vp8enc", "deadline=1", "cpu-used=8", "threads=2", "target-bitrate=400000", "keyframe-max-dist=10", "!", "rtpvp8pay", "pt=96", "mtu=1150", "!", "rtpstreampay", "!", "fdsink", "fd=1", "sync=false"}
	cmd := exec.CommandContext(ctx, "gst-launch-1.0", args...)
	in, err := cmd.StdinPipe()
	if err != nil {
		return err
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err = cmd.Start(); err != nil {
		return err
	}
	defer func() { in.Close(); _ = cmd.Process.Kill(); _ = cmd.Wait() }()
	go camera(ctx, in, fallback...)
	reader := bufio.NewReader(out)
	buf := make([]byte, 1<<16)
	for {
		var n uint16
		if err = binary.Read(reader, binary.BigEndian, &n); err != nil {
			return err
		}
		if _, err = io.ReadFull(reader, buf[:n]); err != nil {
			return err
		}
		pkt := rtp.Packet{}
		if err = pkt.Unmarshal(buf[:n]); err != nil {
			return err
		}
		if err = track.WriteRTP(&pkt); err != nil {
			return err
		}
		if sent != nil && pkt.Marker {
			sent()
		}
	}
}
func main() {
	if len(os.Args) != 3 || os.Args[1] != "--lan" {
		fmt.Fprintln(os.Stderr, "usage: duck-lan --lan PAGE")
		os.Exit(2)
	}
	if err := serveLAN(os.Args[2]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
