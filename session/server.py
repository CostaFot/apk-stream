"""One player's session: serves the player page and a WebSocket that carries
H.264 video out and touch input in. Stdlib only.

The display (Xvfb) and the app (apksim, windowed) are started by start.sh. A
viewer connecting to /ws starts an ffmpeg that grabs the app's window and
encodes it; each encoded frame goes out as one binary WebSocket message:
    1 byte flags (bit 0: keyframe) + 8 bytes float64 server time (ms) + Annex B
Before the first frame, and whenever the window changes size (an app that asks
for landscape turns it to 1200x540), a text message {"t": "size", "w", "h",
"locked"} says what the frames that follow are (locked: the app holds its
orientation, so it can't be turned); the stream starts again with a keyframe.
Text messages from the browser are JSON: {"t": "down|move|up", "x", "y"} in the
window's pixels as it is now, {"t": "key", "k"}, {"t": "text", "s"},
{"t": "ping", "c"} (answered with pong), {"t": "rotate"} (portrait to landscape
and back, as turning the phone would) and {"t": "night", "on"} (dark mode; the
server says {"t": "night", "on"} when a viewer connects and after each change).

Environment: PORT, STREAM_TOKEN (required as ?t= when set), FPS, WIDTH, HEIGHT,
APP_EVENTS (apksim's stdout, which start.sh copies to a file), APP_ORIENTATION
(written "landscape" to have start.sh run the app on its side).
"""

import base64
import ctypes
import fcntl
import hashlib
import json
import os
import re
import select
import socket
import struct
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("PORT", "8080"))
TOKEN = os.environ.get("STREAM_TOKEN", "")
FPS = int(os.environ.get("FPS", "30"))
W = int(os.environ.get("WIDTH", "540"))
H = int(os.environ.get("HEIGHT", "1200"))
DISPLAY = os.environ.get("DISPLAY", ":99")
EVENTS = os.environ.get("APP_EVENTS", "/tmp/app.out")
ORIENTATION = os.environ.get("APP_ORIENTATION", "/tmp/orientation")
SOCK = os.path.expanduser(f"~/.apksim/run/{os.environ.get('INSTANCE', 's')}/control.sock")
PAGE = (Path(__file__).parent / "player.html").read_bytes()
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
F_SETPIPE_SZ = 1031


def _quietly(f, *args):
    try:
        f(*args)
    except Exception as e:
        print(f"{f.__name__}: {e}", flush=True)


class Ctl:
    """The app's control socket. It serves one connection at a time, so the
    whole session shares this one, reconnecting if the app restarts."""

    def __init__(self):
        self.lock = threading.Lock()
        self.sock = None
        self.buf = b""

    def _connect(self):
        while True:
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(SOCK)
                self.sock, self.buf = s, b""
                return
            except OSError:
                time.sleep(0.5)

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def cmd(self, line: str) -> bytes:
        with self.lock:
            for _ in range(2):
                if self.sock is None:
                    self._connect()
                try:
                    self.sock.sendall(line.encode() + b"\n")
                    while b"\n" not in self.buf:
                        chunk = self.sock.recv(65536)
                        if not chunk:
                            raise ConnectionError
                        self.buf += chunk
                    header, self.buf = self.buf.split(b"\n", 1)
                    status, _, size = header.decode().partition(" ")
                    payload = self._read(int(size))
                    if status != "OK":
                        raise RuntimeError(f"{line!r}: {header.decode()}")
                    return payload
                except (OSError, ConnectionError):
                    self.sock = None
            raise ConnectionError("control socket unavailable")


ctl = Ctl()


class Window:
    """The app's window on the X screen, followed from apksim's stdout:
    "DROIDSIM-RUN window window=WxH ... x11=ID" when a run opens it, and
    "DROIDSIM-RUN display-changed size=WxH ..." when the display turns. Each
    time the window is put in the top left corner, which is what the encoder
    grabs, at the display's size: SDL opens it in the middle of the screen,
    where a turned one would hang off the edge, and apksim resizes it only for
    a turn asked for on the control socket. When the app itself asks for
    landscape, apksim letterboxes the turned display in the portrait window.

    An app that asks for landscape as it starts and takes the turn itself
    (relaunched=0: it handles the configuration change, as SDL games do) keeps
    drawing into a buffer of the old, portrait size, which apksim stretches. A
    phone would have it right, so the app is started again once, on a display
    that is landscape from the start (start.sh reads ORIENTATION).

    An app that asked for an orientation holds it, as on a phone: Rotate is
    off from then on (apksim's rotate would turn it anyway)."""

    OPENED = re.compile(rb"^DROIDSIM-RUN window .*?\bwindow=(\d+)x(\d+)\b.*?\bx11=(0x[0-9a-f]+)")
    TURNED = re.compile(rb"^DROIDSIM-RUN display-changed size=(\d+)x(\d+)")
    ASKED = re.compile(rb"\breason=requestedOrientation")
    TAKEN = re.compile(rb"\brelaunched=0\b")

    def __init__(self, w, h):
        self.size, self.seq, self.xid, self.opened, self.locked = (w, h), 0, None, 0.0, False
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XMoveResizeWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        self.x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        # Xlib's own handler exits the process on any error, such as a window
        # that closed (the app restarting) before it could be moved.
        handler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        self._ignore = handler(lambda d, e: 0)
        self.x11.XSetErrorHandler(self._ignore)

    def place(self, w, h):
        d = self.x11.XOpenDisplay(DISPLAY.encode())
        if not d:
            return
        try:
            self.x11.XMoveResizeWindow(d, self.xid, 0, 0, w, h)
            self.x11.XSync(d, 0)
        finally:
            self.x11.XCloseDisplay(d)

    def follow(self):
        while not os.path.exists(EVENTS):
            time.sleep(0.2)
        with open(EVENTS, "rb") as f:
            buf = b""
            while True:
                chunk = f.read(65536)
                if not chunk:
                    time.sleep(0.05)
                    continue
                buf += chunk
                *lines, buf = buf.split(b"\n")
                for line in lines:
                    if m := self.OPENED.match(line):
                        self.xid, self.opened = int(m[3], 16), time.monotonic()
                    elif not (m := self.TURNED.match(line)):
                        continue
                    size = (int(m[1]), int(m[2]))
                    asked = m.re is self.TURNED and self.ASKED.search(line)
                    if asked and not self.locked:
                        self.locked, self.seq = True, self.seq + 1  # viewers hear it with the size
                    if (asked and size[0] > size[1] and self.TAKEN.search(line)
                            and time.monotonic() - self.opened < 5 and not os.path.exists(ORIENTATION)):
                        print("the app asked for landscape as it started; starting it again on its side", flush=True)
                        Path(ORIENTATION).write_text("landscape\n")
                        _quietly(ctl.cmd, "quit")
                    time.sleep(0.2)  # apksim resizes the window just after it says so
                    if self.xid:
                        self.place(*size)
                    if size != self.size:
                        print(f"window {self.size[0]}x{self.size[1]} -> {size[0]}x{size[1]}", flush=True)
                        self.size, self.seq = size, self.seq + 1


window = Window(W, H)
threading.Thread(target=window.follow, daemon=True).start()


class WebSocket:
    def __init__(self, rfile, wfile):
        self.rfile, self.wfile = rfile, wfile
        self.wlock = threading.Lock()

    def send(self, opcode: int, data: bytes):
        n = len(data)
        if n < 126:
            header = struct.pack("!BB", 0x80 | opcode, n)
        elif n < 65536:
            header = struct.pack("!BBH", 0x80 | opcode, 126, n)
        else:
            header = struct.pack("!BBQ", 0x80 | opcode, 127, n)
        with self.wlock:
            self.wfile.write(header + data)
            self.wfile.flush()

    def recv(self):
        b0, b1 = self.rfile.read(2)
        opcode, n = b0 & 0x0F, b1 & 0x7F
        if n == 126:
            n = struct.unpack("!H", self.rfile.read(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", self.rfile.read(8))[0]
        mask = self.rfile.read(4) if b1 & 0x80 else b"\0\0\0\0"
        data = self.rfile.read(n)
        return opcode, bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def video_pump(ws: WebSocket, stop: threading.Event):
    """One encoder at a time, started again at the new size when the window
    changes."""
    while not stop.is_set():
        (w, h), seq = window.size, window.seq
        try:
            ws.send(0x1, json.dumps({"t": "size", "w": w, "h": h, "locked": window.locked}).encode())
        except OSError:
            return
        t0 = time.monotonic()
        encode(ws, w, h, lambda: stop.is_set() or window.seq != seq)
        if window.seq == seq and time.monotonic() - t0 < 1:
            time.sleep(1)  # ffmpeg gave up at once; don't spin


def encode(ws: WebSocket, w: int, h: int, done):
    """ffmpeg grabs the window and writes one encoded frame per write()
    (-avioflags direct); with a 1 MiB pipe each read() returns whole frames."""
    ff = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error",
         "-f", "x11grab", "-draw_mouse", "0", "-framerate", str(FPS),
         "-video_size", f"{w}x{h}", "-i", f"{DISPLAY}+0,0",
         "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
         "-profile:v", "baseline", "-pix_fmt", "yuv420p", "-bf", "0",
         "-b:v", "2M", "-maxrate", "2M", "-bufsize", "500k", "-g", str(FPS * 2),
         "-x264-params", "aud=1:repeat-headers=1",
         "-flush_packets", "1", "-avioflags", "direct", "-f", "h264", "pipe:1"],
        stdout=subprocess.PIPE)
    fd = ff.stdout.fileno()
    try:
        fcntl.fcntl(fd, F_SETPIPE_SZ, 1 << 20)
    except OSError:
        pass
    aud = b"\x00\x00\x00\x01\x09"
    try:
        while not done():
            data = os.read(fd, 1 << 20)
            if not data:
                break
            # A busy CPU can catch ffmpeg mid-write and hand back half a frame,
            # which the browser's decoder rejects. Collect the rest of it: it
            # follows within a few milliseconds.
            while select.select([fd], [], [], 0.003)[0]:
                more = os.read(fd, 1 << 20)
                if not more:
                    break
                data += more
            # A fragment that still doesn't start a frame can't be decoded alone.
            if not data.startswith(aud):
                i = data.find(aud)
                if i == -1:
                    continue
                data = data[i:]
            # normally one frame per read; split in case reads merged
            starts, i = [0], data.find(aud, 1)
            while i != -1:
                starts.append(i)
                i = data.find(aud, i + 1)
            for a, b in zip(starts, starts[1:] + [len(data)]):
                frame = data[a:b]
                key = b"\x00\x00\x01\x65" in frame or b"\x00\x00\x00\x01\x65" in frame \
                    or b"\x00\x00\x01\x67" in frame
                ws.send(0x2, bytes([1 if key else 0]) + struct.pack("!d", time.time() * 1000) + frame)
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        ff.kill()
        ff.wait()


def handle_input(msg: dict, ws: WebSocket):
    t = msg.get("t")
    if t == "ping":
        ws.send(0x1, json.dumps({"t": "pong", "c": msg.get("c")}).encode())
    elif t in ("down", "move", "up"):
        ctl.cmd(f"input {t} {int(msg['x'])} {int(msg['y'])}")
    elif t == "key":
        ctl.cmd(f"input key {msg['k']}")
    elif t == "text":
        ctl.cmd("input text " + json.dumps(msg["s"]))
    elif t == "rotate" and not window.locked:
        turned = json.loads(ctl.cmd("display"))["rotation"] in (90, 270)
        ctl.cmd("rotate 0" if turned else "rotate 90")
    elif t == "night":
        ctl.cmd("night yes" if msg.get("on") else "night no")
        send_night(ws)


def send_night(ws: WebSocket):
    # "Night mode: yes (configuration night=yes)"
    on = ctl.cmd("night").decode().split(":", 1)[1].split()[0] == "yes"
    ws.send(0x1, json.dumps({"t": "night", "on": on}).encode())


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _authorized(self, query):
        return not TOKEN or parse_qs(query).get("t", [""])[0] == TOKEN

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/health":
            return self._reply(200, "text/plain", b"ok")
        if not self._authorized(url.query):
            return self._reply(403, "text/plain", b"forbidden")
        if url.path == "/":
            return self._reply(200, "text/html", PAGE)
        if url.path == "/display":
            return self._reply(200, "application/json", ctl.cmd("display"))
        if url.path == "/ws" and self.headers.get("Upgrade", "").lower() == "websocket":
            return self._websocket()
        self._reply(404, "text/plain", b"not found")

    def _reply(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _websocket(self):
        key = self.headers["Sec-WebSocket-Key"]
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        ws = WebSocket(self.rfile, self.wfile)
        w, h = window.size
        ws.send(0x1, json.dumps({"t": "hello", "w": w, "h": h, "fps": FPS}).encode())
        stop = threading.Event()
        threading.Thread(target=video_pump, args=(ws, stop), daemon=True).start()
        threading.Thread(target=lambda: _quietly(send_night, ws), daemon=True).start()
        try:
            while True:
                opcode, data = ws.recv()
                if opcode == 0x8:
                    break
                if opcode == 0x9:
                    ws.send(0xA, data)
                elif opcode == 0x1:
                    try:
                        handle_input(json.loads(data), ws)
                    except Exception as e:  # keep the session alive
                        print("input error:", e, flush=True)
        except (ValueError, ConnectionError, OSError):
            pass
        finally:
            stop.set()
            self.close_connection = True


print(f"session on :{PORT} ({W}x{H} @ {FPS} fps)", flush=True)
ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
