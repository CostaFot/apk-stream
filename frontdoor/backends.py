"""Where a player's phone runs.

Everything goes through one call, `backend.start(path, token, step, started,
online=...)`, which returns a Phone (its stream URL and a way to stop it). `path` is an APK,
or a folder holding a split APK set with its base named base.apk; the session
image takes the first as /app/app.apk and the second as /app/parts. `started(phone)`
is called as soon as there is something to stop, so a session ended while it
is still starting stops what was made. `online`: whether the app may reach
the internet (on Railway; a podman phone here always can). Picking a backend is
picking where sessions live: a container on this machine (Podman) or a
Railway sandbox per player (Railway).
"""

import json
import os
import re
import subprocess
import threading
import time
import urllib.request

# server.py's /display answers once the app's control socket does, which is
# the first moment the phone can take input.
READY_TIMEOUT = 120


NO_DEVICE = "Couldn't get a device. Try again in a minute."


class StartFailed(Exception):
    pass


class Phone:
    def __init__(self, url, token, stop, where):
        self.url, self.token, self._stop, self.where = url, token, stop, where
        self.stopped = False
        self._lock = threading.Lock()

    @property
    def player(self):
        return f"{self.url}/?t={self.token}"

    def stop(self):
        with self._lock:
            if self.stopped:
                return
            self.stopped = True
        self._stop()


def _wait_ready(url, token, deadline, log_tail):
    checked = time.time()
    while time.time() < deadline:
        try:
            # /display blocks until the app answers, so keep each try short.
            with urllib.request.urlopen(f"{url}/display?t={token}", timeout=3) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
        # start.sh says "apk-stream: ..." when the app can't start at all.
        if time.time() - checked > 3:
            checked = time.time()
            if m := re.findall(r"^apk-stream: (.+)$", log_tail(), re.M):
                raise StartFailed(m[-1])
    raise StartFailed(_why_not_ready(log_tail()))


def _why_not_ready(log):
    exits = re.findall(r"app exited with (\d+)", log)
    if exits:
        return f"The app kept crashing before it showed anything (exit code {exits[-1]})."
    return "The app showed nothing for two minutes, so I gave up on it."


class Podman:
    """A container per phone on this machine, from the session image."""

    name = "podman"

    def __init__(self, image="localhost/apk-stream-session"):
        self.image = image
        self.where = "podman on this machine"

    def _run(self, *args, timeout=60):
        r = subprocess.run(["podman", *args], capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            raise StartFailed(f"podman {args[0]} failed: {r.stderr.strip()[-300:]}")
        return r.stdout.strip()

    def start(self, path, token, step, started, preinstalled=None, online=True):
        step("boot", "a container from " + self.image)
        into = "/app/parts" if os.path.isdir(path) else "/app/app.apk"
        cid = self._run("run", "-d", "--rm", "-p", "127.0.0.1::8080",
                        "-e", f"STREAM_TOKEN={token}",
                        "-v", f"{os.path.abspath(path)}:{into}:ro", self.image)
        # -t 0: server.py is PID 1 and ignores SIGTERM; nothing in it to save.
        phone = Phone(None, token, lambda: self._run("rm", "-f", "-t", "0", cid), self.where)
        started(phone)
        try:
            port = self._run("port", cid, "8080").splitlines()[0].rsplit(":", 1)[1]
            phone.url = f"http://127.0.0.1:{port}"
            step("start", "waiting for the app's first frame")
            _wait_ready(phone.url, token, time.time() + READY_TIMEOUT,
                        lambda: subprocess.run(["podman", "logs", "--tail", "40", cid],
                                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               text=True).stdout)
            return phone
        except BaseException:
            phone.stop()
            raise


class Railway:
    """A Railway sandbox per phone, booted from the checkpoint that
    spike/railway/setup.sh makes. Drives the Railway CLI, logged in here."""

    name = "railway"

    def __init__(self, project, environment="production", checkpoint="apk-stream-session",
                 idle_minutes=15):
        self.project, self.environment = project, environment
        self.checkpoint, self.idle_minutes = checkpoint, idle_minutes
        self.where = "a Railway sandbox"

    def _cli(self, *args, stdin=subprocess.DEVNULL, timeout=120, check=True):
        # Project and environment go before any `--`, past which everything
        # is the command run in the sandbox. exec forwards stdin until it
        # closes, so it gets an empty one unless a file is meant to go in.
        cmd = ["railway", *args[:2], "-p", self.project, "-e", self.environment, *args[2:]]
        try:
            r = subprocess.run(cmd, stdin=stdin, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            print(f"railway {' '.join(args[:2])} took longer than {timeout} s", flush=True)
            raise StartFailed(NO_DEVICE)
        out = r.stdout.decode(errors="replace")
        err = "\n".join(l for l in r.stderr.decode(errors="replace").splitlines()
                        if not l.startswith("Warning: Railway"))
        if check and r.returncode != 0:
            print(f"railway {' '.join(args[:2])} failed: {(err or out).strip()[-300:]}", flush=True)
            raise StartFailed(NO_DEVICE)
        return r.returncode, out

    def _exec(self, sid, command, **kw):
        return self._cli("sandbox", "exec", "--id", sid, "--", command, **kw)

    def _copy_in(self, sid, path, step):
        # APKs store native libraries uncompressed, so gzip about halves
        # what has to cross the network.
        if os.path.isdir(path):
            size = sum(os.path.getsize(os.path.join(path, f)) for f in os.listdir(path))
            step("copy", f"{size / 1e6:.1f} MB of split APKs into the sandbox, gzipped")
            cmd = ["tar", "-C", path, "-I", "gzip -1", "-cf", "-", "."]
            into = "rm -rf /app/parts && mkdir /app/parts && tar xzf - -C /app/parts"
        else:
            step("copy", f"{os.path.getsize(path) / 1e6:.1f} MB into the sandbox, gzipped")
            cmd = ["gzip", "-1", "-c", path]
            into = "rm -rf /app/parts; gunzip > /app/app.apk"
        gz = subprocess.Popen(cmd, stdout=subprocess.PIPE)
        try:
            self._exec(sid, into, stdin=gz.stdout, timeout=600)
        finally:
            gz.stdout.close()
            gz.wait()

    def _url(self, sid, deadline):
        while time.time() < deadline:
            _, out = self._cli("sandbox", "list", "--json", check=False)
            try:
                for box in json.loads(out or "[]"):
                    if box.get("id") == sid:
                        for d in box.get("domains") or []:
                            if d.get("port") == 8080 and d.get("domain"):
                                return "https://" + d["domain"]
            except json.JSONDecodeError:
                pass
            time.sleep(1)
        raise StartFailed("The device never came online. Try again in a minute.")

    def start(self, path, token, step, started, preinstalled=None, online=False):
        """preinstalled: a split set already in the checkpoint, at
        /app/samples/<preinstalled>, to run instead of copying `path` in.
        online: let the app reach the internet (session/limits.sh)."""
        step("boot", f"a sandbox from checkpoint {self.checkpoint}")
        _, out = self._cli("sandbox", "create", "--checkpoint", self.checkpoint,
                           "--private-network", "--domain", "8080",
                           "--idle-timeout-minutes", str(self.idle_minutes), "--json")
        sid = json.loads(out)["id"]
        phone = Phone(None, token, lambda: self._cli("sandbox", "destroy", "--id", sid, check=False),
                      f"{self.where} ({sid[:8]})")
        started(phone)
        try:
            deadline = time.time() + 90
            while self._exec(sid, "true", check=False, timeout=30)[0] != 0:
                if time.time() > deadline:
                    raise StartFailed("The device took too long to start. Try again in a minute.")
                time.sleep(0.5)
            # The checkpoint's disk comes up cold, and a cold apksim pack makes
            # the app start in ~7 s instead of ~2 s. Read it in while the APK
            # travels.
            warm = "/root/.android/cli/packs"
            if preinstalled:
                warm += f" /app/samples/{preinstalled}"
            self._cli("sandbox", "exec", "--id", sid, "--detach", "--",
                      f"find {warm} -type f -print0 | xargs -0 cat > /dev/null",
                      check=False, timeout=30)
            if preinstalled:
                step("copy", f"nothing: the checkpoint has {preinstalled}")
                rc, _ = self._exec(sid, f"test -f /app/samples/{preinstalled}/base.apk && "
                                        f"ln -sfn /app/samples/{preinstalled} /app/parts",
                                   check=False, timeout=30)
                if rc != 0:
                    raise StartFailed(f"The checkpoint has no /app/samples/{preinstalled}: "
                                      "run spike/railway/setup.sh again.")
            else:
                self._copy_in(sid, path, step)
            step("start", "waiting for the app's first frame")
            # limits.sh caps what the app may cost (CPU, memory, what it sends),
            # cuts its network unless online, and makes the user it runs as;
            # without it nothing starts.
            # Only start.sh goes in the background: a backgrounded list would
            # keep exec's output open, and exec would never return.
            self._exec(sid, (
                f"cd /app; APP_ONLINE={int(online)} bash /app/limits.sh || exit 1; "
                "export PATH=/root/.local/bin:$PATH ANDROID_CLI_APKSIM=1 APP_USER=phone "
                "LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe PORT=8080 FPS=30 APP_EXTRAS= "
                f"STREAM_TOKEN={token}; "
                "setsid nohup bash /app/start.sh > /tmp/session.log 2>&1 < /dev/null &"), timeout=60)
            phone.url = self._url(sid, time.time() + 60)
            _wait_ready(phone.url, token, time.time() + READY_TIMEOUT,
                        lambda: self._exec(sid, "tail -40 /tmp/session.log", check=False)[1])
            return phone
        except BaseException:
            phone.stop()
            raise
