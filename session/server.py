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
and back, as turning the phone would), {"t": "night", "on"} (dark mode; the
server says {"t": "night", "on"} when a viewer connects and after each change),
{"t": "tilt", "x", "y"} (which way is down, see Device) and {"t": "location",
"lat", "lon"} (the server says {"t": "tilt"} and {"t": "location"} back when a
viewer connects, and the location after each change). GET /screenshot (?at=
the player's local time, for the file's name) is a PNG of the app's display, as
a download.

For agents (the front door's MCP endpoint drives these): GET /views is what's
on the screen as a short list (views()), POST /act does a list of taps,
swipes, keys and text and answers with the screen once it settles (act()),
GET /logcat?n= is the end of the app's log.

Environment: PORT, STREAM_TOKEN (required as ?t= when set), FPS, WIDTH, HEIGHT,
APP_EVENTS (apksim's stdout, which start.sh copies to a file), APP_ORIENTATION
(written "landscape" to have start.sh run the app on its side), APKSIM_SOCK
(the app's control socket, when the app runs as another user).
"""

import base64
import ctypes
import fcntl
import hashlib
import json
import math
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
from urllib.parse import parse_qs, quote, urlparse

PORT = int(os.environ.get("PORT", "8080"))
TOKEN = os.environ.get("STREAM_TOKEN", "")
FPS = int(os.environ.get("FPS", "30"))
W = int(os.environ.get("WIDTH", "540"))
H = int(os.environ.get("HEIGHT", "1200"))
DISPLAY = os.environ.get("DISPLAY", ":99")
EVENTS = os.environ.get("APP_EVENTS", "/tmp/app.out")
ORIENTATION = os.environ.get("APP_ORIENTATION", "/tmp/orientation")
SOCK = os.environ.get("APKSIM_SOCK") or os.path.expanduser(
    f"~/.apksim/run/{os.environ.get('INSTANCE', 's')}/control.sock")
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
                # Often while the app is still starting: the front door's
                # first /display waits here, so look again soon.
                time.sleep(0.05)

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
                    if status != "OK":  # "ERR usage: ...", with nothing after it
                        raise RuntimeError(f"{line!r}: {header.decode()}")
                    return self._read(int(size))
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
    off from then on (apksim's rotate would turn it anyway).

    Rotate is off too while the app restarts, from its run's "exit" line to
    the next one's "resumed" (up): a rotate that lands while apksim starts
    turns the display, then fails without saying so (COS-409).

    Only the newest size is acted on: apksim takes each move of its window as
    the player resizing it, and resizes the display to match. Moving it to an
    older size, after two quick turns, started a chase that never ended
    (COS-410). A "host_window" line is the display following such a move, so
    the window is already that size."""

    OPENED = re.compile(rb"^DROIDSIM-RUN window .*?\bwindow=(\d+)x(\d+)\b.*?\bx11=(0x[0-9a-f]+)")
    TURNED = re.compile(rb"^DROIDSIM-RUN display-changed size=(\d+)x(\d+)")
    UP = re.compile(rb"^DROIDSIM-RUN (resumed|exit)\b")
    ROTATION = re.compile(rb"\brotation=(\d+)")
    TITLE = re.compile(rb"\btitle=(.*)$")
    ASKED = re.compile(rb"\breason=requestedOrientation")
    TAKEN = re.compile(rb"\brelaunched=0\b")
    MOVED = re.compile(rb"\breason=host_window_")

    def __init__(self, w, h):
        self.size, self.seq, self.xid, self.opened, self.locked = (w, h), 0, None, 0.0, False
        self.rotation, self.title, self.up = 0, "", False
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
            buf, pending, due = b"", None, 0.0
            while True:
                chunk = f.read(65536)
                if not chunk:
                    # apksim resizes the window just after it says so: once
                    # nothing newer has come for a moment, take the last size.
                    if pending and time.monotonic() >= due:
                        self.settle(*pending)
                        pending = None
                    time.sleep(0.05)
                    continue
                buf += chunk
                *lines, buf = buf.split(b"\n")
                for line in lines:
                    if size := self.read(line):
                        pending, due = (size, not self.MOVED.search(line)), time.monotonic() + 0.2

    def read(self, line):
        """Take in one line of apksim's; the window's new size, if it has one."""
        if m := self.UP.match(line):
            self.up = m[1] == b"resumed"
            return None
        if m := self.OPENED.match(line):
            self.xid, self.opened, self.rotation = int(m[3], 16), time.monotonic(), 0
            if t := self.TITLE.search(line):
                self.title = t[1].decode(errors="replace").strip()
        elif m := self.TURNED.match(line):
            if r := self.ROTATION.search(line):
                self.rotation = int(r[1])
        else:
            return None
        # The app came up again, or the display turned: put the world back
        # (Device).
        opened = m.re is self.OPENED
        threading.Thread(target=_quietly, args=(device.restore, opened), daemon=True).start()
        size = (int(m[1]), int(m[2]))
        asked = m.re is self.TURNED and self.ASKED.search(line)
        if asked and not self.locked:
            self.locked, self.seq = True, self.seq + 1  # viewers hear it with the size
        if (asked and size[0] > size[1] and self.TAKEN.search(line)
                and time.monotonic() - self.opened < 5 and not os.path.exists(ORIENTATION)):
            print("the app asked for landscape as it started; starting it again on its side", flush=True)
            Path(ORIENTATION).write_text("landscape\n")
            _quietly(ctl.cmd, "quit")
        return size

    def settle(self, size, move):
        if move and self.xid:
            self.place(*size)
        if size != self.size:
            print(f"window {self.size[0]}x{self.size[1]} -> {size[0]}x{size[1]}", flush=True)
            self.size, self.seq = size, self.seq + 1


G = 9.80665


class Device:
    """What's around the phone, which outlives the app: where it is and which
    way is down. The player sets both; both are set again when the app
    restarts, and the tilt when the display turns.

    The tilt is kept as the player gives it, in terms of the picture as shown:
    (x, y) in the unit disc is the way down within the screen, x to the right
    and y down. (0, 1), the default, is a phone held upright; (0, 0) lies flat
    on its back; on the rim it stands on that edge. Android's accelerometer
    reads in the phone's own frame, which turns with the display: a phone held
    upright in landscape reads (9.8, 0, 0) at rotation 90, as apksim's
    "landscape" pose does."""

    def __init__(self):
        self.tilt = (0.0, 1.0)
        self.location = None  # (lat, lon), once the player picks one

    def accelerometer(self):
        x, y = self.tilt
        # what the sensor reads is the push against gravity, so: up
        sx, sy, sz = -x * G, y * G, math.sqrt(max(0.0, 1 - x * x - y * y)) * G
        dx, dy = {90: (sy, -sx), 180: (-sx, -sy), 270: (-sy, sx)}.get(window.rotation, (sx, sy))
        return dx, dy, sz

    def set_tilt(self, x: float, y: float):
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError(f"no such tilt: {x}, {y}")
        r = math.hypot(x, y)
        self.tilt = (x / r, y / r) if r > 1 else (x, y)
        self._tilt()

    def _tilt(self):
        ctl.cmd("sensor set accelerometer " + " ".join(f"{v:.4f}" for v in self.accelerometer()))

    def set_location(self, lat: float, lon: float):
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError(f"no such place: {lat}, {lon}")
        ctl.cmd(f"location set {lat:.6f} {lon:.6f}")
        self.location = (lat, lon)

    def restore(self, opened: bool):
        if opened and self.location:
            self.set_location(*self.location)
        self._tilt()


window = Window(W, H)
device = Device()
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
    elif t == "rotate" and not window.locked and window.up:
        turned = json.loads(ctl.cmd("display"))["rotation"] in (90, 270)
        if window.up:  # the app may have gone while that waited for the socket
            ctl.cmd("rotate 0" if turned else "rotate 90")
    elif t == "night":
        ctl.cmd("night yes" if msg.get("on") else "night no")
        send_night(ws)
    elif t == "tilt":
        device.set_tilt(float(msg["x"]), float(msg["y"]))
    elif t == "location":
        device.set_location(float(msg["lat"]), float(msg["lon"]))
        send_location(ws)


def send_night(ws: WebSocket):
    # "Night mode: yes (configuration night=yes)"
    on = ctl.cmd("night").decode().split(":", 1)[1].split()[0] == "yes"
    ws.send(0x1, json.dumps({"t": "night", "on": on}).encode())


def send_location(ws: WebSocket):
    at = json.loads(ctl.cmd("location state"))["position"]
    ws.send(0x1, json.dumps({"t": "location", "lat": at["latitude"], "lon": at["longitude"]}).encode())


def send_device(ws: WebSocket):
    x, y = device.tilt
    ws.send(0x1, json.dumps({"t": "tilt", "x": x, "y": y}).encode())
    send_night(ws)
    send_location(ws)


CANVASES = ("SurfaceView", "GLSurfaceView", "TextureView", "FlutterView", "FlutterSurfaceView",
            "SDLSurface", "UnityPlayer", "GodotView")


def views():
    """What's on the screen, for an agent: one item per thing to read or
    touch, from apksim's dump-views (every window's views, Compose's nodes as
    virtual views). A clickable item takes the text of everything inside it,
    as a screen reader would read a merged node. x, y is its centre in display
    pixels, where input taps. canvas: a view that draws its own pixels (GL,
    a game, Flutter), whose contents only a screenshot shows."""
    for tries in range(20):
        try:
            d = json.loads(ctl.cmd("dump-views"))
            break
        except RuntimeError as e:
            # The socket answers a moment before the app's main thread can
            # (after an install, or when the app restarts).
            if "no main looper" not in str(e) or tries == 19:
                raise
            time.sleep(0.5)
    dw, dh = d["display"]["width"], d["display"]["height"]
    items, canvas = [], False

    def visible(n):
        return n.get("visibility", "VISIBLE") == "VISIBLE" and n.get("shown", True)

    def label(n):
        out = [n[k] for k in ("text", "desc") if n.get(k)]
        for c in n.get("children") or []:
            if visible(c):
                out += label(c)
        return out

    def walk(n, dx, dy):
        nonlocal canvas
        if not visible(n):
            return
        x0, y0, x1, y1 = n["bounds"]
        x0, y0, x1, y1 = x0 + dx, y0 + dy, x1 + dx, y1 + dy
        on = x1 > max(x0, 0) and y1 > max(y0, 0) and x0 < dw and y0 < dh
        cls = n["class"].rsplit(".", 1)[-1]
        if on and cls in CANVASES and (x1 - x0) * (y1 - y0) > dw * dh / 4:
            canvas = True
        item = {"x": (max(x0, 0) + min(x1, dw)) // 2, "y": (max(y0, 0) + min(y1, dh)) // 2}
        if "checked" in n:
            item["checked"] = bool(n["checked"])
        if on and n.get("clickable"):
            kind = "field" if "EditText" in cls else "check" if "checked" in n else "button"
            items.append({"kind": kind, "label": " · ".join(label(n)), **item})
            return
        if on and (n.get("text") or n.get("desc")):
            kind = "field" if "EditText" in cls else "text"
            items.append({"kind": kind, "label": n.get("text") or n.get("desc"), **item})
        for c in n.get("children") or []:
            walk(c, dx, dy)

    for w in d["windows"]:
        root, frame = w["root"], w.get("frame") or [0, 0, 0, 0]
        # A dialog's views may be placed within its own window: move them to
        # where the window is on the display.
        local = root["bounds"][:2] == [0, 0] and frame[:2] != [0, 0]
        walk(root, frame[0] if local else 0, frame[1] if local else 0)
    return {"app": window.title, "width": dw, "height": dh, "rotation": d["display"].get("rotation", 0),
            "canvas": canvas, "items": items}


def latches():
    """apksim's count of frames the app has posted (`gpu` latches=N)."""
    m = re.search(rb"\blatches=(\d+)", ctl.cmd("gpu"))
    return int(m[1]) if m else 0


def settle(quiet=0.4, most=3.0):
    """Wait until the app has posted no frame for `quiet` seconds, at most
    `most`. False if it was still drawing (an animation, a spinner)."""
    start = since = time.monotonic()
    last = latches()
    while time.monotonic() - start < most:
        time.sleep(0.1)
        now = latches()
        if now != last:
            last, since = now, time.monotonic()
        elif time.monotonic() - since >= quiet:
            return True
    return False


def act(actions: list) -> dict:
    """Do an agent's actions in order, each given time to land, then wait for
    the screen to settle and say what's on it. An action: {"t": "tap", "x",
    "y"}, {"t": "swipe", "x1", "y1", "x2", "y2", "ms"}, {"t": "text", "s"},
    {"t": "key", "k"} (BACK, ENTER, DEL, ...), {"t": "wait", "ms"}."""
    for i, a in enumerate(actions):
        t = a.get("t")
        if t == "tap":
            ctl.cmd(f"input tap {int(a['x'])} {int(a['y'])}")
        elif t == "swipe":
            ctl.cmd(f"input swipe {int(a['x1'])} {int(a['y1'])} {int(a['x2'])} {int(a['y2'])} "
                    f"{int(a.get('ms', 300))}")
        elif t == "text":
            ctl.cmd("input text " + json.dumps(str(a["s"])))
        elif t == "key":
            if not re.fullmatch(r"[A-Z0-9_+]+", str(a["k"])):
                raise ValueError(f"no such key: {a['k']!r}")
            ctl.cmd(f"input key {a['k']}")
        elif t == "wait":
            time.sleep(min(float(a.get("ms", 500)), 10000) / 1000)
        else:
            raise ValueError(f"no such action: {t!r}")
        if i < len(actions) - 1 and t != "wait":
            settle(quiet=0.2, most=1.0)
    settled = settle()
    return {"settled": settled, **views()}


def screenshot_name(at: str):
    """As Android names them, Screenshot_20261220-011530_Not a Phone.png, at
    the player's own time (at) if it sent one."""
    app = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", window.title).strip()
    at = at if re.fullmatch(r"\d{8}-\d{6}", at) else time.strftime("%Y%m%d-%H%M%S")
    return f"Screenshot_{at}" + (f"_{app}" if app else "") + ".png"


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
        if url.path == "/screenshot":
            name = screenshot_name(parse_qs(url.query).get("at", [""])[0])
            plain = name.encode("ascii", "replace").decode().replace("?", "_")
            return self._reply(200, "image/png", ctl.cmd("screenshot"), {
                "Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"})
        if url.path == "/views":
            try:
                return self._reply(200, "application/json", json.dumps(views()).encode())
            except RuntimeError as e:          # "ERR ..." from the control socket
                return self._reply(503, "application/json", json.dumps({"error": str(e)}).encode())
        if url.path == "/logcat":
            n = max(1, min(int(parse_qs(url.query).get("n", ["80"])[0]), 1000))
            # Without our own requests to the socket, which an agent's every
            # action adds a dozen of.
            return self._reply(200, "text/plain; charset=utf-8",
                               ctl.cmd(f"logcat -t {n} droidsim-ctl:S *:V"))
        if url.path == "/ws" and self.headers.get("Upgrade", "").lower() == "websocket":
            return self._websocket()
        self._reply(404, "text/plain", b"not found")

    def do_POST(self):
        """POST /act: an agent's actions, {"actions": [...]} (see act()); the
        answer is what's on the screen once it settles."""
        url = urlparse(self.path)
        size = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(size) if 0 < size <= 1 << 20 else b""
        if not self._authorized(url.query):
            return self._reply(403, "text/plain", b"forbidden")
        if url.path != "/act":
            return self._reply(404, "text/plain", b"not found")
        try:
            actions = json.loads(body)["actions"]
            if not isinstance(actions, list) or len(actions) > 50:
                raise ValueError("actions: a list of at most 50")
            out = act(actions)
        except (ValueError, KeyError, TypeError, RuntimeError) as e:
            return self._reply(400, "application/json", json.dumps({"error": str(e)}).encode())
        self._reply(200, "application/json", json.dumps(out).encode())

    def _reply(self, code, ctype, body, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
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
        threading.Thread(target=_quietly, args=(send_device, ws), daemon=True).start()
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
