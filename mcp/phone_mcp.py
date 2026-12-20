#!/usr/bin/env python3
"""An MCP server for one phone, with no front door: an agent's tools (look,
tap, type, swipe, back, steps, resize, rotate, dark, screenshot, logcat) for a
phone that is already running somewhere, such as the session image on a CI
runner or this machine.

    PHONE_URL=http://127.0.0.1:8080 PHONE_TOKEN=local python3 mcp/phone_mcp.py

PHONE_URL is the phone's server.py (default http://127.0.0.1:8080) and
PHONE_TOKEN its STREAM_TOKEN. PHONE_WAIT (120) is how many seconds look gives
a phone that doesn't answer yet, so an agent can start while the phone boots.
PHONE_MINUTES, when set, is how long the agent has: every answer then ends
with the time used since its first call ("[2:05 of 8:00 used]"), because an
agent has no clock and otherwise stops early or runs over (qa/test.sh sets
it).

For Claude Code, as a file for --mcp-config:
    {"mcpServers": {"phone": {"command": "python3", "args": ["mcp/phone_mcp.py"],
                              "env": {"PHONE_URL": "...", "PHONE_TOKEN": "..."}}}}

Speaks MCP over stdio, one JSON-RPC message per line, with the standard
library. The tools are phonetools.py's, the same ones the front door serves
at /mcp (there with start_phone, stop_phone and a `phone` argument).
"""

import json
import os
import sys
import time

import phonetools

ABOUT = ("One Android phone with an app running on it (Android 17, x86_64, no Play Services): "
         "read its screen as text, tap, type and swipe, turn it, make it a tablet or a foldable, "
         "switch dark mode, take a screenshot and read the app's log. Start with look. To do "
         "several things in a row, use steps.")

phone = phonetools.Phone(os.environ.get("PHONE_URL", "http://127.0.0.1:8080"),
                         os.environ.get("PHONE_TOKEN", ""),
                         wait=float(os.environ.get("PHONE_WAIT", "120")))


MINUTES = float(os.environ.get("PHONE_MINUTES") or 0)
started = None


def clock():
    """The time used since the first call, as a line for the end of an answer."""
    global started
    started = started or time.monotonic()
    used, limit = time.monotonic() - started, MINUTES * 60
    said = f"{int(used // 60)}:{int(used % 60):02d} of {int(limit // 60)}:{int(limit % 60):02d} used"
    if used >= limit:
        said += ": time is up, write your report now"
    elif limit - used <= 60:
        said += ": finish what you're doing and write your report"
    return f"[{said}]"


def call(name, args):
    tool = phonetools.CALLS.get(name)
    if not tool:
        return phonetools.text(f"There's no tool called {name}.", error=True)
    answer = phonetools.said(lambda: tool(phone, args))
    if MINUTES:
        answer["content"].append({"type": "text", "text": clock()})
    return answer


def answer(msg):
    return phonetools.rpc(msg, phonetools.TOOLS, call, ABOUT, name="apk-stream-phone")


for line in sys.stdin:
    if not line.strip():
        continue
    try:
        msg = json.loads(line)
    except ValueError:
        out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Not JSON."}}
    else:
        if isinstance(msg, list):
            out = [r for r in map(answer, msg) if r is not None] or None
        else:
            out = answer(msg)
    if out is not None:
        print(json.dumps(out), flush=True)
