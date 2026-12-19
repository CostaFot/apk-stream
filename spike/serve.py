"""Stream one running apksim instance to a browser tab. Stdlib only.

usage: python3 serve.py INSTANCE [PORT]

GET /        the player page
GET /stream  multipart/x-mixed-replace PNG frames (same idea as MJPEG)
POST /input  {"t": "down|move|up", "x": .., "y": ..} or {"t": "key", "k": "BACK"}
             or {"t": "text", "s": "..."}; coordinates in display pixels
GET /stats   frame and input counters, for measuring

The control socket serves one connection at a time (a second client waits until
the first disconnects), so everything shares one connection behind a lock: a
grabber thread polls screenshots, viewers read the latest frame, input cuts in
between grabs.
"""

import hashlib
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ctl import Ctl

INSTANCE = sys.argv[1]
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
MAX_FPS = 30
PAGE = (Path(__file__).parent / "player.html").read_bytes()

ctl = Ctl(INSTANCE)
ctl_lock = threading.Lock()
frame_cond = threading.Condition()
frame = {"seq": 0, "png": b""}
stats = {"grabbed": 0, "changed": 0, "grab_ms": 0.0, "inputs": 0, "input_ms": 0.0, "viewers": 0}


def command(line: str) -> bytes:
    with ctl_lock:
        return ctl.cmd(line)


def latches() -> str:
    # "gpu" costs ~0.04 ms; its latches counter moves only when the app posts a
    # new buffer, so idle screens cost no screenshots at all.
    reply = command("gpu").decode()
    return reply.split("latches=")[1].split()[0]


def grabber() -> None:
    last = None
    last_latch = None
    period = 1 / MAX_FPS
    while True:
        t0 = time.perf_counter()
        latch = latches()
        if latch == last_latch:
            time.sleep(period / 2)
            continue
        last_latch = latch
        png = command("screenshot")
        dt = time.perf_counter() - t0
        stats["grabbed"] += 1
        stats["grab_ms"] += dt * 1000
        digest = hashlib.blake2b(png, digest_size=16).digest()
        if digest != last:
            last = digest
            stats["changed"] += 1
            with frame_cond:
                frame["seq"] += 1
                frame["png"] = png
                frame_cond.notify_all()
        time.sleep(max(0, period - (time.perf_counter() - t0)))


def send_input(event: dict) -> None:
    t = event["t"]
    if t in ("down", "move", "up"):
        line = f"input {t} {int(event['x'])} {int(event['y'])}"
    elif t == "key":
        line = f"input key {event['k']}"
    elif t == "text":
        line = "input text " + json.dumps(event["s"])
    else:
        raise ValueError(t)
    t0 = time.perf_counter()
    command(line)
    stats["inputs"] += 1
    stats["input_ms"] += (time.perf_counter() - t0) * 1000


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/":
            self._reply(200, "text/html", PAGE)
        elif self.path == "/stats":
            self._reply(200, "application/json", json.dumps(stats).encode())
        elif self.path == "/display":
            self._reply(200, "application/json", command("display"))
        elif self.path == "/stream":
            self._stream()
        else:
            self._reply(404, "text/plain", b"not found")

    def do_POST(self):
        if self.path != "/input":
            return self._reply(404, "text/plain", b"not found")
        body = self.rfile.read(int(self.headers["Content-Length"]))
        try:
            send_input(json.loads(body))
            self._reply(204, "text/plain", b"")
        except Exception as e:  # spike: surface everything
            self._reply(500, "text/plain", str(e).encode())

    def _reply(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        seen = -1
        stats["viewers"] += 1
        try:
            while True:
                with frame_cond:
                    frame_cond.wait_for(lambda: frame["seq"] != seen, timeout=5)
                    seen, png = frame["seq"], frame["png"]
                if not png:
                    continue
                self.wfile.write(b"--frame\r\nContent-Type: image/png\r\n"
                                 + f"Content-Length: {len(png)}\r\n\r\n".encode()
                                 + png + b"\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            stats["viewers"] -= 1


threading.Thread(target=grabber, daemon=True).start()
print(f"http://127.0.0.1:{PORT}/  ->  apksim instance {INSTANCE}", flush=True)
ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
