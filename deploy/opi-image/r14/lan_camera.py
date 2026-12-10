"""An on-demand, lower-priority view of the stock Orange Pi camera for WebRTC."""
import base64
import struct
import subprocess
import threading
import time

HEADER = struct.Struct("<4sIIIqII")
W, H = 640, 360


class Tap:
    # The same r11 lock guards all original camera users. A real scan/watch/photo
    # always interrupts this producer; no second process opens the camera.
    def __init__(self, vision):
        self.vision = vision
        self.lock = threading.RLock()
        self.worker = self.proc = self.frame = None
        self.until = self.pause_until = 0
        self.generation = 0

    def yield_to_original(self):
        with self.lock:
            self.pause_until = time.monotonic() + 1
            self.until = 0
            self.generation += 1
            proc, worker = self.proc, self.worker
            if proc and proc.poll() is None:
                proc.terminate()
        if worker and worker is not threading.current_thread():
            worker.join(1.2)
            if worker.is_alive() and proc and proc.poll() is None:
                proc.kill()
                worker.join(.5)

    def produce(self, generation):
        import numpy as np
        proc = None
        try:
            with self.lock:
                if self.generation != generation or self.until < time.monotonic():
                    return
                proc = self.proc = subprocess.Popen([self.vision.a.duckcam, "--nv12", "--every", "1"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            while self.generation == generation and time.monotonic() < self.until:
                raw = proc.stdout.read(HEADER.size)
                if len(raw) != HEADER.size:
                    break
                magic, w, h, sequence, *_ = HEADER.unpack(raw)
                if magic != b"DCNV" or not (2 <= w <= 4096 and 18 <= h <= 3072 and w%2==h%2==0):
                    break
                data = proc.stdout.read(w*h*3//2)
                if len(data) != w*h*3//2:
                    break
                self.frame = (np.frombuffer(data, np.uint8), w, h, time.monotonic())
        finally:
            if proc:
                proc.terminate()
                try:
                    proc.wait(.7)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()
            with self.lock:
                self.frame = self.proc = self.worker = None
                self.vision.busy.release()

    def read(self):
        import cv2
        now = time.monotonic()
        v = self.vision
        with self.lock:
            frame = v.latest if v.status.get("mode") == "watch" else self.frame
            if v.status.get("mode") == "idle" and now > self.pause_until:
                self.until = now + 1.3
                if self.worker is None and v.busy.acquire(blocking=False):
                    self.worker = threading.Thread(target=self.produce, args=(self.generation,), daemon=True)
                    self.worker.start()
            if frame is None or now - frame[3] > .75:
                return {"ok": False}
        data, w, h, stamp = frame
        # Scale NV12 as two planes, avoiding full-resolution BGR and retaining
        # the vendor driver's 16-row chroma crop already used by r11 photos.
        # The stock watch stores rows, while our idle capture stores flat bytes.
        if data.size != w*h*3//2:
            return {"ok":False}
        rows = data.reshape(h*3//2, w)
        y = cv2.resize(rows[:h-16], (W,H), interpolation=cv2.INTER_LINEAR)
        uv = cv2.resize(rows[h:h+(h-16)//2].reshape((h-16)//2,w//2,2), (W//2,H//2), interpolation=cv2.INTER_LINEAR)
        return {"ok":True, "stamp":stamp, "nv12":base64.b64encode(y.tobytes()+uv.tobytes()).decode()}


def install(cls):
    init, handle, frame_now = cls.__init__, cls.handle, cls.frame_now
    def setup(self, *a, **k):
        init(self, *a, **k)
        self._rtc_tap = Tap(self)
    def dispatch(self, m):
        if m.get("method") == "vision.rtc_frame" and not m.get("params"):
            return self._rtc_tap.read()
        if m.get("method") in ("vision.scan_qr","vision.watch","vision.photo","vision.snap","vision.stop"):
            self._rtc_tap.yield_to_original()
        return handle(self, m)
    def original_frame(self, *a, **k):
        # Synchronous r11 photos and ToF vision must not observe a new busy error.
        tap = self._rtc_tap
        with tap.lock:
            frame = tap.frame
        if frame is not None and time.monotonic()-frame[3] < .5:
            return frame[:3]
        if tap.worker is not None:
            tap.yield_to_original()
        return frame_now(self, *a, **k)
    cls.__init__, cls.handle, cls.frame_now = setup, dispatch, original_frame

# Before commissioning, stock r11 runs the Wi-Fi setup process instead of
# visiond. Share its camera on demand; the stock QR operation always wins.
def install_setup(cls):
    from pathlib import Path
    from types import SimpleNamespace
    init, scan = cls.__init__, cls.scan
    def initialize(self, *args, **kw):
        init(self, *args, **kw)
        lens = SimpleNamespace(busy=threading.Lock(), status={"mode":"idle"},
                               a=SimpleNamespace(duckcam=str(Path.home()/"visiond/duckcam")))
        self._lan_camera = Tap(lens)
    def scan_first(self, *args, **kw):
        tap = self._lan_camera
        tap.yield_to_original()
        with tap.vision.busy:
            return scan(self, *args, **kw)
    cls.__init__, cls.scan = initialize, scan_first

def serve_setup_preview(handler, message):
    import json
    handler.request.settimeout(2)
    try:
        while message.get("method") == "vision.rtc_frame" and not message.get("params"):
            result = handler.server.setup._lan_camera.read()
            reply = {"jsonrpc":"2.0", "id":message.get("id"), "result":result}
            handler.wfile.write((json.dumps(reply, separators=(",",":"))+"\n").encode())
            next_line = handler.rfile.readline(1024)
            if not next_line: return
            message = json.loads(next_line)
            if not isinstance(message, dict):return
    except (OSError, ValueError):
        return
