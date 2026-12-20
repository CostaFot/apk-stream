"""An agent's tools for one phone: read its screen as a short list, tap, type,
swipe, go back, turn it, change its size, switch dark mode, take a screenshot
and read the log. They need only the phone's URL and token (its server.py's
/views, /act, /screenshot and /logcat), so they work for a phone anywhere.

Two things serve them as MCP tools: the front door's /mcp (agent.py), which
adds start_phone and stop_phone and a `phone` argument to each, and
mcp/phone_mcp.py, for one phone with no front door. This file lives in
frontdoor/ because the front door's image is built from this folder alone;
mcp/phonetools.py is a link to it.

The tool names and their arguments (TOOLS) are a contract: other people's
agents and prompts depend on them. Add to them; don't rename or remove.

The screen is one line per thing to read or touch, with its centre in display
pixels. After the first look an action answers with only what changed, which
keeps an agent's context small.
"""

import base64
import json
import re
import time
import urllib.error
import urllib.request

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SEEN = 8                        # screens remembered per phone, to diff against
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

# Without the `phone` argument: one phone needs none, and the front door adds it.
TOOLS = [
    {"name": "look",
     "description": "What's on the phone's screen, one line per thing to read or touch: its kind "
                    "(button, field, check, text), its label and its centre as @x,y. Waits for the "
                    "phone to finish starting. A screen that draws its own pixels (a game) has "
                    "nothing to list: use screenshot.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "tap",
     "description": "Tap something on the screen. Answers with what changed.",
     "inputSchema": {"type": "object", "properties": {"target": {
         "type": "string", "description": TARGET}}, "required": ["target"]}},
    {"name": "type",
     "description": "Type text, into the focused field or the one named by into, optionally "
                    "pressing Enter after it. Answers with what changed.",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string"},
         "into": {"type": "string", "description": "A field to tap first. " + TARGET},
         "enter": {"type": "boolean", "description": "Press Enter after the text."}},
         "required": ["text"]}},
    {"name": "swipe",
     "description": "Swipe across the screen, or across the thing named by on. The direction is "
                    "the finger's: up scrolls a list down. Answers with what changed.",
     "inputSchema": {"type": "object", "properties": {
         "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
         "on": {"type": "string", "description": "Where to swipe. " + TARGET}},
         "required": ["direction"]}},
    {"name": "back",
     "description": "Press Back. Answers with what changed.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "steps",
     "description": "Do several actions in order in one call (a form: tap a field, type, tap the "
                    "next, type, tap Submit), then answer with what changed. Each tap is matched "
                    "against the screen as it is when its turn comes.",
     "inputSchema": {"type": "object", "properties": {
         "steps": {"type": "array", "items": STEP, "maxItems": 50}},
         "required": ["steps"]}},
    {"name": "resize",
     "description": "Change the screen's size, for the layouts of other devices: a device, or "
                    "any width and height in dp (240 to 1280 a side, no more area than the "
                    "tablet). The density stays the same, so it's a bigger or smaller screen, not "
                    "a different phone. The app goes through a configuration change, as on a "
                    "foldable, and the size stays until the next resize. Answers with the whole "
                    "new screen.",
     "inputSchema": {"type": "object", "properties": {
         "device": {"type": "string", "enum": list(DEVICES),
                    "description": ", ".join(f"{k}: {w}x{h} dp" for k, (w, h) in DEVICES.items())
                                   + ". The phone starts as phone."},
         "width": {"type": "number", "description": "In dp, instead of device."},
         "height": {"type": "number", "description": "In dp, instead of device."}}}},
    {"name": "rotate",
     "description": "Turn the phone: portrait to landscape, or back. The app goes through a "
                    "configuration change, as when a phone is turned. An app that asked for one "
                    "orientation itself holds it, and the phone says so. Answers with the whole "
                    "new screen.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dark",
     "description": "Switch the system's dark mode on or off, for an app's dark theme. The app "
                    "goes through a configuration change. Answers with what changed; colours "
                    "don't show in look, so take a screenshot to see them.",
     "inputSchema": {"type": "object", "properties": {
         "on": {"type": "boolean", "description": "true for dark, false for light."}},
         "required": ["on"]}},
    {"name": "screenshot",
     "description": "A picture of the screen, at its size in pixels (look's first line says it). "
                    "Costs far more context than look, more the bigger the screen; use it for "
                    "screens look can't read, or to check how something looks.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "logcat",
     "description": "The end of the app's log, oldest first, for crashes and errors. It goes back "
                    "across restarts: a crash's stack trace is still there once the app has started "
                    "again, and a ----- line marks each time it ended. D and V lines only from the "
                    "app as it runs now.",
     "inputSchema": {"type": "object", "properties": {
         "lines": {"type": "integer", "description": "How many (default 80)."},
         "level": {"type": "string", "enum": ["V", "D", "I", "W", "E"],
                   "description": "The lowest level to include (default V, all of them)."},
         "include_apksim": {"type": "boolean",
                            "description": "Include the lines of apksim, the Android runtime "
                                           "around the app (default false; there are many)."}}}},
]


class Refused(Exception):
    """A tool call that can't be done; the message goes back to the agent."""


class NotOnScreen(Refused):
    """A tap's label isn't on the screen. retryable: nothing was done yet."""
    retryable = False


class Phone:
    """One phone's server.py, and the screens its agent has seen. `wait`: how
    long look gives a phone that doesn't answer yet (one that's starting)."""

    def __init__(self, url, token="", wait=0):
        self.url, self.token, self.wait = url.rstrip("/"), token, wait
        self.seen = []

    def _send(self, req, timeout):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                why = json.loads(e.read())["error"]
            except (ValueError, KeyError):
                why = f"HTTP {e.code}"
            raise Refused(f"The phone couldn't do it: {why}")

    def get(self, path, query="", timeout=30):
        return self._send(f"{self.url}{path}?t={self.token}{query}", timeout)

    def act(self, actions):
        req = urllib.request.Request(f"{self.url}/act?t={self.token}",
                                     data=json.dumps({"actions": actions}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        return json.loads(self._send(req, 90))

    def views(self):
        return json.loads(self.get("/views"))


def text(s, error=False):
    return {"content": [{"type": "text", "text": s}], "isError": error}


# --- the screen as lines -----------------------------------------------------

def lines(v):
    out = []
    for i in v["items"]:
        label = " ".join(i["label"].split())
        if len(label) > 120:
            label = label[:117] + "…"
        mark = (" [x]" if i["checked"] else " [ ]") if "checked" in i else ""
        out.append(f'{i["kind"]} "{label}"{mark} @{i["x"]},{i["y"]}')
    return out


def remember(p, ls):
    p.seen = (p.seen + [ls])[-SEEN:]


def screen(v, p, title="On the screen"):
    """The whole screen, and remember it for the next diff."""
    ls = lines(v)
    remember(p, ls)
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


def changes(v, p):
    """What changed since the agent saw the screen: against the last screen,
    or an earlier one it came back to (Back), whichever is closer; the whole
    screen when most of it is new."""
    new, seen = lines(v), p.seen
    if not seen:
        return screen(v, p)

    def diff(old):
        o, n = set(old), set(new)
        return [l for l in old if l not in n], [l for l in new if l not in o]

    last = len(seen) - 1
    i = min(range(len(seen)), key=lambda i: (len(sum(diff(seen[i]), [])), last - i))
    gone, added = diff(seen[i])
    if len(gone) + len(added) >= max(len(new), 4):
        return screen(v, p, "A new screen")
    remember(p, new)
    listed = "\n".join([f"+ {l}" for l in added] + [f"- {l}" for l in gone])
    if i == last:
        said = f"Changed:\n{listed}" if listed else "Nothing on the screen changed."
    else:
        said = (f"Back on an earlier screen, the one starting {seen[i][0] if seen[i] else '(empty)'}. "
                + (f"Changed since you saw it:\n{listed}" if listed else "Unchanged since you saw it."))
    return said + notes(v)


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


def run(p, todo):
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
                v, acted = p.act(pending), True
            else:
                v = v or p.views()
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
    v = p.act(pending) if pending else p.views()
    return text(changes(v, p))


# --- the tools: each takes the phone and the call's arguments ----------------

def look(p, args):
    # A phone that's starting doesn't answer yet (p.wait), and once its app
    # answers that can be a moment before the app has put anything on the
    # screen: give it a few seconds.
    until = time.time() + p.wait
    while True:
        try:
            v = p.views()
            break
        except (Refused, urllib.error.URLError, OSError) as e:
            if time.time() >= until:
                if isinstance(e, Refused):
                    raise
                raise Refused(f"The phone at {p.url} doesn't answer: {getattr(e, 'reason', e)}")
            time.sleep(0.5)
    for _ in range(10):
        if v["items"] or v.get("canvas"):
            break
        time.sleep(0.5)
        v = p.views()
    return text(screen(v, p))


def tap(p, args):
    return run(p, [{"tap": args.get("target", "")}])


def type_(p, args):
    todo = ([{"tap": args["into"]}] if args.get("into") else []) + [{"type": args.get("text", "")}]
    if args.get("enter"):
        todo.append({"key": "ENTER"})
    return run(p, todo)


def swipe(p, args):
    step = {"swipe": args.get("direction")}
    if args.get("on"):
        step["on"] = args["on"]
    return run(p, [step])


def back(p, args):
    return run(p, [{"back": True}])


def steps(p, args):
    todo = args.get("steps")
    if not isinstance(todo, list) or not todo or len(todo) > 50:
        raise Refused("steps: a list of 1 to 50 actions.")
    return run(p, todo)


def width_class(w):
    """Android's window size class for a width in dp."""
    return ("compact" if w < 600 else "medium" if w < 840 else "expanded" if w < 1200
            else "large" if w < 1600 else "extra-large")


def size_said(v):
    dpi = v.get("dpi") or 160
    dw, dh = (int(px * 160 / dpi + 1e-6) for px in (v["width"], v["height"]))
    return dw, dh, (f"The screen is {dw}x{dh} dp now ({v['width']}x{v['height']} pixels at {dpi} "
                    f"dpi), {width_class(dw)} width.")


def resize(p, args):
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
    v = p.act([{"t": "resize", "w": w, "h": h}])
    dw, dh, said = size_said(v)
    if abs(dw - w) > 1 or abs(dh - h) > 1:
        said += f" That's as near as it goes to {w:g}x{h:g}."
    return text(f"{said}\n{screen(v, p)}")


def rotate(p, args):
    v = p.act([{"t": "rotate"}])
    return text(f"{size_said(v)[2]}\n{screen(v, p)}")


def dark(p, args):
    if not isinstance(args.get("on"), bool):
        raise Refused("dark needs on: true or false.")
    v = p.act([{"t": "night", "on": args["on"]}])
    return text(f"Dark mode is {'on' if args['on'] else 'off'}. {changes(v, p)}")


def screenshot(p, args):
    png = p.get("/screenshot")
    return {"content": [{"type": "image", "data": base64.b64encode(png).decode(),
                         "mimeType": "image/png"}], "isError": False}


def logcat(p, args):
    n = max(1, min(int(args.get("lines") or 80), 5000))
    level = str(args.get("level") or "V").upper()
    if level not in ("V", "D", "I", "W", "E"):
        raise Refused(f"No such level: {args.get('level')}. One of V, D, I, W, E.")
    app = 0 if args.get("include_apksim") else 1
    log = p.get("/logcat", f"&n={n}&level={level}&app={app}").decode(errors="replace")
    return text(log or "(the log is empty)")


CALLS = {"look": look, "tap": tap, "type": type_, "swipe": swipe, "back": back, "steps": steps,
         "resize": resize, "rotate": rotate, "dark": dark, "screenshot": screenshot,
         "logcat": logcat}


# --- MCP: JSON-RPC 2.0, whatever carries it -----------------------------------

def said(do):
    """A tool's answer, with what went wrong as the agent's answer too."""
    try:
        return do()
    except Refused as e:
        return text(str(e), error=True)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return text(f"The phone didn't answer: {e}", error=True)


def rpc(msg, tools, call, about, name="apk-stream"):
    """A JSON-RPC response, or None for a notification. call(name, args) runs
    a tool and answers with its result."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Bad request."}}
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None                          # notifications/initialized and the like
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": name, "version": "0.1"},
                  "instructions": about}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": tools}
    elif method == "tools/call":
        result = call(params.get("name"), params.get("arguments") or {})
    else:
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"No method {method}."}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}
