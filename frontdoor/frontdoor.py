"""The front door: take an APK, start a phone for it, hand the browser the stream.

Run from the repo root:
    python3 frontdoor/frontdoor.py                      # phones in podman here
    BACKEND=railway RAILWAY_PROJECT=<id> python3 frontdoor/frontdoor.py

Environment: HOST (127.0.0.1), PORT (8000), BACKEND (podman | railway),
RAILWAY_PROJECT (or Railway's own RAILWAY_PROJECT_ID), RAILWAY_ENVIRONMENT
(or RAILWAY_ENVIRONMENT_ID, else production), CHECKPOINT
(apk-stream-session), IDLE_SECONDS (90: a phone nobody's page has asked
about for this long is stopped), MAX_MINUTES (10 per phone), MAX_PHONES (5 at
once), DAILY_PHONE_HOURS (4: phone time shared by everyone per UTC day; 0 for
no budget), IP_PHONES (1) and IP_MINUTES (30 a day): what one address may run
without the password, USAGE_FILE, FRONTDOOR_PASSWORD, SWEEP_ON_START, and for
agents AGENT_KEYS and AGENT_IDLE_SECONDS (agent.py).

The budget is what keeps the Railway bill bounded: Railway's spend limits are
per workspace, and its hard limit takes every project offline. Phone time
counts from a phone being asked for until it stops. Once the day's time is
used, no phone starts and the running ones are stopped. The day's counts, the
total and each address's, go to USAGE_FILE every few seconds (by default
usage.json on the service's volume, RAILWAY_VOLUME_MOUNT_PATH), so a redeploy
carries them over. With neither, they're kept in memory and a restart starts
the day again.

An upload is one APK, or a split APK set (.apks, .apkm, .xapk: a zip of a base
APK and its config splits, the way the Play Store installs apps). From a set
it keeps the base, the x86_64 split and the density split closest to the
phone's, and the phone installs them together. The page also offers
the apps in samples/ (SAMPLES below) to run without an upload.

Anyone may start a sample, on a phone whose app gets no internet
(session/limits.sh). An app of one's own needs FRONTDOOR_PASSWORD (or an
agent key): an upload is anybody's code and anybody's zip file, and nearly
every way to abuse a phone goes through its network. The password is for
people Costa trusts: with it the upload is taken, the app gets internet, and
the phone doesn't count against the per-address limits. Without it an upload
is refused before its body is read. On localhost with no password set, anyone
uploads and every phone is online; a server with no password set takes no
uploads at all.
A POST or PUT that a browser sends for another site's page is refused
(Handler._foreign()), so no page elsewhere can start phones from its visitors'
addresses, or reach a front door running on localhost. A connection that goes
quiet for TIMEOUT seconds is dropped.

SWEEP_ON_START=1 destroys every sandbox in the environment at start-up, for
the ones a crash left running: set it only where nothing else makes them.

Agents get phones too, through an MCP endpoint at /mcp (agent.py).
"""

import hmac
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import agent
import backends

HERE = Path(__file__).parent
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
IDLE = int(os.environ.get("IDLE_SECONDS", "90"))
MAX_AGE = int(os.environ.get("MAX_MINUTES", "10")) * 60
MAX_UPLOAD = 512 * 1024 * 1024
TIMEOUT = 30                           # seconds a connection may say nothing
MAX_PHONES = int(os.environ.get("MAX_PHONES", "5"))
BUDGET = float(os.environ.get("DAILY_PHONE_HOURS", "4")) * 3600
IP_PHONES = int(os.environ.get("IP_PHONES", "1"))
IP_LIMIT = float(os.environ.get("IP_MINUTES", "30")) * 60
PASSWORD = os.environ.get("FRONTDOOR_PASSWORD", "")
USAGE_FILE = os.environ.get("USAGE_FILE") or (
    os.path.join(os.environ["RAILWAY_VOLUME_MOUNT_PATH"], "usage.json")
    if os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") else "")
LOCAL = HOST in ("127.0.0.1", "localhost", "::1")
# Whether a phone's app reaches the internet, and with it who may upload an
# app of their own: always (here, with no password), with the password, or
# never (a server with no password).
INTERNET = "password" if PASSWORD else ("always" if LOCAL else "never")
NO_UPLOAD = {"password": (401, "Your own APK needs the password. The samples run without it."),
             "never": (403, "Uploads are off here. Try a sample.")}
FAILS: dict[str, list[float]] = {}     # wrong passwords per address, last 10 minutes

# Ready-to-run apps, so a visitor doesn't need one of their own. An entry is
# an APK in samples/ ("file"), or a split set's folder ("parts"), which on
# Railway is read from /app/samples/<parts> in the checkpoint. Not a Phone is
# ours (sample/, which builds both: sample/build.sh). A hidden one isn't on the
# page but starts by its ID (X-Sample, try.sh --sample): the split set is there
# to test the split install with, not for visitors.
SAMPLES: dict[str, dict] = {
    "notaphone": {
        "name": "Not a Phone", "file": "notaphone.apk",
        "about": "Just a simple test app to play around. Have fun.",
        "package": "dev.apkstream.notaphone", "version": "1.0",
    },
    "notaphone-split": {
        "name": "Not a Phone, split", "parts": "notaphone",
        "about": "The same app as the Play Store installs it: a base APK and its splits.",
        "package": "dev.apkstream.notaphone", "version": "1.0", "hidden": True,
    },
}

if os.environ.get("BACKEND", "podman") == "railway":
    BACKEND = backends.Railway(
        os.environ.get("RAILWAY_PROJECT") or os.environ["RAILWAY_PROJECT_ID"],
        os.environ.get("RAILWAY_ENVIRONMENT_ID") or os.environ.get("RAILWAY_ENVIRONMENT", "production"),
        os.environ.get("CHECKPOINT", "apk-stream-session"))
else:
    BACKEND = backends.Podman()


def _sample_path(v):
    return HERE / "samples" / (v.get("file") or v["parts"])


# A sample runs if its files are here, or for a split set on Railway, in the
# checkpoint.
SAMPLES = {k: v for k, v in SAMPLES.items()
           if _sample_path(v).exists() or ("parts" in v and BACKEND.name == "railway")}
for v in SAMPLES.values():
    path = _sample_path(v)
    if path.is_file():
        v["size"] = path.stat().st_size
    elif path.is_dir():
        v["size"] = sum(f.stat().st_size for f in path.glob("*.apk"))


class Rejected(Exception):
    pass


def native_abis(path):
    with zipfile.ZipFile(path) as z:
        return {n.split("/")[1] for n in z.namelist()
                if n.startswith("lib/") and n.endswith(".so") and n.count("/") >= 2}


def x86_64_or_refuse(abis, filename, hint="add x86_64 to abiFilters, or upload a universal APK."):
    if abis and "x86_64" not in abis:
        raise Rejected(f"{filename} only has native code for {', '.join(sorted(abis))}, "
                       f"and devices here are x86_64. It needs an x86_64 build: {hint}")


def analyze(path):
    """Package and version from the Android CLI, where it's installed."""
    if shutil.which("android"):
        try:
            out = subprocess.run(["android", "--no-metrics", "analyze", "--analysis=basic",
                                  "--format=json", path], capture_output=True, text=True,
                                 timeout=30).stdout
            app = json.loads(out)["results"][0]["basic"]["appInfo"]
            return app.get("packageName"), app.get("versionName")
        except Exception:
            pass
    return None, None


def check_upload(path, filename):
    """What can be told before starting anything: is it an APK or a split APK
    set, and does apksim on x86_64 Linux have native code to run. Returns the
    app's path (the APK, or a folder holding the set) and what was found."""
    try:
        names = zipfile.ZipFile(path).namelist()
    except zipfile.BadZipFile:
        raise Rejected(f"{filename} isn't an APK.")
    if "AndroidManifest.xml" in names:
        abis = native_abis(path)
        x86_64_or_refuse(abis, filename)
        package, version = analyze(path)
        return path, {"file": filename, "size": os.path.getsize(path), "abis": sorted(abis),
                      "package": package, "version": version}
    if "BundleConfig.pb" in names:
        raise Rejected(f"{filename} is an app bundle (.aab), which only the Play Store can install. "
                       "Upload an APK, or the .apks bundletool makes from it.")
    if "universal.apk" in names:             # bundletool build-apks --mode=universal
        with zipfile.ZipFile(path) as z, open(path + ".apk", "wb") as out:
            shutil.copyfileobj(z.open("universal.apk"), out)
        os.replace(path + ".apk", path)
        return check_upload(path, filename)
    if any(n.endswith(".apk") for n in names):
        return unpack_set(path, filename)
    raise Rejected(f"{filename} isn't an APK, and there are no APKs inside it.")


# Config splits, as Android names them (split_config.x86_64.apk in an .apkm,
# config.x86_64.apk in an .xapk, feature.config.x86_64.apk for a feature's) or
# as bundletool does (splits/base-x86_64.apk, beside splits/base-master.apk).
CONFIG_SPLIT = re.compile(r"(?:split_)?(?:(?P<group>.+)\.)?config\.(?P<q>[^.]+)")
BUNDLETOOL_SPLIT = re.compile(r"splits/(?P<group>[^/]+)-(?P<q>[^-/]+)")
ABIS = {"armeabi", "armeabi_v7a", "arm64_v8a", "x86", "x86_64", "mips", "mips64", "riscv64"}
DPIS = {"ldpi": 120, "mdpi": 160, "tvdpi": 213, "hdpi": 240, "xhdpi": 320, "xxhdpi": 480,
        "xxxhdpi": 640}
PHONE_DPI = 210                              # session/profile.json
PHONE_SDK = 37                               # its apiLevel


def _protobuf(b):
    """(field number, value) of each field in a protobuf message: enough of
    the wire format to read bundletool's toc.pb with the standard library."""
    i = 0
    while i < len(b):
        key, i = _varint(b, i)
        kind = key & 7
        if kind == 0:
            v, i = _varint(b, i)
        elif kind == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif kind in (1, 5):
            v, i = b[i:i + (8 if kind == 1 else 4)], i + (8 if kind == 1 else 4)
        else:
            raise ValueError(f"wire type {kind}")
        yield key >> 3, v


def _varint(b, i):
    n = shift = 0
    while True:
        c = b[i]
        i += 1
        n |= (c & 0x7f) << shift
        shift += 7
        if c < 0x80:
            return n, i


def bundletool_variant(z):
    """For an .apks from bundletool: the APKs of the variant this phone gets,
    and the suffix bundletool put on their names, or (None, "") for any other
    set. bundletool makes one variant per range of Android versions (from
    minSdk, from 29, ...), each a full set of splits; the second one's are
    named base-master_2.apk and so on. Android 37 gets the newest one."""
    if "toc.pb" not in z.namelist():
        return None, ""
    def field(msg, number):
        return [v for f, v in _protobuf(msg) if f == number]
    best = None                     # (SDK floor, variant number, paths)
    try:
        # BuildApksResult.variant: Variant.targeting.sdk_version_targeting.value
        # .min.value, Variant.apk_set.apk_description.path, Variant.variant_number
        for variant in field(z.read("toc.pb"), 1):
            floors = [m for t in field(variant, 1) for st in field(t, 1) for sv in field(st, 1)
                      for mn in field(sv, 1) for m in field(mn, 1)]
            floor = min(floors) if floors else 0
            number = (field(variant, 3) or [0])[0]
            paths = {p.decode() for a in field(variant, 2) for d in field(a, 2) for p in field(d, 2)}
            if floor <= PHONE_SDK and paths and (best is None or floor > best[0]):
                best = (floor, number, paths)
    except (ValueError, IndexError, UnicodeDecodeError):
        return None, ""
    if best is None:
        return None, ""
    return best[2], f"_{best[1] + 1}" if best[1] else ""


def pick_parts(names, base_hint=None, suffix=""):
    """The APKs of a split set to install: the base, every other non-config
    part (feature modules), and of each part's config splits the x86_64 one,
    the density closest to the phone's, and all the rest (languages). Returns
    (base, [the others]) and the ABIs on offer. suffix: bundletool's variant
    suffix, which every name ends with (base-x86_64_3.apk)."""
    apks = [n for n in names if n.endswith(".apk")
            and not n.startswith(("standalones/", "archive/", "__MACOSX/"))]
    main, configs = [], {}                   # configs: group -> [(qualifier, name)]
    for n in apks:
        stem = n[:-4]
        if suffix and stem.endswith(suffix):
            stem = stem[:-len(suffix)]
        m = BUNDLETOOL_SPLIT.fullmatch(stem)
        if m and m["q"] != "master":
            configs.setdefault(m["group"], []).append((m["q"], n))
            continue
        m = CONFIG_SPLIT.fullmatch(os.path.basename(stem))
        if m:
            configs.setdefault(m["group"] or "base", []).append((m["q"], n))
        else:
            main.append(n)
    if not main:
        raise Rejected("there's no base APK in it.")
    named = [n for n in main if os.path.basename(n) in
             ("base.apk", "base-master.apk", f"base-master{suffix}.apk", base_hint)]
    base = named[0] if named else max(main, key=lambda n: names[n])
    offered = {q for parts in configs.values() for q, _ in parts if q in ABIS}
    keep = [n for n in main if n != base]
    for parts in configs.values():
        dpis = [(q, n) for q, n in parts if q in DPIS]
        if dpis:
            keep.append(min(dpis, key=lambda p: (abs(DPIS[p[0]] - PHONE_DPI), -DPIS[p[0]]))[1])
        keep += [n for q, n in parts if q == "x86_64"]
        keep += [n for q, n in parts if q not in ABIS and q not in DPIS]
    return base, keep, offered


def unpack_set(path, filename):
    with zipfile.ZipFile(path) as z:
        sizes = {i.filename: i.file_size for i in z.infolist()}
        variant, suffix = bundletool_variant(z)
        if variant:
            sizes = {n: size for n, size in sizes.items() if n in variant}
        meta = {}
        for name in ("info.json", "manifest.json"):     # .apkm's, .xapk's
            if name in sizes and sizes[name] < 1 << 20:
                try:
                    meta = json.loads(z.read(name))
                except ValueError:
                    pass
        package = meta.get("pname") or meta.get("package_name")
        try:
            base, others, offered = pick_parts(sizes, package and package + ".apk", suffix)
        except Rejected as e:
            raise Rejected(f"{filename} isn't a split APK set: {e}")
        x86_64_or_refuse({a.replace("_v", "-v") for a in offered}, filename,
                         "this set has no x86_64 split. Find one that does, or a universal APK.")
        if sum(sizes[n] for n in [base, *others]) > 2 * MAX_UPLOAD:
            raise Rejected(f"{filename} unpacks to more than {2 * MAX_UPLOAD / 1e6:.0f} MB.")
        folder = tempfile.mkdtemp(prefix="frontdoor-set-")
        os.chmod(folder, 0o755)               # the container reads it as its own root
        try:
            files = {base: "base.apk"}         # start.sh looks for base.apk
            for n in others:
                out = os.path.basename(n)
                while out in files.values():
                    out = "_" + out
                files[n] = out
            for n, out in files.items():
                with z.open(n) as src, open(os.path.join(folder, out), "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                os.chmod(os.path.join(folder, out), 0o644)
            parts = [os.path.join(folder, f) for f in files.values()]
            abis = set().union(*(native_abis(p) for p in parts))
            x86_64_or_refuse(abis, filename)
        except BaseException:
            shutil.rmtree(folder)
            raise
    os.unlink(path)
    a_package, version = analyze(parts[0])
    return folder, {"file": filename, "size": sum(os.path.getsize(p) for p in parts),
                    "abis": sorted(abis), "parts": sorted(files.values()),
                    "package": a_package or package,
                    "version": version or meta.get("release_version") or meta.get("version_name"),
                    "name": meta.get("app_name") or meta.get("name")}


class Session:
    def __init__(self, path, info, owned=True, preinstalled=None, sid=None, owner=None, idle=IDLE,
                 online=False, ip=None):
        """path: the APK or the folder holding a split set, deleted at the end
        if owned. preinstalled: a sample's folder in the Railway checkpoint.
        owner: the agent that started it (None: the page). idle: seconds
        without a heartbeat before it stops. online: the app may reach the
        internet. ip: the address that asked for it."""
        self.id = sid or secrets.token_urlsafe(9)
        self.owner, self.idle, self.online, self.ip = owner, idle, online, ip
        self.path, self.owned, self.preinstalled, self.app = path, owned, preinstalled, info
        self.token = secrets.token_urlsafe(18)
        self.created = self.seen = time.time()
        self.state, self.error, self.ended_why = "starting", None, None
        self.steps = [{"name": "check", "detail": self._describe(info), "t": 0.0}]
        self.ready_at, self.stopped_at = None, None
        self.phone, self.stopper = None, None
        self.lock = threading.Lock()
        # Who ran what, for an abuse report: the address, the app, the network.
        print(f"phone {self.id}: {self._describe(info)} for {ip or 'here'}"
              f"{' (agent ' + owner + ')' if owner else ''}, {'online' if online else 'offline'}",
              flush=True)
        threading.Thread(target=self._start, daemon=True).start()

    @staticmethod
    def _describe(info):
        name = info["package"] or info["file"]
        if info["version"]:
            name += " " + info["version"]
        native = ", ".join(info["abis"]) if info["abis"] else "no native code"
        parts = f" in {len(info['parts'])} split APKs" if info.get("parts") else ""
        return f"{name} · {info['size'] / 1e6:.1f} MB{parts} · {native}"

    def step(self, name, detail=""):
        self.steps.append({"name": name, "detail": detail, "t": round(time.time() - self.created, 1)})

    def _started(self, phone):
        with self.lock:
            self.phone = phone
            ended = self.state == "ended"
        if ended:                           # ended before there was anything to stop
            phone.stop()

    def _start(self):
        try:
            phone = BACKEND.start(self.path, self.token, self.step, self._started,
                                  preinstalled=self.preinstalled, online=self.online)
        except Exception as e:
            with self.lock:
                if self.state != "ended":
                    self.state, self.stopped_at = "failed", time.time()
                    if isinstance(e, backends.StartFailed):
                        self.error = str(e)
                    else:
                        print(f"phone {self.id}: {type(e).__name__}: {e}", flush=True)
                        self.error = "Something broke on my end. Try again in a minute."
                    self.step("failed", self.error)
            self._cleanup()
            return
        with self.lock:
            if self.state == "ended":       # end() has stopped it, or is stopping it
                self._cleanup()
                return
            self.state = "ready"
            self.ready_at = round(time.time() - self.created, 1)
            self.step("ready", f"on {phone.where}")

    def end(self, why):
        with self.lock:
            if self.state in ("ended", "failed"):
                return
            self.state, self.ended_why, self.stopped_at = "ended", why, time.time()
            phone = self.phone
        self.step("ended", why)
        if phone:
            self.stopper = threading.Thread(target=lambda: (phone.stop(), self._cleanup()))
            self.stopper.start()

    def _cleanup(self):
        if not self.owned:
            return
        if os.path.isdir(self.path):
            shutil.rmtree(self.path, ignore_errors=True)
        else:
            try:
                os.unlink(self.path)
            except FileNotFoundError:
                pass

    def public(self):
        return {"id": self.id, "state": self.state, "app": self.app, "steps": self.steps,
                "error": self.error, "readyAt": self.ready_at, "endedWhy": self.ended_why,
                "player": self.phone.player if self.state == "ready" else None,
                "agent": self.owner is not None, "online": self.online,
                "age": round(time.time() - self.created, 1)}


SESSIONS: dict[str, Session] = {}


# What front doors before this one used today, from USAGE_FILE: the UTC day,
# its phone-seconds, and each address's offline ones.
CARRIED = {"day": "", "total": 0.0, "ips": {}}
USAGE_LOCK = threading.Lock()
_usage = {"saved": None, "failed": False}


def utc_day(now):
    return time.strftime("%Y-%m-%d", time.gmtime(now))


def used_today(now=None, ip=None):
    """Phone-seconds used since midnight UTC, by every session, or with ip by
    that address's offline ones, front doors before this one's included."""
    now = now or time.time()
    midnight = now - now % 86400
    carried = 0.0
    if CARRIED["day"] == utc_day(now):
        carried = CARRIED["total"] if ip is None else CARRIED["ips"].get(ip, 0.0)
    return carried + sum(max(0.0, (s.stopped_at or now) - max(s.created, midnight))
                         for s in list(SESSIONS.values())
                         if ip is None or (s.ip == ip and not s.online))


def load_usage():
    """Carry over today's counts from the front door before this one."""
    if not USAGE_FILE:
        print("phone time: in memory only, so a restart starts the day again", flush=True)
        return
    try:
        data = json.loads(Path(USAGE_FILE).read_text())
        CARRIED.update(day=str(data["day"]), total=float(data["total"]),
                       ips={str(k): float(v) for k, v in data["ips"].items()})
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"phone time: couldn't read {USAGE_FILE} ({e}), so today starts at 0", flush=True)
        return
    print(f"phone time: kept in {USAGE_FILE}, {used_today() / 3600:.2f} h used today "
          "before this start", flush=True)


def save_usage(now=None):
    """Write today's counts to USAGE_FILE, for the front door after this one."""
    if not USAGE_FILE:
        return
    now = now or time.time()
    with USAGE_LOCK:
        ips = {s.ip for s in list(SESSIONS.values()) if s.ip and not s.online}
        if CARRIED["day"] == utc_day(now):
            ips |= CARRIED["ips"].keys()
        data = {"day": utc_day(now), "total": round(used_today(now), 1),
                "ips": {ip: t for ip in sorted(ips) if (t := round(used_today(now, ip), 1))}}
        if data == _usage["saved"]:
            return
        try:
            with open(USAGE_FILE + ".tmp", "w") as f:
                json.dump(data, f)
            os.replace(USAGE_FILE + ".tmp", USAGE_FILE)
            _usage["saved"], _usage["failed"] = data, False
        except OSError as e:
            if not _usage["failed"]:          # once, not every few seconds
                print(f"phone time: couldn't write {USAGE_FILE}: {e}", flush=True)
            _usage["failed"] = True


def ip_refusal(ip):
    """None if this address may start another offline phone, else (code,
    message), so one person can't use up everyone's day."""
    running = sum(s.ip == ip and not s.online and s.state in ("starting", "ready")
                  for s in list(SESSIONS.values()))
    if IP_PHONES and running >= IP_PHONES:
        return 429, ("You have a device running already. End it first." if IP_PHONES == 1 else
                     f"You have {running} devices running, the most at once. End one first.")
    if IP_LIMIT and used_today(ip=ip) >= IP_LIMIT:
        return 429, f"That’s your {IP_LIMIT / 60:g} minutes for today. Come back tomorrow."
    return None


def over_budget():
    return BUDGET > 0 and used_today() >= BUDGET


def capacity_refusal():
    """None if another phone may start, else (code, message)."""
    if over_budget():
        return 429, "That’s everyone’s time for today. Come back tomorrow."
    if sum(s.state in ("starting", "ready") for s in SESSIONS.values()) >= MAX_PHONES:
        return 429, f"All {MAX_PHONES} devices are busy. Try again in a few minutes."
    return None


def start_sample(sample, **kw):
    """A phone for one of SAMPLES."""
    path = _sample_path(sample)
    info = {"file": path.name, "size": sample["size"], "package": sample["package"],
            "version": sample["version"], "name": sample["name"]}
    if path.is_file():
        info["abis"] = sorted(native_abis(path))
    else:
        apks = sorted(path.glob("*.apk"))
        info["abis"] = sample.get("abis") or sorted(set().union(*map(native_abis, apks)))
        info["parts"] = sample.get("files") or [p.name for p in apks]
    s = Session(str(path), info, owned=False,
                preinstalled=sample.get("parts") if BACKEND.name == "railway" else None, **kw)
    SESSIONS[s.id] = s
    return s


def reaper():
    while True:
        time.sleep(5)
        now = time.time()
        spent = over_budget()
        out = {s.ip for s in SESSIONS.values() if s.ip and not s.online
               and s.state in ("starting", "ready") and IP_LIMIT and used_today(now, s.ip) >= IP_LIMIT}
        for s in list(SESSIONS.values()):
            if s.state in ("starting", "ready"):
                if now - s.seen > s.idle:
                    s.end("nobody was watching it" if s.owner is None
                          else "the agent stopped calling")
                elif now - s.created > MAX_AGE:
                    s.end(f"its {MAX_AGE // 60} minutes were up")
                elif spent:
                    s.end("everyone’s time for today ran out")
                elif s.ip in out and not s.online:
                    s.end(f"your {IP_LIMIT / 60:g} minutes for today ran out")
        save_usage(now)


def end_all():
    live = [s for s in SESSIONS.values() if s.state in ("starting", "ready")]
    for s in live:
        s.end("the server restarted")
    save_usage()                         # now: the stops below can outlast the shutdown
    for s in live:                       # wait for each phone's stop to land
        if s.stopper:
            s.stopper.join(timeout=60)


class Handler(BaseHTTPRequestHandler):
    timeout = TIMEOUT                   # on every read and write of the socket

    def log_message(self, fmt, *args):
        if not str(args[0] if args else "").startswith("GET /api/sessions/"):
            super().log_message(fmt, *args)

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _session(self, sid):
        s = SESSIONS.get(sid)
        if not s:
            self._json(404, {"error": "That session is gone. It probably ended when the server restarted."})
        return s

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/qa") or re.fullmatch(r"/s/[\w-]+", path):
            # Share previews want absolute URLs. Host comes from the visitor,
            # so only a plain one goes into the page.
            origin = agent.base_url(self)
            if not re.fullmatch(r"https?://[\w.:\[\]-]+", origin):
                origin = ""
            page = "qa.html" if path == "/qa" else "index.html"     # /qa: how agents test an app
            body = (HERE / page).read_bytes().replace(b"__ORIGIN__", origin.encode())
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/og.png" or re.fullmatch(r"/qa/[\w-]+\.(webp|png)", path):
            # og.png, and the QA page's pictures (qa/)
            file = HERE / path[1:]
            if not file.is_file():
                return self._json(404, {"error": "not found"})
            body = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if path.endswith(".png") else "image/webp")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/config":
            self._json(200, {"backend": BACKEND.name, "where": BACKEND.where, "idleSeconds": IDLE,
                             "maxMinutes": MAX_AGE // 60, "budgetHours": BUDGET / 3600,
                             "usedHours": round(used_today() / 3600, 4),
                             "running": sum(s.state in ("starting", "ready") for s in SESSIONS.values()),
                             "internet": INTERNET, "ipMinutes": IP_LIMIT / 60, "ipPhones": IP_PHONES,
                             "commit": os.environ.get("RAILWAY_GIT_COMMIT_SHA", ""),
                             "samples": [{"id": k, "name": v["name"], "about": v["about"],
                                          "size": v["size"]}
                                         for k, v in SAMPLES.items() if not v.get("hidden")]})
        elif path == "/mcp":
            self._json(405, {"error": "POST JSON-RPC here; there is no event stream."})
        elif m := re.fullmatch(r"/api/sessions/([\w-]+)", path):
            if s := self._session(m.group(1)):
                s.seen = time.time()          # an open page polls: that's the heartbeat
                self._json(200, s.public())
        else:
            self._json(404, {"error": "not found"})

    def _foreign(self):
        """Whether another site's page made a browser send this. A browser
        puts the page's origin on every POST and PUT, and ours is the Host it
        was sent to; curl and agents send no Origin. On localhost the Host
        must be a local name too: a page elsewhere can point its own name at
        127.0.0.1, and then its origin and the Host agree."""
        host = (self.headers.get("Host") or "").lower()
        if LOCAL and urlsplit("//" + host).hostname not in ("localhost", "127.0.0.1", "::1"):
            return True
        origin = self.headers.get("Origin")
        return origin is not None and urlsplit(origin).netloc.lower() != host

    def _refuse_foreign(self):
        if not self._foreign():
            return False
        self.close_connection = True           # whatever it was sending
        self._json(403, {"error": "That request came from another site."})
        return True

    def do_POST(self):
        if self._refuse_foreign():
            return
        path = self.path.split("?")[0]
        if path == "/mcp":
            return agent.mcp(self)
        if m := re.fullmatch(r"/api/upload/([\w-]+)/([^/]*)", path):
            return agent.upload(self, m.group(1), m.group(2))
        if path == "/api/sessions":
            return self._upload()
        if m := re.fullmatch(r"/api/sessions/([\w-]+)/end", path):
            if s := self._session(m.group(1)):
                s.end("you ended it")
                self._json(200, s.public())
            return
        self._json(404, {"error": "not found"})

    def do_PUT(self):                       # curl -T
        if self._refuse_foreign():
            return
        if m := re.fullmatch(r"/api/upload/([\w-]+)/([^/]*)", self.path.split("?")[0]):
            return agent.upload(self, m.group(1), m.group(2))
        self._json(404, {"error": "not found"})

    def do_DELETE(self):
        self._json(405, {"error": "no sessions to end here"})

    def _empty(self, code):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _text(self, code, text):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _client_locked(self):
        now = time.time()
        fails = FAILS[self._client()] = [t for t in FAILS.get(self._client(), []) if now - t < 600]
        return len(fails) >= 5

    def _failed(self):
        FAILS.setdefault(self._client(), []).append(time.time())
        time.sleep(1)

    def _client(self):
        """The visitor's address. Railway's edge sets X-Real-IP to the address
        it saw, and X-Forwarded-For to that address and its own, over whatever
        the visitor sent (tried 2026-12-20)."""
        if real := self.headers.get("X-Real-IP"):
            return real.strip()
        fwd = self.headers.get("X-Forwarded-For")
        return fwd.split(",")[0].strip() if fwd else self.client_address[0]

    def _access(self, upload):
        """(refusal or None, online). Without the password a sample starts
        offline, within the address's limits, and an upload is refused; with
        it, either starts online; a wrong one is refused, and five in ten
        minutes lock the address out."""
        given = unquote(self.headers.get("X-Password") or "")
        if INTERNET == "always":
            return None, True
        if INTERNET == "never" or not given:
            if upload:
                self.close_connection = True   # nor the body from a stranger
                return NO_UPLOAD[INTERNET], False
            return ip_refusal(self._client()), False
        now, who = time.time(), self._client()
        fails = FAILS[who] = [t for t in FAILS.get(who, []) if now - t < 600]
        if len(fails) >= 5:
            self.close_connection = True       # don't take the body from a guesser
            return (429, "Too many wrong passwords. Try again in ten minutes."), False
        if hmac.compare_digest(given.encode(), PASSWORD.encode()):
            return None, True
        fails.append(now)
        time.sleep(1)
        return (401, "Wrong password." + ("" if upload else " Leave it empty for a device "
                                                           "without internet.")), False

    def _upload(self):
        """A phone for the uploaded APK or split set (which needs the
        password, _access()), or with X-Sample and no body, for a sample."""
        size = int(self.headers.get("Content-Length") or 0)
        filename = os.path.basename(unquote(self.headers.get("X-Filename") or "app.apk"))[:120]
        sample_id = self.headers.get("X-Sample")
        sample = SAMPLES.get(sample_id) if sample_id else None
        if sample_id and not sample:
            self._drain(min(size, MAX_UPLOAD))
            return self._json(404, {"error": f"There's no sample called {sample_id}."})
        refusal, online = self._access(upload=not sample)
        refusal = refusal or capacity_refusal()
        if refusal:
            if not self.close_connection and 0 < size <= MAX_UPLOAD:
                self._drain(size)              # so the browser reads the answer
            return self._json(*refusal[:1], {"error": refusal[1]})
        if sample:
            return self._json(201, {"id": start_sample(sample, online=online, ip=self._client()).id})
        if not size:
            return self._json(400, {"error": "The upload was empty."})
        if size > MAX_UPLOAD:
            return self._json(413, {"error": f"{filename} is {size / 1e6:.0f} MB. The limit is "
                                             f"{MAX_UPLOAD / 1e6:.0f} MB."})
        apk = self._take(size)
        try:
            path, info = check_upload(apk, filename)
        except Rejected as e:
            os.unlink(apk)
            return self._json(422, {"error": str(e)})
        s = Session(path, info, online=online, ip=self._client())
        SESSIONS[s.id] = s
        self._json(201, {"id": s.id})

    def _take(self, size):
        """The request's body, in a temporary file. A sender that goes quiet
        times out (handle_one_request() logs it), and the file goes."""
        fd, apk = tempfile.mkstemp(prefix="frontdoor-", suffix=".apk")
        try:
            with os.fdopen(fd, "wb") as f:
                left = size
                while left:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
        except BaseException:
            os.unlink(apk)
            raise
        os.chmod(apk, 0o644)                  # the container reads it as its own root
        return apk

    def _drain(self, size):
        while size:
            chunk = self.rfile.read(min(size, 1 << 20))
            if not chunk:
                break
            size -= len(chunk)


def sweep():
    """Destroy the sandboxes a crash or a redeploy left running."""
    rc, out = BACKEND._cli("sandbox", "list", "--json", check=False)
    try:
        boxes = json.loads(out or "[]")
    except json.JSONDecodeError:
        rc = 1
    if rc != 0:
        print("sweep: couldn't list sandboxes; is RAILWAY_TOKEN set to a project token?", flush=True)
        return
    print(f"sweep: Railway answers, {len(boxes)} sandbox(es) left over", flush=True)
    for box in boxes:
        print(f"sweep: destroying leftover sandbox {box['id']}", flush=True)
        BACKEND._cli("sandbox", "destroy", "--id", box["id"], check=False)


def _interrupt(*_):
    raise KeyboardInterrupt


def main():
    load_usage()                         # before the reaper's first save
    threading.Thread(target=reaper, daemon=True).start()
    if os.environ.get("SWEEP_ON_START") == "1" and BACKEND.name == "railway":
        sweep()                              # before serving, so it can't catch a new phone
    print(f"phones' internet: {INTERNET}", flush=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    signal.signal(signal.SIGTERM, _interrupt)
    print(f"front door on http://{HOST}:{PORT}, phones on {BACKEND.where}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("stopping every phone…", flush=True)
        end_all()


agent.door = sys.modules[__name__]

if __name__ == "__main__":
    main()
