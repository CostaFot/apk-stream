"""Phones for other people's agents: an MCP endpoint on the front door.

An agent (Claude Code, say) adds the endpoint once:
    claude mcp add --transport http apk-stream https://<front door>/mcp \
        --header "Authorization: Bearer <key>"
and gets tools to start a phone, read its screen as a short list, tap, type,
swipe, go back, turn it, change the screen's size, switch dark mode, take a
screenshot, read the log and
stop it. A remote server can't read the agent's disk, so start_phone hands out
a one-time upload URL for `curl -T`. Every phone has a watch link, the same page a person gets, where
anyone with the link can watch the agent and take over.

The tools that work on a phone (look, tap, type and the rest) are in
phonetools.py, which needs only a phone's URL and token and also serves one
phone with no front door (mcp/phone_mcp.py). This file is what the front door
adds: start_phone and stop_phone, which phone a call means, keys, limits and
the heartbeat.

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

import hmac
import json
import os
import secrets
import threading
import time
from urllib.parse import unquote

import phonetools
from phonetools import NotOnScreen, Refused, text

door = None                     # the frontdoor module, set by it at import

KEYS = dict(p.split("=", 1) for p in os.environ.get("AGENT_KEYS", "").split(",") if "=" in p)
IDLE = int(os.environ.get("AGENT_IDLE_SECONDS", "300"))
UPLOAD_MINUTES = 15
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


def with_phone(tool):
    """A tool of phonetools, with the phone it means as its first argument."""
    schema = tool["inputSchema"]
    return {**tool, "inputSchema": {**schema, "properties": {"phone": PHONE, **schema["properties"]},
                                    "required": ["phone"] + schema.get("required", [])}}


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
    *map(with_phone, phonetools.TOOLS),
    {"name": "stop_phone",
     "description": "Stop the phone. Its app and everything in it are deleted.",
     "inputSchema": {"type": "object", "properties": {"phone": PHONE}, "required": ["phone"]}},
]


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
    return phonetools.rpc(msg, TOOLS, lambda name, args: call(name, args, ctx), ABOUT)


def call(name, args, ctx):
    tool = {"start_phone": start_phone, "stop_phone": stop_phone}.get(name)
    if not tool and name in phonetools.CALLS:
        tool = on_phone(phonetools.CALLS[name])
    if not tool:
        return text(f"There's no tool called {name}.", error=True)
    return phonetools.said(lambda: one_at_a_time(tool, args, ctx))


def on_phone(tool):
    """A tool of phonetools, on the phone the call names. Nobody's page polls
    an agent's phone: each call is its heartbeat, when it ends as when it
    starts (session()), since a long one may outlast the idle time."""
    def run(args, ctx):
        s = session(args, ctx, wait=100 if tool is phonetools.look else 30)
        if getattr(s, "agent_phone", None) is None or s.agent_phone.url != s.phone.url:
            s.agent_phone = phonetools.Phone(s.phone.url, s.phone.token)
        try:
            return tool(s.agent_phone, args)
        finally:
            s.seen = time.time()
    return run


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
    apk = handler._take(size)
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


# --- the front door's own tools ---------------------------------------------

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


def stop_phone(args, ctx):
    s = door.SESSIONS.get(str(args.get("phone") or ""))
    if not s or s.owner != ctx["owner"]:
        raise Refused(f"There's no phone {args.get('phone')} of yours.")
    s.end("the agent stopped it")
    return text(f"Phone {s.id} is stopping.")
