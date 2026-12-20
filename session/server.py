"""One player's session: serves the player page and a WebSocket that carries
H.264 video out and touch input in. Stdlib only.

The display (Xvfb) and the app (apksim, windowed) are started by start.sh. A
viewer connecting to /ws starts an ffmpeg that grabs the app's window and
encodes it; each encoded frame goes out as one binary WebSocket message:
    1 byte flags (bit 0: keyframe) + 8 bytes float64 server time (ms) + Annex B
The first text message, {"t": "hello", "w", "h", "fps", "dpi", "min", "max",
"pixels"}, gives the screen's size in pixels, its density, and the sizes the
player may ask for (screen_size()). Before the first frame, and whenever the
window changes size (a Size, a Rotate, an app that asks for landscape),
{"t": "size", "w", "h", "dpi", "locked"} says what the frames that follow are
(locked: the app holds its orientation, so it can't be turned); the stream
starts again with a keyframe.
Text messages from the browser are JSON: {"t": "down|move|up", "x", "y"} in the
window's pixels as it is now, {"t": "key", "k"}, {"t": "text", "s"},
{"t": "ping", "c"} (answered with pong), {"t": "rotate"} (portrait to landscape
and back, as turning the phone would), {"t": "resize", "w", "h"} (a screen of
that size in dp, as the device holds it now), {"t": "restart"} (the app quits
and start.sh starts it again), {"t": "night", "on"} (dark mode; the
server says {"t": "night", "on"} when a viewer connects and after each change),
{"t": "tilt", "x", "y"} (which way is down, see Device), {"t": "location",
"lat", "lon"} and {"t": "walk"} (round and round where it is; the server says
{"t": "tilt"} and {"t": "location", "lat", "lon", "walking"} back when a
viewer connects, and the location after each change). The server also sends
the app's log as it comes, {"t": "log", "lines": [[time, level, tag, message],
...]}, everything it keeps first (AppLog). GET /screenshot (?at= the player's
local time, for the file's name) is a PNG of the app's display, as a download.

For agents (the front door's MCP endpoint drives these): GET /views is what's
on the screen as a short list (views()), POST /act does a list of taps,
swipes, keys, text and screen sizes and answers with the screen once it
settles (act()), GET /logcat?n=&level=&app= is the end of the app's log
(AppLog.text()).

A phone started with no app (no /app/app.apk and no /app/parts) waits for
one: PUT /apk with an APK as the body (curl -T app.apk) installs it, starts
it and answers once it is up (take_apk()); a later PUT replaces it. Until
then /views, /act, /display and /screenshot answer 503. A phone started with
its app refuses the PUT.

Environment: PORT, STREAM_TOKEN (required as ?t= when set), FPS, WIDTH, HEIGHT,
SCREEN_SIDE (the X screen's side, which no window may pass), APP_EVENTS
(apksim's stdout, which start.sh copies to a file), APP_LOG (its stderr, the
same way), APP_PROFILE (the device as
it is now, which start.sh starts the app on when it starts again), APKSIM_SOCK
(the app's control socket, when the app runs as another user), APP_UPLOAD
(where an uploaded APK goes; start.sh sets it when the phone started with no
app), UPLOAD_MB (the largest APK taken, 512).
"""

import base64
import collections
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
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

PORT = int(os.environ.get("PORT", "8080"))
TOKEN = os.environ.get("STREAM_TOKEN", "")
FPS = int(os.environ.get("FPS", "30"))
W = int(os.environ.get("WIDTH", "540"))
H = int(os.environ.get("HEIGHT", "1200"))
DISPLAY = os.environ.get("DISPLAY", ":99")
SIDE = int(os.environ.get("SCREEN_SIDE", "1680"))
EVENTS = os.environ.get("APP_EVENTS", "/tmp/app.out")
APP_LOG = os.environ.get("APP_LOG", "/tmp/app.log")
NOW = os.environ.get("APP_PROFILE", "/tmp/profile.json")
UPLOAD = os.environ.get("APP_UPLOAD", "")
MAX_UPLOAD = int(os.environ.get("UPLOAD_MB", "512")) << 20
SOCK = os.environ.get("APKSIM_SOCK") or os.path.expanduser(
    f"~/.apksim/run/{os.environ.get('INSTANCE', 's')}/control.sock")
PAGE = (Path(__file__).parent / "player.html").read_bytes()
PROFILE = json.loads((Path(__file__).parent / "profile.json").read_text())
DPI = PROFILE.get("densityDpi", 160)
# The screens the player may pick, a side at a time, in dp: from a flip
# phone's cover screen to a tablet. Not more pixels than that tablet has at
# the phone's density (1280x800 dp, 1680x1050 at 210 dpi): the app draws all
# of them and the encoder sends them (spike/FINDINGS.md, "Screen sizes").
MIN_DP, MAX_DP = 240, 1280
MAX_PIXELS = round(1280 * DPI / 160) * round(800 * DPI / 160)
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

    Each new size is written to APP_PROFILE, so the app that starts again
    after it quits (Back on its first screen, Restart) finds the device as it
    was: the same screen, the same way up.

    An app that asks for landscape as it starts and takes the turn itself
    (relaunched=0: it handles the configuration change, as SDL games do) keeps
    drawing into a buffer of the old, portrait size, which apksim stretches. A
    phone would have it right, so the app is started again once, on a display
    that is landscape from the start.

    An app that asked for an orientation holds it, as on a phone: Rotate is
    off from then on (apksim's rotate would turn it anyway).

    Rotate is off too while the app restarts, from its run's "exit" line to
    the next one's "resumed" (up): a rotate that lands while apksim starts
    turns the display, then fails without saying so (COS-409).

    Only the newest size is acted on: apksim takes each move of its window as
    the player resizing it, and resizes the display to match. Moving it to an
    older size, after two quick turns, started a chase that never ended
    (COS-410). A "host_window" line is the display following such a move, so
    the window is already that size.

    start.sh's loop writes "apk-stream run N" before each run and
    "apk-stream exit N CODE" after it, N naming the file it ran: how an
    upload's answer knows its own run from the one before (take_apk())."""

    OPENED = re.compile(rb"^DROIDSIM-RUN window .*?\bwindow=(\d+)x(\d+)\b.*?\bx11=(0x[0-9a-f]+)")
    TURNED = re.compile(rb"^DROIDSIM-RUN display-changed size=(\d+)x(\d+)")
    UP = re.compile(rb"^DROIDSIM-RUN (resumed|exit)\b")
    ROTATION = re.compile(rb"\brotation=(\d+)")
    TITLE = re.compile(rb"\btitle=(.*)$")
    ASKED = re.compile(rb"\breason=requestedOrientation")
    TAKEN = re.compile(rb"\brelaunched=0\b")
    MOVED = re.compile(rb"\breason=host_window_")
    LOOP = re.compile(rb"^apk-stream (run|exit) (\d+)(?: (\d+))?")

    def __init__(self, w, h):
        self.size, self.seq, self.xid, self.opened, self.locked = (w, h), 0, None, 0.0, False
        self.rotation, self.title, self.up, self.turned = 0, "", False, False
        self.run, self.ended = None, None  # the file running; (file, exit code) of the last to end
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
                    applog.event(line)
                    if size := self.read(line):
                        pending, due = (size, not self.MOVED.search(line)), time.monotonic() + 0.2

    def read(self, line):
        """Take in one line of apksim's; the window's new size, if it has one."""
        if m := self.LOOP.match(line):
            if m[1] == b"run":
                self.run, self.up = m[2].decode(), False
            else:
                self.ended = (m[2].decode(), int(m[3] or 0))
            return None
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
                and time.monotonic() - self.opened < 5 and not self.turned):
            print("the app asked for landscape as it started; starting it again on its side", flush=True)
            self.turned = True
            save_profile(*size)
            _quietly(ctl.cmd, "quit")
        return size

    def settle(self, size, move):
        if move and self.xid:
            self.place(*size)
        if size != self.size:
            print(f"window {self.size[0]}x{self.size[1]} -> {size[0]}x{size[1]}", flush=True)
            self.size, self.seq = size, self.seq + 1
            _quietly(save_profile, *size)


def save_profile(w, h):
    """The device as it is now, w x h the way up it is, for start.sh to start
    the app on next time."""
    tmp = NOW + ".tmp"
    Path(tmp).write_text(json.dumps(dict(PROFILE, width=w, height=h)))
    os.replace(tmp, NOW)


def screen_size(w_dp, h_dp):
    """The display, in pixels, for a screen the player asks for in dp: each
    side within MIN_DP..MAX_DP, no more than MAX_PIXELS in all (smaller, the
    same shape) and no side past the X screen, even (H.264 wants that)."""
    w, h = float(w_dp), float(h_dp)
    if not (math.isfinite(w) and math.isfinite(h)):
        raise ValueError(f"no such screen: {w_dp} x {h_dp}")
    w, h = (min(max(v, MIN_DP), MAX_DP) * DPI / 160 for v in (w, h))
    s = min(1.0, math.sqrt(MAX_PIXELS / (w * h)), SIDE / w, SIDE / h)
    return round(w * s / 2) * 2, round(h * s / 2) * 2


def resize(w_dp, h_dp):
    """A screen of w_dp x h_dp, as the device is held now (screen_size()
    brings it in range); its size in pixels."""
    w, h = screen_size(w_dp, h_dp)
    if window.up:
        ctl.cmd(f"resize {w} {h}")
    else:  # starting again: it starts at this size (Window.follow says so)
        save_profile(w, h)
    return w, h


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

    WALK = (100.0, 1.4, 12)  # metres out, metres a second, points a lap

    def __init__(self):
        self.tilt = (0.0, 1.0)
        self.location = None  # (lat, lon), once the player picks one
        self.route = None     # the route command, while it walks
        self.around = None    # (lat, lon) it walks around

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
        self.location, self.route = (lat, lon), None

    def walk(self):
        """Round and round a circle about where the device was put, at a
        walking pace (a lap is about 7 minutes), until it's put somewhere."""
        at = PROFILE.get("location", {})
        lat, lon = self.location or (at.get("latitude", 0.0), at.get("longitude", 0.0))
        r, speed, n = self.WALK
        leg = 2 * math.pi * r / n / speed
        points = []
        for i in range(n + 1):  # back to the first, then the loop starts again there
            a = 2 * math.pi * i / n
            points.append(f"{lat + r * math.cos(a) / 111320:.6f},"
                          f"{lon + r * math.sin(a) / (111320 * math.cos(math.radians(lat))):.6f},"
                          f"{leg if i else 0:.1f}")
        self.route, self.around = "location route loop " + ";".join(points), (lat, lon)
        ctl.cmd(self.route)

    def restore(self, opened: bool):
        if opened and self.route:
            ctl.cmd(self.route)
        elif opened and self.location:
            self.set_location(*self.location)
        self._tilt()


class AppLog:
    """The app's log, for the player's Logcat and agents' /logcat.

    It comes from two places that never hold the same line. apksim prints the
    log at I and up on its stderr, which start.sh copies to APP_LOG across
    restarts: the only place a crash's stack trace outlives the app, whose
    own buffer dies with it. D and V are only in that buffer (the socket's
    logcat), read about once a second while a viewer is connected, and for
    /logcat. Each run's end, from apksim's stdout, goes in as a line of its
    own: level "!", the tag says how (crash, anr, quit, exit).

    An entry is [time, level, tag, message], the time as logcat writes it
    ("12-20 15:45:41.219", the container's clock, apksim's too). Entries are
    kept in the order they came, so a D line may come after an I line logged
    after it; sorted() puts them in time order. A line of apksim's that isn't
    a log line has no level and no tag, and the time of the line before."""

    LINE = re.compile(r"^(\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})\s+\d+\s+\d+\s+([VDIWEF])\s+(.*?)\s*: ?(.*)$")
    CRASH = re.compile(rb"^DROIDSIM-RUN crash .*?\bexception=(\S+)")
    EXIT = re.compile(rb"^DROIDSIM-RUN exit status=(\d+)")
    LEVELS = "VDIWEF"
    KEEP = 5000

    def __init__(self):
        self.entries = collections.deque(maxlen=self.KEEP)
        self.n = 0                  # entries ever added: entries[-1] is the nth
        self.cond = threading.Condition()
        self.seen = collections.deque()  # D and V lines already taken from the buffer
        self.seen_set = set()
        self.polling = threading.Lock()
        self.last = self.now()
        self.crash = None           # the exception of the run that's ending
        self.viewers = 0

    @staticmethod
    def now():
        t = time.time()
        return time.strftime("%m-%d %H:%M:%S", time.localtime(t)) + f".{int(t * 1000) % 1000:03d}"

    @staticmethod
    def own(e):
        """apksim's own lines, not the app's."""
        return not e[1] or e[2].startswith("droidsim") or e[2] == "apksim_engine"

    def _add(self, entries):
        if entries:
            with self.cond:
                self.entries.extend(entries)
                self.n += len(entries)
                self.cond.notify_all()

    def follow(self):
        """APP_LOG as it grows."""
        while not os.path.exists(APP_LOG):
            time.sleep(0.2)
        with open(APP_LOG, "rb") as f:
            buf = b""
            while True:
                chunk = f.read(1 << 16)
                if not chunk:
                    time.sleep(0.1)
                    continue
                buf += chunk
                *lines, buf = buf.split(b"\n")
                entries = []
                for raw in lines:
                    line = raw.decode(errors="replace").rstrip("\r")
                    if not line.strip():
                        continue
                    if m := self.LINE.match(line):
                        self.last = m[1]
                        # Our own requests to the socket, which an agent's
                        # every action adds a dozen of: never the app's.
                        if m[3] != "droidsim-ctl":
                            entries.append([m[1], m[2], m[3], m[4]])
                    else:
                        entries.append([self.last, "", "", line])
                self._add(entries)

    def event(self, line: bytes):
        """A line of apksim's stdout: a run that ends gets a line of its own."""
        if m := self.CRASH.match(line):
            self.crash = m[1].decode(errors="replace").rsplit(".", 1)[-1]
        elif m := self.EXIT.match(line):
            status = int(m[1])
            how, text = {1: ("crash", f"The app crashed ({self.crash or 'a fatal signal'})"),
                         3: ("anr", "The app stopped responding (ANR)"),
                         0: ("quit", "The app quit")}.get(status, ("exit", f"The app exited with {status}"))
            self.crash = None
            self._add([[self.now(), "!", how, text + " and starts again"]])

    def poll(self):
        """The D and V lines in the running app's buffer that aren't in yet."""
        if not window.up:  # the socket would wait for the app to come back
            return
        with self.polling:
            try:
                text = ctl.cmd("logcat -t 1000 droidsim-ctl:S *:V").decode(errors="replace")
            except Exception:
                return
            entries = []
            for line in text.splitlines():
                m = self.LINE.match(line)
                if not m or m[2] not in ("V", "D") or line in self.seen_set:
                    continue
                self.seen.append(line)
                self.seen_set.add(line)
                if len(self.seen) > 2 * 1000:
                    self.seen_set.discard(self.seen.popleft())
                entries.append([m[1], m[2], m[3], m[4]])
            self._add(entries)

    def poll_while_watched(self):
        while True:
            time.sleep(1)
            if self.viewers:
                _quietly(self.poll)

    def stream(self, ws: "WebSocket", stop: threading.Event):
        """Everything kept, in time order, then what comes, to one viewer: a
        message at most every quarter second."""
        with self.cond:
            self.viewers += 1
        try:
            self.poll()
            upto = 0
            while not stop.is_set():
                with self.cond:
                    self.cond.wait_for(lambda: self.n > upto or stop.is_set(), timeout=1)
                    first = self.n - len(self.entries) + 1   # the number of entries[0]
                    new = list(self.entries)[max(upto + 1 - first, 0):]
                    fresh, upto = upto == 0, self.n
                if fresh:
                    new.sort(key=lambda e: e[0])
                for i in range(0, len(new), 1000):
                    ws.send(0x1, json.dumps({"t": "log", "lines": new[i:i + 1000]}).encode())
                time.sleep(0.25)
        except OSError:
            pass
        finally:
            with self.cond:
                self.viewers -= 1

    def text(self, n: int, level: str = "V", app: bool = False) -> str:
        """The last n lines at level and up, in time order, as text; app
        leaves apksim's own out."""
        level = level if level in self.LEVELS else "V"
        with self.cond:
            kept = sorted(self.entries, key=lambda e: e[0])
        out = []
        for e in kept:
            t, lv, tag, msg = e
            if lv == "!":
                out.append(f"{t} ----- {msg} -----")
            elif (app and self.own(e)) or self.LEVELS.index(lv or "V") < self.LEVELS.index(level):
                continue
            else:
                out.append(f"{t} {lv} {tag}: {msg}" if lv else f"{t} {msg}")
        return "".join(line + "\n" for line in out[-n:])


window = Window(W, H)
device = Device()
applog = AppLog()
threading.Thread(target=window.follow, daemon=True).start()
threading.Thread(target=applog.follow, daemon=True).start()
threading.Thread(target=applog.poll_while_watched, daemon=True).start()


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
            ws.send(0x1, json.dumps({"t": "size", "w": w, "h": h, "dpi": DPI,
                                     "locked": window.locked}).encode())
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
    elif waiting():
        pass                               # no app yet to hear it
    elif t in ("down", "move", "up"):
        ctl.cmd(f"input {t} {int(msg['x'])} {int(msg['y'])}")
    elif t == "key":
        ctl.cmd(f"input key {key(msg['k'])}")
    elif t == "text":
        ctl.cmd("input text " + json.dumps(msg["s"]))
    elif t == "rotate" and not window.locked and window.up:
        turned = json.loads(ctl.cmd("display"))["rotation"] in (90, 270)
        if window.up:  # the app may have gone while that waited for the socket
            ctl.cmd("rotate 0" if turned else "rotate 90")
    elif t == "resize":
        resize(msg["w"], msg["h"])
    elif t == "restart" and window.up:
        ctl.cmd("quit")
    elif t == "night":
        ctl.cmd("night yes" if msg.get("on") else "night no")
        send_night(ws)
    elif t == "tilt":
        device.set_tilt(float(msg["x"]), float(msg["y"]))
    elif t == "location":
        device.set_location(float(msg["lat"]), float(msg["lon"]))
        send_location(ws)
    elif t == "walk":
        device.walk()
        send_location(ws)


def key(k) -> str:
    """A key for apksim's input key (BACK, ENTER, DEL, VOLUME_UP, ...), and
    nothing that would end the line."""
    if not re.fullmatch(r"[A-Z0-9_+]+", str(k)):
        raise ValueError(f"no such key: {k!r}")
    return str(k)


def send_night(ws: WebSocket):
    # "Night mode: yes (configuration night=yes)"
    on = ctl.cmd("night").decode().split(":", 1)[1].split()[0] == "yes"
    ws.send(0x1, json.dumps({"t": "night", "on": on}).encode())


def send_location(ws: WebSocket):
    """Where the device is, or what it walks around."""
    at = json.loads(ctl.cmd("location state"))["position"]
    lat, lon = device.around if device.route else (at["latitude"], at["longitude"])
    ws.send(0x1, json.dumps({"t": "location", "lat": lat, "lon": lon,
                             "walking": device.route is not None}).encode())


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
    return {"app": window.title, "width": dw, "height": dh, "dpi": DPI,
            "rotation": d["display"].get("rotation", 0), "canvas": canvas, "items": items}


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
    {"t": "key", "k"} (BACK, ENTER, DEL, ...), {"t": "wait", "ms"},
    {"t": "resize", "w", "h"} (in dp, as the player's), {"t": "rotate"} (to
    landscape, or back) and {"t": "night", "on"} (dark mode), as the
    player's buttons."""
    for i, a in enumerate(actions):
        t = a.get("t")
        if t == "resize":
            # The display changes a moment after the socket answers, and the
            # app relaunches on it: wait for the first, settle() the second.
            want = resize(a["w"], a["h"])
            until = time.monotonic() + 5
            while time.monotonic() < until:
                d = json.loads(ctl.cmd("display"))
                if (d.get("width"), d.get("height")) == want:
                    break
                time.sleep(0.1)
        elif t == "rotate":
            # Off when the player's Rotate is: an app that asked for an
            # orientation holds it, and a rotate while the app restarts fails
            # without saying so (Window).
            if window.locked:
                raise ValueError("the app asked for this orientation itself and holds it")
            if not window.up:
                raise ValueError("the app is restarting: try again in a moment")
            was = json.loads(ctl.cmd("display"))["rotation"]
            ctl.cmd("rotate 0" if was in (90, 270) else "rotate 90")
            until = time.monotonic() + 5
            while time.monotonic() < until:
                if json.loads(ctl.cmd("display")).get("rotation") != was:
                    break
                time.sleep(0.1)
        elif t == "night":
            ctl.cmd("night yes" if a.get("on") else "night no")
        elif t == "tap":
            ctl.cmd(f"input tap {int(a['x'])} {int(a['y'])}")
        elif t == "swipe":
            ctl.cmd(f"input swipe {int(a['x1'])} {int(a['y1'])} {int(a['x2'])} {int(a['y2'])} "
                    f"{int(a.get('ms', 300))}")
        elif t == "text":
            ctl.cmd("input text " + json.dumps(str(a["s"])))
        elif t == "key":
            ctl.cmd(f"input key {key(a['k'])}")
        elif t == "wait":
            time.sleep(min(float(a.get("ms", 500)), 10000) / 1000)
        else:
            raise ValueError(f"no such action: {t!r}")
        if i < len(actions) - 1 and t != "wait":
            settle(quiet=0.2, most=1.0)
    settled = settle()
    return {"settled": settled, **views()}


class Refused(Exception):
    def __init__(self, code, why, log=()):
        super().__init__(why)
        self.code, self.log = code, list(log)


def waiting():
    """The phone was started with no app and none has come yet: nothing
    answers on the control socket, and a request for it would wait for good."""
    return bool(UPLOAD) and not os.path.exists(UPLOAD)


uploading = threading.Lock()


def upload_refusal(size: int):
    """Why an upload of `size` bytes isn't taken, before any of it is read."""
    if not UPLOAD:
        return 409, "This phone was started with its app. One started with none takes an APK here."
    if size <= 0:
        return 411, "Send the APK as the body, with its length: curl -T app.apk"
    if size > MAX_UPLOAD:
        return 413, f"That is {size / 1e6:.0f} MB; the limit is {MAX_UPLOAD / 1e6:.0f} MB."
    return None


def take_apk(rfile, size: int, wait: float = 120) -> dict:
    """An APK for a phone that was started with none, or one to replace the
    last upload: `size` bytes from rfile to APP_UPLOAD, where start.sh's loop
    finds it. apksim installs it (the instance keeps the last app's data, and
    a different package is installed beside it). Answers once its run is up,
    at most `wait` seconds on, with the app's name; a file apksim can't start
    is refused with apksim's own reason, and the phone waits for another."""
    if no := upload_refusal(size):
        raise Refused(*no)
    if not uploading.acquire(blocking=False):
        raise Refused(409, "Another upload is under way.")
    try:
        part, left = UPLOAD + ".part", size
        with open(part, "wb") as f:
            while left:
                chunk = rfile.read(min(left, 1 << 20))
                if not chunk:
                    os.unlink(part)
                    raise ConnectionError("the upload stopped short")
                f.write(chunk)
                left -= len(chunk)
        try:
            names = zipfile.ZipFile(part).namelist()
        except zipfile.BadZipFile:
            names = []
        if "AndroidManifest.xml" not in names:
            os.unlink(part)
            raise Refused(422, "That is a set of APKs; this takes one APK." if any(
                n.endswith(".apk") for n in names) else "That isn't an APK.")
        os.chmod(part, 0o644)                # the app may run as another user
        ino, t0, mark = str(os.stat(part).st_ino), time.monotonic(), applog.n
        # A new app starts on the phone as it was at first: upright, free to turn.
        window.locked, window.turned, window.ended = False, False, None
        if os.path.exists(NOW):
            _quietly(os.unlink, NOW)
        os.replace(part, UPLOAD)
        applog._add([[applog.now(), "!", "upload", f"An APK was uploaded ({size / 1e6:.1f} MB)"]])
        asked = False
        while time.monotonic() - t0 < wait:
            if window.run == ino and window.up:
                return {"app": window.title, "seconds": round(time.monotonic() - t0, 1)}
            if window.ended and window.ended[0] == ino:
                code = window.ended[1]
                time.sleep(0.3)              # what apksim said about it is on its way in
                with applog.cond:
                    new = list(applog.entries)[-(applog.n - mark):] if applog.n > mark else []
                said = [e[3] for e in new if not e[1] and not e[3].startswith("libunwind:")][-5:]
                if code == 2:
                    why = next((m.split(": ", 2)[-1] for m in reversed(said) if m.startswith("droidsim: ")),
                               "apksim couldn't start it")
                    raise Refused(422, f"It can't run here: {why}. The phone is waiting for another APK.", said)
                raise Refused(422, f"The app ended before it showed anything (exit code {code}); "
                                   "it is starting again. /logcat has its log.", said)
            # The app before this one has to go, once it can hear it.
            if not asked and window.run != ino and window.up:
                asked = True
                _quietly(ctl.cmd, "quit")
            time.sleep(0.05)
        raise Refused(504, f"The app showed nothing for {wait:.0f} s. /logcat has its log.")
    finally:
        uploading.release()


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
        if url.path in ("/display", "/screenshot", "/views") and waiting():
            return self._no_app()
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
            q = parse_qs(url.query)
            n = max(1, min(int(q.get("n", ["80"])[0]), AppLog.KEEP))
            applog.poll()
            return self._reply(200, "text/plain; charset=utf-8", applog.text(
                n, q.get("level", ["V"])[0].upper(), q.get("app", ["0"])[0] in ("1", "true")).encode())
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
        if waiting():
            return self._no_app()
        try:
            actions = json.loads(body)["actions"]
            if not isinstance(actions, list) or len(actions) > 50:
                raise ValueError("actions: a list of at most 50")
            out = act(actions)
        except (ValueError, KeyError, TypeError, RuntimeError) as e:
            return self._reply(400, "application/json", json.dumps({"error": str(e)}).encode())
        self._reply(200, "application/json", json.dumps(out).encode())

    def do_PUT(self):
        """PUT /apk (curl -T app.apk): the app for a phone started with none
        (take_apk()). ?wait= seconds for it to come up, 120 unless said. The
        answer is JSON: the app's name, or {"error"}."""
        size = int(self.headers.get("Content-Length") or 0)
        if no := self._put_refusal():
            if 0 < size <= 1 << 20:        # a small body is read, so the sender reads the answer
                self.rfile.read(size)
            return self._put_reply(*no)
        try:
            wait = min(max(float(parse_qs(urlparse(self.path).query).get("wait", ["120"])[0]), 0), 600)
            out = take_apk(self.rfile, size, wait)
        except Refused as e:
            return self._put_reply(e.code, str(e), e.log)
        except (ValueError, OSError) as e:
            return self._put_reply(400, str(e))
        self._put_reply(200, out)

    def _put_refusal(self):
        url = urlparse(self.path)
        if not self._authorized(url.query):
            return 403, "forbidden"
        if url.path != "/apk":
            return 404, "not found"
        return upload_refusal(int(self.headers.get("Content-Length") or 0))

    def handle_expect_100(self):
        # curl asks before it sends a large body: refused here, it never sends it.
        if self.command == "PUT" and (no := self._put_refusal()):
            self._put_reply(*no)
            return False
        return super().handle_expect_100()

    def _put_reply(self, code, out, log=()):
        if code != 200:
            out = {"error": out, **({"log": list(log)} if log else {})}
        # Closed after it: whatever of a refused body wasn't read can't be a request.
        self._reply(code, "application/json", json.dumps(out).encode() + b"\n", {"Connection": "close"})

    def _no_app(self):
        self._reply(503, "application/json", json.dumps(
            {"error": "This phone has no app yet: PUT an APK to /apk (curl -T app.apk)."}).encode())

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
        ws.send(0x1, json.dumps({"t": "hello", "w": w, "h": h, "fps": FPS, "dpi": DPI,
                                 "min": MIN_DP, "max": MAX_DP, "pixels": MAX_PIXELS}).encode())
        stop = threading.Event()
        threading.Thread(target=video_pump, args=(ws, stop), daemon=True).start()
        threading.Thread(target=_quietly, args=(send_device, ws), daemon=True).start()
        threading.Thread(target=_quietly, args=(applog.stream, ws, stop), daemon=True).start()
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
