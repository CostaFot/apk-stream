"""Phones for other people's agents: an MCP endpoint on the front door.

An agent (Claude Code, say) adds the endpoint once:
    claude mcp add --transport http apk-stream https://<front door>/mcp \
        --header "Authorization: Bearer <key>"
and gets tools to start a phone, read its screen as a short list, tap, type,
swipe, go back, change the screen's size, take a screenshot, read the log and
stop it. A remote server can't read the agent's disk, so start_phone hands out
a one-time upload URL for `curl -T`. Every phone has a watch link, the same page a person gets, where
anyone with the link can watch the agent and take over.

The screen comes from the phone's server.py (/views, /act): one line per thing
to read or touch, with its centre in display pixels. After the first look an
action answers with only what changed, which keeps an agent's context small.

Keys: AGENT_KEYS, "name=key,name=key" (one per developer), and optional: an
agent with a key uploads its own app and gets phones with internet; one
without (no Authorization header) gets the samples on offline phones and the
same per-address limits as the page without the password, and is known by its
address. A phone belongs to the key, or the address, that started it. On
localhost with no AGENT_KEYS, every phone is online and any agent uploads.
Phones count against MAX_PHONES and DAILY_PHONE_HOURS like
the page's. Nobody's
page polls an agent's phone, so its heartbeat is the agent's calls, and it
stops after AGENT_IDLE_SECONDS (300) without one.

Speaks MCP's streamable HTTP transport, JSON responses only (no SSE), with the
standard library: POST /mcp with JSON-RPC 2.0.
"""

import base64
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import unquote

door = None                     # the frontdoor module, set by it at import

KEYS = dict(p.split("=", 1) for p in os.environ.get("AGENT_KEYS", "").split(",") if "=" in p)
IDLE = int(os.environ.get("AGENT_IDLE_SECONDS", "300"))
UPLOAD_MINUTES = 15
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
UPLOADS: dict[str, dict] = {}   # one-time upload token -> {"id", "owner", "until"}
LOCKS: dict[str, threading.Lock] = {}   # phone ID -> one call at a time
CALLS: dict[str, int] = {}               # phone ID -> calls running or waiting
COUNTING = threading.Lock()

ABOUT = ("Android phones in the cloud: start one for an APK, read its screen as text, tap, type "
         "and swipe, make it a tablet or a foldable, and share a link where a person can watch. "
         "Start with start_phone, then look. "
         "Calls on one phone run one at a time, in the order they arrive, so don't send them in "
         "parallel: to do several things in a row, use steps. Without a key, only the samples "
         "run, and without internet.")

PHONE = {"type": "string", "description": "The phone's ID, from start_phone."}
# The player's Size presets (session/player.html), as the device is held
DEVICES = {"phone": (411, 914), "small phone": (360, 640), "foldable": (841, 701),
           "tablet": (1280, 800)}
TARGET = ("What to touch: a label as look shows it (exact, or a unique part of it, any case), "
          "or \"x,y\" in display pixels.")
STEP = {
    "type": "object",
    "description": "One action: exactly one of tap, type, key, swipe, back, wait.",
    "properties": {
        "tap": {"type": "string", "description": TARGET},
        "type": {"type": "string", "description": "Text to type into the focused field."},
        "key": {"type": "string", "description": "A key: ENTER, DEL, TAB, BACK, ESCAPE, ..."},
        "swipe": {"type": "string", "enum": ["up", "down", "left", "right"],
                  "description": "Which way the finger moves: up scrolls down a list."},
        "back": {"type": "boolean"},
        "wait": {"type": "number", "description": "Milliseconds to wait, at most 10000."},
        "on": {"type": "string", "description": "With swipe: where to swipe. " + TARGET},
    },
}

TOOLS = [
    {"name": "start_phone",
     "description": "Start an Android phone (Android 17, x86_64, no Play Services). For your own "
                    "app, which needs a key, call it without sample: the answer has a one-time "
                    "URL to upload the APK or split set (.apk, .apks, .apkm, .xapk) to with "
                    "curl -T, after which the phone starts. With sample, it runs a ready app. Either way, then call look. "
                    "A phone lasts a few minutes; stop it with stop_phone when done.",
     "inputSchema": {"type": "object", "properties": {
         "sample": {"type": "string", "description": "A ready app instead of an upload: "
                                                     "\"notaphone\" (Not a Phone, a hardware test)."}}}},
    {"name": "look",
     "description": "What's on the phone's screen, one line per thing to read or touch: its kind "
                    "(button, field, check, text), its label and its centre as @x,y. Waits for the "
                    "phone to finish starting. A screen that draws its own pixels (a game) has "
                    "nothing to list: use screenshot.",
     "inputSchema": {"type": "object", "properties": {"phone": PHONE}, "required": ["phone"]}},
    {"name": "tap",
     "description": "Tap something on the screen. Answers with what changed.",
     "inputSchema": {"type": "object", "properties": {"phone": PHONE, "target": {
         "type": "string", "description": TARGET}}, "required": ["phone", "target"]}},
    {"name": "type",
     "description": "Type text, into the focused field or the one named by into, optionally "
                    "pressing Enter after it. Answers with what changed.",
     "inputSchema": {"type": "object", "properties": {
         "phone": PHONE, "text": {"type": "string"},
         "into": {"type": "string", "description": "A field to tap first. " + TARGET},
         "enter": {"type": "boolean", "description": "Press Enter after the text."}},
         "required": ["phone", "text"]}},
    {"name": "swipe",
     "description": "Swipe across the screen, or across the thing named by on. The direction is "
                    "the finger's: up scrolls a list down. Answers with what changed.",
     "inputSchema": {"type": "object", "properties": {
         "phone": PHONE, "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
         "on": {"type": "string", "description": "Where to swipe. " + TARGET}},
         "required": ["phone", "direction"]}},
    {"name": "back",
     "description": "Press Back. Answers with what changed.",
     "inputSchema": {"type": "object", "properties": {"phone": PHONE}, "required": ["phone"]}},
    {"name": "steps",
     "description": "Do several actions in order in one call (a form: tap a field, type, tap the "
                    "next, type, tap Submit), then answer with what changed. Each tap is matched "
                    "against the screen as it is when its turn comes.",
     "inputSchema": {"type": "object", "properties": {
         "phone": PHONE, "steps": {"type": "array", "items": STEP, "maxItems": 50}},
         "required": ["phone", "steps"]}},
    {"name": "resize",
     "description": "Change the screen's size, for the layouts of other devices: a device, or "
                    "any width and height in dp (240 to 1280 a side, no more area than the "
                    "tablet). The density stays the same, so it's a bigger or smaller screen, not "
                    "a different phone. The app goes through a configuration change, as on a "
                    "foldable, and the size stays until the next resize. Answers with the whole "
                    "new screen.",
     "inputSchema": {"type": "object", "properties": {
         "phone": PHONE,
         "device": {"type": "string", "enum": list(DEVICES),
                    "description": ", ".join(f"{k}: {w}x{h} dp" for k, (w, h) in DEVICES.items())
                                   + ". The phone starts as phone."},
         "width": {"type": "number", "description": "In dp, instead of device."},
         "height": {"type": "number", "description": "In dp, instead of device."}},
         "required": ["phone"]}},
    {"name": "screenshot",
     "description": "A picture of the screen, at its size in pixels (look's first line says it). "
                    "Costs far more context than look, more the bigger the screen; use it for "
                    "screens look can't read, or to check how something looks.",
     "inputSchema": {"type": "object", "properties": {"phone": PHONE}, "required": ["phone"]}},
    {"name": "logcat",
     "description": "The end of the app's log, oldest first, for crashes and errors. It goes back "
                    "across restarts: a crash's stack trace is still there once the app has started "
                    "again, and a ----- line marks each time it ended. D and V lines only from the "
                    "app as it runs now.",
     "inputSchema": {"type": "object", "properties": {
         "phone": PHONE, "lines": {"type": "integer", "description": "How many (default 80)."},
         "level": {"type": "string", "enum": ["V", "D", "I", "W", "E"],
                   "description": "The lowest level to include (default V, all of them)."},
         "include_apksim": {"type": "boolean",
                            "description": "Include the lines of apksim, the Android runtime "
                                           "around the app (default false; there are many)."}},
         "required": ["phone"]}},
    {"name": "stop_phone",
     "description": "Stop the phone. Its app and everything in it are deleted.",
     "inputSchema": {"type": "object", "properties": {"phone": PHONE}, "required": ["phone"]}},
]


class Refused(Exception):
    """A tool call that can't be done; the message goes back to the agent."""


class NotOnScreen(Refused):
    """A tap's label isn't on the screen. retryable: nothing was done yet."""
    retryable = False


# --- the HTTP side ---------------------------------------------------------

def owner(handler):
    """(who, online), or None for a wrong key. No key: the address, offline."""
    given = (handler.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
    if not KEYS and door.LOCAL:
        return "local", True
    if not given or not KEYS:
        return "ip:" + handler._client(), False
    for name, key in KEYS.items():
        if hmac.compare_digest(given.encode(), key.encode()):
            return name, True
    return None


def base_url(handler):
    proto = handler.headers.get("X-Forwarded-Proto") or ("https" if not door.LOCAL else "http")
    return f"{proto}://{handler.headers.get('Host') or f'{door.HOST}:{door.PORT}'}"


def mcp(handler):
    """POST /mcp: one JSON-RPC message (or a batch) in, the answer out."""
    size = int(handler.headers.get("Content-Length") or 0)
    body = handler.rfile.read(size) if 0 < size <= 1 << 20 else b""
    if handler._client_locked():
        return handler._json(429, {"error": "Too many wrong keys. Try again in ten minutes."})
    who = owner(handler)
    if who is None:
        handler._failed()
        return handler._json(401, {"jsonrpc": "2.0", "id": None, "error": {
            "code": -32001, "message": "That key is wrong. Leave out the Authorization header "
                                       "for phones without internet."}})
    try:
        msg = json.loads(body)
    except ValueError:
        return handler._json(400, {"jsonrpc": "2.0", "id": None,
                                   "error": {"code": -32700, "message": "Not JSON."}})
    ctx = {"owner": who[0], "online": who[1], "ip": handler._client(), "base": base_url(handler)}
    if isinstance(msg, list):
        out = [r for r in (answer(m, ctx) for m in msg) if r is not None]
        return handler._json(200, out) if out else handler._empty(202)
    out = answer(msg, ctx)
    return handler._json(200, out) if out is not None else handler._empty(202)


def answer(msg, ctx):
    """A JSON-RPC response, or None for a notification."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Bad request."}}
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None                          # notifications/initialized and the like
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "apk-stream", "version": "0.1"},
                  "instructions": ABOUT}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        result = call(params.get("name"), params.get("arguments") or {}, ctx)
    else:
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"No method {method}."}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def call(name, args, ctx):
    tool = {"start_phone": start_phone, "look": look, "tap": tap, "type": type_,
            "swipe": swipe, "back": back, "steps": steps, "resize": resize,
            "screenshot": screenshot, "logcat": logcat, "stop_phone": stop_phone}.get(name)
    if not tool:
        return text(f"There's no tool called {name}.", error=True)
    try:
        return one_at_a_time(tool, args, ctx)
    except Refused as e:
        return text(str(e), error=True)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return text(f"The phone didn't answer: {e}", error=True)


def one_at_a_time(tool, args, ctx):
    """Agents send calls in parallel (Back, and a tap on the screen Back goes
    to), which on one phone would interleave. They run one at a time, in the
    order they arrive; and a tap whose label isn't there while another call
    waits steps aside once, since it may be waiting for that call's screen."""
    phone = str(args.get("phone") or "")
    if not phone:
        return tool(args, ctx)
    lock = LOCKS.setdefault(phone, threading.Lock())
    with COUNTING:
        CALLS[phone] = CALLS.get(phone, 0) + 1
    try:
        for attempt in (1, 2):
            with lock:
                try:
                    return tool(args, ctx)
                except NotOnScreen as e:
                    if attempt == 2 or not e.retryable or CALLS[phone] < 2:
                        raise
            time.sleep(0.3)                  # the other call takes the lock
    finally:
        with COUNTING:
            CALLS[phone] -= 1


def text(s, error=False):
    return {"content": [{"type": "text", "text": s}], "isError": error}


def upload(handler, token, filename):
    """PUT (curl -T) or POST /api/upload/<token>/<name>: the APK for the phone
    start_phone promised. The token works once."""
    size = int(handler.headers.get("Content-Length") or 0)
    slot = UPLOADS.pop(token, None)
    refusal = None
    if not slot or slot["until"] < time.time():
        refusal = 404, "That upload URL is used or expired. Call start_phone for a new one."
    elif not size:
        refusal = 400, "The upload was empty."
    elif size > door.MAX_UPLOAD:
        refusal = 413, f"It is {size / 1e6:.0f} MB; the limit is {door.MAX_UPLOAD / 1e6:.0f} MB."
    else:
        refusal = door.capacity_refusal()    # start_phone gave the URL to a key's agent only
    if refusal:
        if 0 < size <= door.MAX_UPLOAD:
            handler._drain(size)
        return handler._text(refusal[0], refusal[1] + "\n")
    name = os.path.basename(unquote(filename or "")) or "app.apk"
    fd, apk = tempfile.mkstemp(prefix="frontdoor-", suffix=".apk")
    with os.fdopen(fd, "wb") as f:
        left = size
        while left:
            chunk = handler.rfile.read(min(left, 1 << 20))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    os.chmod(apk, 0o644)
    try:
        path, info = door.check_upload(apk, name[:120])
    except door.Rejected as e:
        os.unlink(apk)
        return handler._text(422, str(e) + "\n")
    s = door.Session(path, info, sid=slot["id"], owner=slot["owner"], idle=IDLE,
                     online=slot["online"], ip=slot["ip"])
    door.SESSIONS[s.id] = s
    handler._text(201, f"Phone {s.id} is starting with {door.Session._describe(info)}. "
                       "Call look to see its screen.\n")


# --- the tools -------------------------------------------------------------

def start_phone(args, ctx):
    if not args.get("sample") and not ctx["online"]:
        raise Refused("Your own APK needs a key (the Authorization header). Without one, start "
                      "a sample: " + ", ".join(k for k, v in door.SAMPLES.items()
                                                if not v.get("hidden")) + ".")
    refusal = (None if ctx["online"] else door.ip_refusal(ctx["ip"])) or door.capacity_refusal()
    if refusal:
        raise Refused(refusal[1])
    sid = secrets.token_urlsafe(9)
    watch = f"{ctx['base']}/s/{sid}"
    sample_id = args.get("sample")
    if sample_id:
        sample = door.SAMPLES.get(sample_id)
        if not sample:
            raise Refused(f"There's no sample called {sample_id}. "
                          f"Samples: {', '.join(door.SAMPLES)}.")
        s = door.start_sample(sample, sid=sid, owner=ctx["owner"], idle=IDLE,
                              online=ctx["online"], ip=ctx["ip"])
        return text(f"Phone {s.id} is starting {sample['name']}. Watch it at {watch}\n"
                    "Call look to see its screen (it waits for the phone).")
    token = secrets.token_urlsafe(18)
    for t in [t for t, u in UPLOADS.items() if u["until"] < time.time()]:
        UPLOADS.pop(t, None)
    UPLOADS[token] = {"id": sid, "owner": ctx["owner"], "online": ctx["online"], "ip": ctx["ip"],
                      "until": time.time() + UPLOAD_MINUTES * 60}
    url = f"{ctx['base']}/api/upload/{token}/"
    return text(f"Phone {sid} is waiting for its app. Upload the APK or split set (the URL works "
                f"once, for {UPLOAD_MINUTES} minutes):\n\n"
                f"    curl -sS -T path/to/app.apk '{url}'\n\n"
                f"Then call look with phone {sid}. Watch it at {watch}")


def session(args, ctx, wait=0):
    """The agent's phone, once it's ready (waiting up to `wait` seconds)."""
    sid = str(args.get("phone") or "")
    s = door.SESSIONS.get(sid)
    if not s:
        if any(u["id"] == sid for u in UPLOADS.values()):
            raise Refused(f"Phone {sid} is still waiting for its upload: run the curl command "
                          "start_phone gave.")
        raise Refused(f"There's no phone {sid}. It may have stopped; start_phone starts another.")
    if s.owner != ctx["owner"]:
        raise Refused(f"Phone {sid} isn't yours.")
    s.seen = time.time()
    until = time.time() + wait
    while s.state == "starting" and time.time() < until:
        time.sleep(0.5)
        s.seen = time.time()
    if s.state == "starting":
        last = s.steps[-1]
        raise Refused(f"Phone {sid} is still starting ({last['name']}: {last['detail']}, "
                      f"{s.public()['age']:.0f} s so far). Call look again.")
    if s.state == "failed":
        raise Refused(f"Phone {sid} didn't start: {s.error}")
    if s.state == "ended":
        raise Refused(f"Phone {sid} has stopped: {s.ended_why}.")
    return s


def _phone(req, timeout):
    """A request to the phone's server.py; its errors become the agent's."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read())["error"]
        except (ValueError, KeyError):
            why = f"HTTP {e.code}"
        raise Refused(f"The phone couldn't do it: {why}")


def phone_get(s, path, query="", timeout=30):
    return _phone(f"{s.phone.url}{path}?t={s.phone.token}{query}", timeout)


def phone_act(s, actions):
    req = urllib.request.Request(f"{s.phone.url}/act?t={s.phone.token}",
                                 data=json.dumps({"actions": actions}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    return json.loads(_phone(req, 90))


def lines(v):
    out = []
    for i in v["items"]:
        label = " ".join(i["label"].split())
        if len(label) > 120:
            label = label[:117] + "…"
        mark = (" [x]" if i["checked"] else " [ ]") if "checked" in i else ""
        out.append(f'{i["kind"]} "{label}"{mark} @{i["x"]},{i["y"]}')
    return out


SEEN = 8                        # screens remembered per phone, to diff against


def remember(s, ls):
    s.agent_seen = (getattr(s, "agent_seen", []) + [ls])[-SEEN:]


def screen(v, s, title="On the screen"):
    """The whole screen, and remember it for the next diff."""
    ls = lines(v)
    remember(s, ls)
    shape = "landscape" if v["width"] > v["height"] else "portrait"
    head = f"{v['app'] or 'The app'}, {v['width']}x{v['height']} {shape}. {title}:"
    body = "\n".join(ls) or "(nothing to read)"
    return f"{head}\n{body}{notes(v)}"


def notes(v):
    out = ""
    if v.get("canvas") and len(v["items"]) < 3:
        out += ("\nThis screen draws its own pixels (a game, GL or Flutter), so look can't read "
                "it: call screenshot, and tap by \"x,y\".")
    if v.get("settled") is False:
        out += "\n(Still moving after 3 s: an animation or a spinner. Look again for the rest.)"
    return out


def changes(v, s):
    """What changed since the agent saw the screen: against the last screen,
    or an earlier one it came back to (Back), whichever is closer; the whole
    screen when most of it is new."""
    new, seen = lines(v), getattr(s, "agent_seen", [])
    if not seen:
        return screen(v, s)

    def diff(old):
        o, n = set(old), set(new)
        return [l for l in old if l not in n], [l for l in new if l not in o]

    last = len(seen) - 1
    i = min(range(len(seen)), key=lambda i: (len(sum(diff(seen[i]), [])), last - i))
    gone, added = diff(seen[i])
    if len(gone) + len(added) >= max(len(new), 4):
        return screen(v, s, "A new screen")
    remember(s, new)
    listed = "\n".join([f"+ {l}" for l in added] + [f"- {l}" for l in gone])
    if i == last:
        said = f"Changed:\n{listed}" if listed else "Nothing on the screen changed."
    else:
        said = (f"Back on an earlier screen, the one starting {seen[i][0] if seen[i] else '(empty)'}. "
                + (f"Changed since you saw it:\n{listed}" if listed else "Unchanged since you saw it."))
    return said + notes(v)


def views(s):
    return json.loads(phone_get(s, "/views"))


def resolve(target, v):
    """A label or "x,y" -> (x, y)."""
    t = str(target).strip()
    if m := re.fullmatch(r"\(?\s*(\d+)\s*,\s*(\d+)\s*\)?", t):
        return int(m[1]), int(m[2])
    t = t.strip('"').removeprefix("@")
    want = t.casefold()
    items = v["items"]
    for pick in (lambda i: i["label"].casefold() == want,
                 lambda i: want in i["label"].casefold()):
        found = [i for i in items if pick(i)]
        touchable = [i for i in found if i["kind"] != "text"]
        found = touchable or found
        if len(found) == 1:
            return found[0]["x"], found[0]["y"]
        if len(found) > 1:
            listed = "\n".join(f'{i["kind"]} "{i["label"][:80]}" @{i["x"]},{i["y"]}' for i in found[:8])
            raise Refused(f'"{t}" matches {len(found)} things; name one more exactly, or tap by '
                          f'"x,y":\n{listed}')
    raise NotOnScreen(f'Nothing on the screen is labelled "{t}". Call look to see what is.')


def swipe_action(direction, v, at=None):
    w, h = v["width"], v["height"]
    cx, cy = at or (w // 2, h // 2)
    dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[direction]
    reach = (h if dy else w) * 0.3
    x1, y1 = cx - dx * reach / 2, cy - dy * reach / 2
    clamp = lambda a, top: int(min(max(a, 5), top - 5))
    return {"t": "swipe", "x1": clamp(x1, w), "y1": clamp(y1, h),
            "x2": clamp(x1 + dx * reach, w), "y2": clamp(y1 + dy * reach, h), "ms": 300}


def run(s, todo):
    """Do a list of steps (the steps tool's shape), matching each tap against
    the screen as it is when its turn comes, and answer with what changed."""
    v, pending, acted = None, [], False

    def find(target):
        try:
            return resolve(target, v or {"items": []})
        except NotOnScreen as e:
            e.retryable = not acted          # safe to start over: nothing done yet
            raise

    for step in todo:
        kinds = [k for k in ("tap", "type", "key", "swipe", "back", "wait") if k in step]
        if len(kinds) != 1:
            raise Refused(f"A step needs exactly one of tap, type, key, swipe, back, wait: {step}")
        k = kinds[0]
        if k in ("tap", "swipe") and (k == "swipe" or not re.fullmatch(r"\(?\s*\d+\s*,\s*\d+\s*\)?",
                                                                          str(step[k]).strip())):
            if pending:
                v, acted = phone_act(s, pending), True
            else:
                v = v or views(s)
            pending = []
        if k == "tap":
            x, y = find(step["tap"])
            pending.append({"t": "tap", "x": x, "y": y})
        elif k == "type":
            pending.append({"t": "text", "s": str(step["type"])})
        elif k == "key":
            pending.append({"t": "key", "k": str(step["key"]).upper()})
        elif k == "back":
            pending.append({"t": "key", "k": "BACK"})
        elif k == "wait":
            pending.append({"t": "wait", "ms": step["wait"]})
        elif k == "swipe":
            if step["swipe"] not in ("up", "down", "left", "right"):
                raise Refused(f"swipe is up, down, left or right, not {step['swipe']!r}.")
            at = find(step["on"]) if step.get("on") else None
            pending.append(swipe_action(step["swipe"], v, at))
    v = phone_act(s, pending) if pending else views(s)
    s.seen = time.time()
    return text(changes(v, s))


def look(args, ctx):
    s = session(args, ctx, wait=100)
    v = views(s)
    # A phone is ready once its app answers, which can be a moment before
    # the app has put anything on the screen: give it a few seconds.
    for _ in range(10):
        if v["items"] or v.get("canvas"):
            break
        time.sleep(0.5)
        v = views(s)
    return text(screen(v, s))


def tap(args, ctx):
    return run(session(args, ctx, wait=30), [{"tap": args.get("target", "")}])


def type_(args, ctx):
    todo = ([{"tap": args["into"]}] if args.get("into") else []) + [{"type": args.get("text", "")}]
    if args.get("enter"):
        todo.append({"key": "ENTER"})
    return run(session(args, ctx, wait=30), todo)


def swipe(args, ctx):
    step = {"swipe": args.get("direction")}
    if args.get("on"):
        step["on"] = args["on"]
    return run(session(args, ctx, wait=30), [step])


def back(args, ctx):
    return run(session(args, ctx, wait=30), [{"back": True}])


def steps(args, ctx):
    todo = args.get("steps")
    if not isinstance(todo, list) or not todo or len(todo) > 50:
        raise Refused("steps: a list of 1 to 50 actions.")
    return run(session(args, ctx, wait=30), todo)


def width_class(w):
    """Android's window size class for a width in dp."""
    return ("compact" if w < 600 else "medium" if w < 840 else "expanded" if w < 1200
            else "large" if w < 1600 else "extra-large")


def resize(args, ctx):
    device = args.get("device")
    if device is not None:
        if str(device).lower() not in DEVICES:
            raise Refused(f"There's no device called {device}. Devices: {', '.join(DEVICES)}; "
                          "or give width and height in dp.")
        w, h = DEVICES[str(device).lower()]
    else:
        try:
            w, h = float(args["width"]), float(args["height"])
        except (KeyError, TypeError, ValueError):
            raise Refused("resize needs a device, or a width and a height in dp.")
        if not (0 < w < 1e5 and 0 < h < 1e5):
            raise Refused(f"No screen is {args['width']} x {args['height']} dp.")
    s = session(args, ctx, wait=30)
    v = phone_act(s, [{"t": "resize", "w": w, "h": h}])
    s.seen = time.time()
    dpi = v.get("dpi") or 160
    dw, dh = (int(px * 160 / dpi + 1e-6) for px in (v["width"], v["height"]))
    said = (f"The screen is {dw}x{dh} dp now ({v['width']}x{v['height']} pixels at {dpi} dpi), "
            f"{width_class(dw)} width.")
    if abs(dw - w) > 1 or abs(dh - h) > 1:
        said += f" That's as near as it goes to {w:g}x{h:g}."
    return text(f"{said}\n{screen(v, s)}")


def screenshot(args, ctx):
    png = phone_get(session(args, ctx, wait=30), "/screenshot")
    return {"content": [{"type": "image", "data": base64.b64encode(png).decode(),
                         "mimeType": "image/png"}], "isError": False}


def logcat(args, ctx):
    n = max(1, min(int(args.get("lines") or 80), 5000))
    level = str(args.get("level") or "V").upper()
    if level not in ("V", "D", "I", "W", "E"):
        raise Refused(f"No such level: {args.get('level')}. One of V, D, I, W, E.")
    app = 0 if args.get("include_apksim") else 1
    log = phone_get(session(args, ctx, wait=30), "/logcat",
                    f"&n={n}&level={level}&app={app}").decode(errors="replace")
    return text(log or "(the log is empty)")


def stop_phone(args, ctx):
    s = door.SESSIONS.get(str(args.get("phone") or ""))
    if not s or s.owner != ctx["owner"]:
        raise Refused(f"There's no phone {args.get('phone')} of yours.")
    s.end("the agent stopped it")
    return text(f"Phone {s.id} is stopping.")
