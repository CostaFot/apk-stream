# What the spike found

Measured 2026-12-19 on a Ryzen 9 5900X (12 cores, 24 threads), Android CLI
1.1.17205650, apksim pack for Linux x86_64 (320 MB download, 705 MB on disk at
`~/.android/cli/packs/<version>/apksim`). Single runs, not a benchmark suite.

## apksim on Linux

- Runs real APKs as one host process: the Compose template, deckard (release),
  and a GL test app (`testapps/spin`). Idle 130–300 ms after launch.
- Enable with `ANDROID_CLI_APKSIM=1`; run with
  `android apksim -- APP.apk --headless --instance NAME`. Its own help text is
  the best documentation: `android apksim -- help` and `-- help COMMAND`.
- Needs x86_64 native libs in the APK on this machine. Every APK in `~/Work`
  that was checked had them.
- `--renderer software` covers Android's own UI drawing only. An app's own GL
  calls go to the host's EGL: the RTX 3080 when it can reach it, Mesa llvmpipe
  (CPU) otherwise.
- glibc 2.17 is the newest symbol the pack needs, so any distro image works.

## The control socket

`~/.apksim/run/<instance>/control.sock`, a Unix socket. Send one text line per
command; the reply is `OK <n>\n` and then exactly n bytes. One connection takes
any number of commands. **It serves one connection at a time**: a second
client waits until the first disconnects, so everything has to share one
connection (`ctl.py`, `serve.py`).

Commands that matter for streaming: `screenshot` (PNG, no other format, extra
arguments ignored), `gpu` (counters; `latches` moves only when the app posts a
frame, and the command costs ~0.04 ms), `input down|move|up X Y`,
`input key BACK`, `input text "…"` (through the host IME, any Unicode),
`display`, `resize W H`, `rotate`, `quit`.

## Getting pictures out

| Route | Result |
|---|---|
| `android apksim -- screenshot` per frame | ~430 ms each (CLI start-up), ~2 fps |
| `screenshot` over one socket connection, 1080x2400 | 84 ms, 12 fps |
| same, 540x1200 profile (`profiles/stream.json`) | 21 ms, 48 fps, ~15 KiB frames |
| same, polling at 30 fps on a static screen | 68% of a core spent on grabs |
| same, grab only when `gpu` latches change | ~6% of a core when idle |
| same, busy GL game frames | 106 ms per grab, 9 fps, engine +140% CPU |
| window on Xvfb + ffmpeg `x11grab` + x264 | full 30 fps, ffmpeg ~15% of a core, 2.1 Mbit/s |

The screenshot route is fine for ordinary apps and falls over on games: busy
PNGs are ~300 KB and slow to make. The window route holds 30 fps on anything
and is the one that scales. `profiles/stream.json` is the phone profile at half
the pixels and half the dpi, so layouts stay 411 dp wide.

The stdlib prototype (`serve.py` + `player.html`, PNG frames as
multipart/x-mixed-replace, input as POSTs) worked end to end in a browser:
taps, drags, Back and text all landed, ~10 ms per input on localhost.

## Cost per player

Each session is its own no-GPU container (`container/`): Xvfb, the app in a
window, ffmpeg recording 540x1200 at 30 fps to H.264. CPU is machine-wide from
`/proc/stat` (the box idles at ~0.35 cores); `podman stats` under-reports.

| Load | Sessions | CPU | RAM each | Stream |
|---|---|---|---|---|
| GL game-like app, capped 30 fps, llvmpipe | 1 | ~1.4 cores | ~385 MB | 30 fps, 2.1 Mbit/s |
| same | 8 | 19.5 of 24 threads (~2.4 each) | ~385 MB | all 8 at 30 fps |
| same, `LP_NUM_THREADS=2` | 8 | 18.8 of 24 threads | ~385 MB | all 8 at 30 fps |
| deckard (ordinary app, mostly static) | 8 | ~0.7 cores total (~0.1 each) | ~350 MB | 0.85 Mbit/s |

So this box holds about 8 heavy game sessions, or many dozens of ordinary-app
sessions, where RAM (~350–400 MB each) becomes the limit first.

At Railway's published rates ($20 per vCPU-month, $10 per GB-month for
services; $40 per vCPU-month at full use for Sandboxes; $0.05 per GB egress),
a heavy game session works out to roughly $0.05–0.15 per player-hour of
compute plus ~$0.05 of egress at 2 Mbit/s. An ordinary app is about a cent of
compute plus ~$0.02 of egress per hour.

## Railway specifics

- No GPU on Railway, so games render on the CPU (llvmpipe), as measured above.
- No KVM needed: apksim is a plain process, which is why it fits at all.
- Public networking is HTTP and TCP proxy only; UDP exists only on the private
  network. WebRTC media wants UDP, so a stream over HTTP/WebSocket (or WebRTC
  through a TURN relay on TCP) is the realistic route.
- Sandboxes boot from a container image and take per-sandbox resources,
  public domains, network isolation and idle timeouts: the shape of one
  throwaway box per player. Each one is a microVM with its own kernel, and
  apksim runs in it unchanged: see "A session in a Railway sandbox" below.

## The session image and its latency

`session/` is the deployable version: one Dockerfile (Debian, Xvfb, Mesa,
ffmpeg, Python), the Android CLI installed by Google's own installer at build
time and the apksim pack fetched then too (image 1.6 GB, nothing copied from
this machine but the APK). `server.py` streams H.264 over a WebSocket, one
encoded frame per message, decoded in the browser with WebCodecs; input and a
ping go back over the same socket. A session is up 2 s after the container
starts. Nothing in it is specific to any host: it needs x86_64, a few cores
and one HTTP port.

The test app's probe mode is black, white while touched. The page sends a
touch and times it to the first decoded white frame:

| Capture rate | Touch → decoded frame (median / p90 / min) |
|---|---|
| 30 fps | 39 / 48 / 17 ms |
| 60 fps | 30 / 37 / 18 ms |

Measured on localhost, so this is the pipeline's own delay: input into the
app, its next frame, capture, x264, decode. A real network adds its round trip
on top.

## A session in a Railway sandbox

Tried 2026-12-19 on a Pro workspace with Priority Boarding on,
project `apk-stream`, region europe-west4. `railway/setup.sh` repeats the
setup; the checkpoint `apk-stream-session` holds the result.

**The machine.** A sandbox is a microVM (hostname `fvm-…`, virtio disk, `hvc`
consoles) with its own kernel (6.18.60-railway), Ubuntu 26.04, an AMD EPYC
9655P, 8 vCPU and 8 GB as the Pro default (a ceiling; billing is by use).
No `/dev/kvm`, no `/dev/dri`, a seccomp filter on processes started by
`exec`. apksim, Xvfb, llvmpipe and ffmpeg all ran unchanged: the strong
isolation did not get in ART's way. A microVM per player is also the
isolation COS-391 asks for.

**Getting the session in, without a registry.** `exec` passes stdin
through, so files go in as a tar stream. Setup times: create returns in
1.2 s, `exec` works 1–3 s later; the apt packages take 40 s, the Android CLI
and the apksim pack (320 MB from Google) 15 s, the APK and session files
10 s; a checkpoint takes 3.7 s.

**Cold start from the checkpoint** (what a new player waits for):

| Step | Time after `create` |
|---|---|
| `create` returns | 1.2 s |
| `exec` works | 2.9–3.1 s |
| app's first frame (start.sh run straight away) | ~11 s |

`start.sh` to first frame took 7.2 s on a fresh checkpoint boot against
~2 s on the box where everything was installed: the disk comes up cold and
the pack is read from it on first use. A checkpoint is the disk only, so the
app cannot be saved already running. Now ~5 s in all: "A faster start" below.

**Latency over a real network**, from this machine through Railway's edge
(`x-railway-edge: lhr1`, London) to the sandbox in the Netherlands, measured
with the page's probe in Chrome, 3 runs of 20 touches each:

| Capture | WebSocket round trip | Touch → decoded frame (median / p90 / min) | Pipeline share |
|---|---|---|---|
| 30 fps | 71–72 ms | 120–125 / 133–144 / 97 ms | ~50 ms (localhost: 39) |
| 60 fps | 71–73 ms | 109–113 / 122–125 / 95 ms | ~39 ms (localhost: 30) |

ICMP to the edge was 63 ms. The pipeline's share (touch minus round trip) is
~10 ms more than on the Ryzen at home: slower cores for llvmpipe and x264.

**CPU and memory**, machine-wide inside the VM from `/proc/stat`:

| Load | CPU | Stream |
|---|---|---|
| probe app, nobody watching | 0.05 cores | none |
| probe app (ordinary, mostly static), watched | 0.42 cores | 30 fps, 0.04 Mbit/s |
| GL load capped at 30 fps, watched | 2.0 cores (Ryzen: 1.4) | 31 fps, 2.15 Mbit/s |

Memory in use was ~1.1 GB plus 0.65 GB of page cache on a checkpoint boot
(2 GB of cache on the box where apt ran). Railway bills cache as memory.

**Cost per player-hour** at sandbox rates ($0.000926 per vCPU-minute,
$0.000463 per GB-minute, $0.05 per GB out), taking ~1.8 GB of memory:

| Load | CPU | Memory | Egress | Total |
|---|---|---|---|---|
| ordinary app | $0.025 | $0.05 | ~$0.002 | ~$0.08 |
| game-like GL load | $0.11 | $0.05 | $0.05 | ~$0.21 |

Memory costs more than CPU for an ordinary app, because every player carries
a whole VM's worth of OS and cache. A sleeping or destroyed sandbox is not
billed. The Pro plan allows 100 sandboxes per environment (sleeping ones
count), with no self-serve raise past that.

## The front door

`frontdoor/`: drop an APK on a page, get a phone running it. The
server checks the upload (a zip with `AndroidManifest.xml` at its root,
x86_64 libraries or none; `android analyze` gives the package name), starts
a phone through one `start()` call, and the page embeds the session's player.
A phone whose page stops polling for 90 s is stopped, and so is every phone
when the front door shuts down. Two backends behind that call:

| Backend | deckard (59 MB) from upload to a phone you can touch |
|---|---|
| podman on this machine | 2.2 s |
| a Railway sandbox from the checkpoint | 34.4 s: boot 4.2 s, copy 23.9 s, app start 6.3 s |

On Railway the copy dominates. It goes through `railway sandbox exec`'s stdin
from this machine at about 9 Mbit/s; native libraries sit uncompressed in an
APK, so gzip in transit halved it (52 s before). From a front door running
on Railway it would be a copy inside one network. Reading the apksim pack
into page cache while the APK travels took the app start from 7.2 s to
under 6.3 s (which also covers two CLI calls). That warm-up has since been
replaced: "A faster start".

It also runs as a Railway service (`frontdoor/Dockerfile`:
Python and a pinned Railway CLI, 158 MB). A project token for the
environment (`RAILWAY_TOKEN`) is enough to create, drive and destroy
sandboxes from inside Railway; the account's Priority Boarding carries over.
The page asks for `FRONTDOOR_PASSWORD` before a phone starts, five wrong
tries lock an address out for ten minutes, five phones at most run at once,
and on boot it destroys any sandbox a crash or redeploy left behind (checked
with a stray one). Costa started a phone from the deployed page on
2026-12-19.

Now in Android, tried as a sample for the page: the Play Store build (0.1.2)
starts, but its topics never load: its content sync never finishes, even
though the app does reach the network (it opened HTTPS connections to
Google). The demo flavor (5 MB, built from source) reads its content from
the APK and is ready in under a second. From a front door on this machine
to a Railway sandbox it took 23.9 s: boot 12.1 s, copy 4.4 s, app start
7.4 s.

Found on the way: when a viewer connected while the app was still starting,
the busy CPU sometimes let the server read half an encoded frame from
ffmpeg, and the player's decoder died on the first error. `server.py` now
collects the rest of a frame (it follows within 3 ms) and `player.html`
starts over at the next keyframe after a decode error.

## Which real APKs run

Tried 2026-12-19 on 90 APKs from F-Droid: 60 apps and 30 games,
a seeded random pick from everything under 40 MB (`survey/pick.py`). Each one
ran in a throwaway spike container (no GPU, Mesa 25.0.7 llvmpipe, network
on), set up the way a session runs it: a window on Xvfb, the `stream`
profile, 30 s, five at a time. An app counts as running if it is still up at
30 s. Every one of those screenshots was checked by eye, and none was blank
or an error screen. `survey/results.tsv` has a row per APK with the reason
for each failure.

**What apksim can install at all.** apksim is x86_64 only (no 32-bit x86).
Of F-Droid's 5,152 apps, the newest version has no native code in 2,103,
x86_64 libraries in 2,532, ARM only in 504 (10%), and 32-bit x86 without
x86_64 in 13. 4,770 (93%) have some version apksim can install. F-Droid
builds from source and ships every ABI it can; Play Store apps are
probably ARM only more often, which nobody has measured.

| | Apps | Games | All |
|---|---|---|---|
| Run, locally (Mesa 25.0.7) | 54 / 60 | 24 / 30 | 78 / 90 |
| Run with Railway's Mesa (26.2.4) | 55 | 28 | 83 (92%) |

The second row adds the five Flutter apps from the Mesa bug below. Four of
them were tried in a Railway sandbox and ran. The fifth (`learnmath`, same
developer and Flutter build as two of the four) was not tried there, but it
ran on softpipe like the others. Running apps showed their first frame
a median 1.7 s after launch (p90 3.5 s), with five running side by side.

**Two of the failures were ours.** Both are fixed in `session/start.sh`, and
the batch was run again with the fix:

- `SDL_VIDEODRIVER=x11`, set for apksim's window, reaches the app too. A
  game with its own SDL (built for Android, so with no X11 driver) quits
  with "x11 not available", and all 3 SDL games in the sample did. With
  only `DISPLAY` set, apksim finds X11 by itself.
- glibc 2.41 and later refuse to `dlopen` a library that asks for an
  executable stack. Older Flutter builds ship a `libapp.so` that does, so
  the Dart VM can't start (2 apps). `GLIBC_TUNABLES=glibc.rtld.execstack=2`
  allows it again. That loosens a hardening, but only for the app's own
  process, and on Railway each player is a VM of its own anyway. The sandbox
  has glibc 2.43, so it needs the setting too.

**Flutter's Impeller and old llvmpipe.** apksim has no Vulkan, so Flutter's
Impeller renderer falls back to OpenGL ES. On Debian trixie's Mesa 25.0.7,
llvmpipe then segfaults within seconds (5 apps: 4 of the games, 1 app). All
five run with `GALLIUM_DRIVER=softpipe`. The four tried on Railway (Ubuntu
26.04, Mesa 26.2.4, llvmpipe) ran too, so it is a Mesa bug that has since
been fixed. Railway sessions are fine; the local session and spike images,
both on Debian, still have it. Flutter apps on the older Skia renderer ran
on either Mesa (3 apps).

**What is left is apksim** (7 of 90), and none of it can be fixed from our
side:

- One APK has no launcher activity: it is a plug-in module for another app.
- Four hit missing system parts: network service discovery (`NsdManager` is
  null), the VPN consent dialog, `UserManager.getUserProfiles` (returns
  null), and the NDK sensor API (`ASensorManager`; the game asserts on it).
- A Flutter app with a WebView inside it hangs locally and crashes inside
  Chromium's WebView on Railway (COS-393).
- A game hangs at start-up in Sentry's native crash handler
  (`SentryNdk.init`).

**Also seen:**

- No app in the sample uses Play Services (F-Droid doesn't allow them), so
  the survey says nothing about COS-394. Eleven used a WebView, and it worked
  in ten of them.
- Two games turned the display to landscape. The window and Xvfb stay
  portrait, so one came out letterboxed and the other cut off: the session
  doesn't follow rotation.
- Apps that need hardware still run, but some are of little use: an NFC
  tool says the device has no NFC, a tilt game sits still (the profile's
  sensors are fixed), and a log viewer asks for `READ_LOGS` over adb.

```bash
python3 spike/survey/pick.py index-v2.json > spike/survey/sample.tsv   # F-Droid's index
GLIBC_TUNABLES=glibc.rtld.execstack=2 JOBS=5 spike/survey/survey.sh APK_DIR OUT 30
python3 spike/survey/summarize.py spike/survey/sample.tsv OUT > spike/survey/results.tsv
```

## Split APKs

Tried 2026-12-19 on a large Play Store app, from APKMirror as an `.apkm`:
a 96 MB base APK plus one split per ABI and per screen
density, Play-signed. Its manifest requires an ABI split and a density
split (`requiredSplitTypes="base__abi,base__density"`), and the x86_64 split
is there. Nothing that comes from a mirror can be merged into one APK
without re-signing it, which would break anything tied to the signing
certificate (a Maps or Places API key, Play Integrity).

`android apksim -- install` takes one APK, but apksim's adb endpoint takes a
split set. The steps were `apksim -- adbd --instance s --headless`, then
`adb install-multiple base.apk split_config.x86_64.apk
split_config.tvdpi.apk` (0.5 s; `pm path` lists all three), then stop adbd
and `apksim -- run PACKAGE --instance s` in a window as usual. It
ran in the no-GPU spike container: first frame at 2.1 s, and through
onboarding to its home screen with live content. Google's Places
autocomplete worked; anything that needs location only offered typing an
address instead. The app loads Play Services
measurement code, but runs without Play Services itself (COS-394).

**In the front door.** An upload can now be a set (`.apkm`,
`.xapk`, `.apks`). The front door keeps the base (renamed `base.apk`), the
x86_64 split, the density split closest to the profile's 210 dpi, feature
modules and language splits, and drops the rest. A set with no x86_64 split
is refused before anything starts; an `.aab` is refused with a pointer to
bundletool. `session/start.sh` installs whatever is in `/app/parts` through
adbd once, reads the package from `base.apk` with `android analyze`, and
the restart loop runs that package. The same set, 104 MB in 3 parts:

| | Ready |
|---|---|
| podman here (sample or upload) | 3.7 s |
| Railway, set already in the checkpoint | 18.4 s (5.5 s to boot) |
| Railway, `.apkm` uploaded from home | 59.5 s, 48 s of it copying 104 MB |

The upload was timed through a front door on this machine. The deployed
one copies from inside Railway, which wasn't measured. A set Android won't
take (that set without its ABI split: `INSTALL_FAILED_MISSING_SPLIT`) is
reported on the page after about 6 s.

## Rotation and dark mode

Tried 2026-12-19 in the local session image (podman, no GPU),
with the test app, Now in Android and Tensy (`se.voxelmanip.tensy` 2 from
F-Droid, one of the two survey games that turned).

**How apksim turns.** Both ways print `DROIDSIM-RUN display-changed
size=1200x540 rotation=90 ... relaunched=N reason=...` on stdout, but they
differ:

- `rotate` on the control socket turns the display and resizes the host
  window to 1200x540.
- An app asking for landscape (`reason=requestedOrientation`) turns the
  display but leaves the host window at 540x1200, and apksim letterboxes the
  turned display inside it (243 px tall). Tensy asks 100 ms after its window
  opens. Its manifest names no orientation; SDL sets it in code.
- SDL opens the window in the middle of the X screen, so a window turned in
  place hangs off the edge.

**What the session does.** Xvfb's screen is square (1200x1200). start.sh
copies apksim's stdout to `/tmp/app.out`, and server.py follows its
`window` and `display-changed` lines: it moves the window to the top left
corner at the display's size (`XMoveResizeWindow` through libX11 and
ctypes; apksim takes a host resize to the size it already has: "display
1200x540 rot 90 unchanged"), restarts the encoder at the new size, and tells
the page with a `size` message. The page reshapes its canvas and tells the
front door, whose phone then lies on its side. From the Rotate button to the
size message took 282 ms, and to the first frame at the new size 424 ms.
apksim takes touches in the turned display's pixels, and the page maps to
the current size: taps landed on Tensy's buttons and Now in Android's tabs.

**Apps that take the turn themselves draw at the old size.** An app that
handles the configuration change itself (`relaunched=0`, as SDL games do)
keeps drawing into a buffer of the old shape, and apksim stretches it across
the window: the last column of pixels smears to the edge. Apps that Android
relaunches (Now in Android, the test app) are fine. On a phone the app would
be redrawn at the new size. So when an app asks for landscape within 5 s of
opening and takes the turn itself, server.py quits it once and start.sh
starts it again on a landscape profile (the same phone on its side). Tensy
then draws correctly. The restart puts its first good frame 3.2 s after the
first one (1.1 s for the app to quit, the restart loop's 1 s pause, then a
start). An app that asked for an orientation is taken to hold it: the
Rotate button turns off, because apksim's `rotate` turns it anyway, and
Tensy turned back to portrait draws in a strip at the top.

**Dark mode** is `night yes|no` on the control socket. Apps that Android
relaunches for it pick it up. Now in Android handles the change itself
(apksim: "0 relaunched, 1 window(s) resized") and stayed light until its
next relaunch (a turn), even after a redraw.

## Tilt, location and screenshots

Tried 2026-12-20 in the local session image, with Not a Phone, whose Tilt
and Location tests pass once the reading changes or the position isn't the
profile's.

**What the control socket has.** `sensor list|get NAME|set NAME V1 [V2 V3]`
and `sensor pose portrait|reverse-portrait|landscape|reverse-landscape|flat|face-down`
for the three sensors apksim has (accelerometer, gyroscope, light);
`location [state]|set LAT LON [ALT [ACC]]|route [loop] POINTS|enable|disable`;
and `screenshot`. An error comes back as one `ERR usage: ...` line with
nothing after it, not `OK <n>`.

**The accelerometer reads in the phone's own frame.** `rotate` doesn't
change the reading, and a pose doesn't turn the display: apksim never turns
the display by itself. So after Rotate, a phone held upright in landscape
would still read (0, 9.81, 0), which a landscape game takes as a phone on
its side. The player's Tilt pad says which way is down in the picture as
shown, and server.py turns that into the phone's frame by the display's
rotation (taken from `display-changed`): held upright at rotation 90 it
reads (9.81, 0, 0), as apksim's `landscape` pose does. server.py sets it
again after every turn and whenever the app's window opens, and sets the
location again after a restart.

**What the sample saw.** Tilt passed on the first drag (the ball to the
right read -9.22, 3.01, 1.46, and the sample's bubble floated left, to the
high side). A position set on the socket showed in the sample within
the 2.5 s I waited (it asks for updates every second), from the fused
provider. Both
came back after the app was killed and restarted. `screenshot` gave the
sample's 540x1200 PNG (38–51 KB), served as a download named the way
Android names screenshots.

Seen on the way: two `rotate`s sent back to back left the window flipping
between portrait and landscape for good (COS-410). server.py moved the
window to each `display-changed` line's size in turn, so it was one turn
behind, and apksim takes any change to its window's size as the player
resizing it: it resized the display to match (`rotation=0
reason=host_window_1200x540_at_scale_1.0`) and printed another line, which
the next move answered. Fixed 2026-12-20: server.py waits 0.2 s after the
last line and uses only the newest size, and it never moves the window for a
`host_window` line, which the window already matches. Two, three or more quick
Rotates now settle on the last one with no `host_window` lines.

## Screen sizes

Tried 2026-12-20 in the local session image (podman, no GPU), with Not a
Phone, for COS-411. Android Studio's resizable emulator switches between a
few devices (phone, unfolded foldable, tablet) from a Display Mode menu;
apksim can do any size, so the player has both.

**What apksim does.** `resize W H` on the control socket makes the display
that many pixels at the current rotation and the window follows, in 0.35 s:
`display-changed size=WxH ... reason=ctl_resize`, the activity relaunched
(or `config-changed`, as rotate does). The density stays the profile's (210
dpi): there's no command for it, so a size is a different screen, not a
different phone. A host window resized from outside does the same after a
150 ms debounce (`reason=host_window_...`), but server.py never needs that.
240 dp a side (316 pixels) still works.

**What a bigger screen costs.** Machine-wide CPU while streaming 10 s, and
the encoder alone:

| Screen | Static | Not a Phone's GPU test | ffmpeg alone, GPU test |
|---|---|---|---|
| 540x1200 (411x914 dp) | 0.16 cores, 0.9 Mbit/s | 2.4 cores, 2.0 Mbit/s | 0.26 cores |
| 1104x920 (841x700 dp) | 0.22, 1.0 | 3.1, 2.0 | |
| 1680x1050 (1280x800 dp) | 0.36, 1.1 | 5.9, 2.0 | 0.69 cores |

The app's own drawing grows with the pixels (llvmpipe), and on Railway the 2
vCPU cap holds it, so a game on a tablet-sized screen draws fewer frames
instead of costing more. The stream stays at `-maxrate` 2 Mbit/s. The
encoder sits outside the cap and takes ~0.4 of a core more at the largest
size: about a cent an hour on top of the $0.32 worst case. So a screen may
be 240 to 1280 dp a side and at most 1680x1050's pixels (a bigger ask keeps
its shape and shrinks: 5000x5000 dp gave 1328x1328). Xvfb's screen is 1680
square for it.

**Keeping it.** server.py writes `/tmp/profile.json` (the profile at the
screen's size as it's shown) whenever the size changes, and start.sh starts
the app on it, so Restart, or Back on the first screen, brings the app back
on the same screen, turned or not. That replaced the landscape profile for
apps that ask for landscape as they start. A size picked while the app
restarts only goes into the file, and the next run opens at it.

**The page.** The front door now sizes the phone in dp: a phone's 914 dp as
tall as fits, and a bigger screen at the same scale unless it doesn't fit
beside the panel. Dragging the phone's corner holds that scale, so the screen
grows by twice the pointer's move (the phone grows from its middle); the
picture stretches to the new shape while it's dragged, and the device takes
the size when it's let go. The player fits its screen above the buttons
(a size container) instead of reserving 130 px, and a running phone is at
least 324 px wide, so the nine buttons take two rows.

**Walking.** `location route [loop] POINTS` takes `LAT,LON,DT` points
separated by `;` (DT: seconds from the previous one) and plays them
(`source: route`, with speed and bearing); `location set` stops it. Walk a
loop goes round a 100 m circle at 1.4 m/s, 12 points, about 7.5 minutes a
lap, and server.py starts it again after a restart. Not a Phone's Location
test passed from it.

## What an app sees: the sample app

Not a Phone (`sample/`, 2026-12-20) asks Android about the phone it runs on,
so it is a record of what apksim tells an app. Run in the local session image
and on staging, as one APK and as a split set:

| | What the app gets |
|---|---|
| `Build` | manufacturer and model "Droidsim", Android 17 (API 37) |
| `/proc` | the host's: CPU name, cores, memory, kernel, hostname (Railway: AMD EPYC 9655P, 16 cores, 7.7 GB, 6.18.60-railway, `fvm-…`) |
| Sensors | an accelerometer that streams (0, 9.81, 0) without end, gyroscope zeros, 300 lux: the profile's numbers |
| Location | permission granted with no dialog; network and fused providers, both at the profile's 37.422, -122.0841 (±5 m) |
| Sound | an `AudioTrack` plays in real time into apksim's null backend; Android lists a speaker |
| Camera, vibration | no cameras; `hasVibrator()` false |
| Battery | present, 100%, on AC, exactly 25.0 °C, Li-ion |
| Network | Wi-Fi, says `ConnectivityManager`; Cloudflare answers from London from here, Amsterdam (85 ms) from a sandbox |
| GL | llvmpipe (Mesa 25.0.7 here, 26.2.4 on Railway), 600 triangles at 50–60 fps |
| Typing | no on-screen keyboard; the player's keys arrive through the host IME, Enter included |

A Compose animation draws at 63 fps (apksim measures the X display's vsync
at 62.5 Hz). Full-screen static, the worst picture for H.264, streamed at
1.96 Mbit/s at 30 fps, against ~0.3 for the static home screen. Back on an
app's first screen finishes it, and the process exits; `start.sh` starts it
again about 3 s later, so the sample catches Back there and says there's no
home screen instead.

**bundletool's variants.** An `.apks` from `bundletool build-apks` holds one
variant per range of Android versions, each a full set of splits: for this
app (minSdk 26) one from 26, one from 29 and one from 32, the second and
third named `base-master_2.apk`, `base-x86_64_3.apk` and so on. The front
door took all three as one set (234 parts) until it read `toc.pb` (a
protobuf, read with the standard library) and kept the variant Android 37
gets. Compose brings native code (androidx graphics-path, for four ABIs) and
~80 languages; `localeFilters` keeps the app's five, so the set the phone
installs is 7 parts, 2.2 MB: base, x86_64, tvdpi and four languages.

| On staging, from the front door | Ready |
|---|---|
| APK sample (1.2 MB, copied in) | 8.8 s |
| split sample, already in the checkpoint | 14.3 s |
| the `.apks` uploaded from here (2.2 MB) | 15.0 s |

Seen on the way: a Rotate sent while the app was restarting turned the
display to 1200x540 but left the window at 540x1200, so the picture came out
squashed until the next turn. `server.py` follows the window from apksim's
`display-changed` line, and none was printed. The reason (COS-409): the
`rotate` waited for the control socket and reached the new run as it
started. apksim turned the display and then failed with `unable to assign
nonce handle: system_server/display_info`. Since 2026-12-20 server.py ignores
Rotate between a run's `DROIDSIM-RUN exit` line and the next run's `resumed`
line. Rotates 0.3, 1.2 and 2 s after a Back that quit the app did nothing, and
one 4 s after turned the app as usual.

## Agents: the screen as text

Tried 2026-12-20 for COS-412, headless on this machine and in the local
session image. apksim's control socket has `dump-views`: JSON of every
window's views, bounds in display pixels. Compose comes through as virtual
views (its accessibility nodes) with `text`, `desc` (content description),
`checked` and `selected`, and a clickable node holds the text of what's
inside it. server.py's `/views` turns that into one line per thing to read
or touch, the way a screen reader merges a node:

| App, first screen | UI | dump-views, pretty / minified | `/views` as the agent reads it |
|---|---|---|---|
| Not a Phone | Compose | 83 / 18 KB | 1.1 KB, 28 lines |
| Now in Android (demo) | Compose | 87 / 16 KB | 0.4 KB, 15 lines |
| Deckard | Compose | 48 / 11 KB | 0.8 KB, 18 lines |
| Privacy Friendly Notes | Views | 26 / 8 KB | 0.2 KB, 7 lines |
| the GL test app | `GLSurfaceView` | 4 / 2 KB | nothing: a screenshot is the only way |

Icon buttons read by their content description (Now in Android's "Search",
"Settings"). A game or GL screen gives one big surface with nothing inside,
so `/views` flags it as a canvas. No Flutter app was tried: none was on disk.

**An agent's task.** Through the front door's MCP endpoint (agent.py), Not
a Phone uploaded with `curl -T`, then its Type and Scroll tests passed in 7
calls with about 5.9 KB of replies in all (~1,700 tokens). One `steps` call
tapped the Type card, tapped the field that card opens, typed and pressed
Enter: each tap is matched against the screen as it is when its turn comes.
After the first look an action answers with what changed; Back to a screen
seen before is diffed against that screen (0.4 KB instead of 1.2).

**Timing, locally.** `/views` 46 ms. An action waits until the app has posted
no frame (`gpu` latches) for 0.4 s, at most 3 s: a tap 0.6–1.1 s all told,
tap + type + Enter in one call 1.3 s. A screen that keeps animating reports
that it was still moving.

**On staging** (a Railway sandbox per phone, driven from this machine
through the London edge): the first look answered 10–13 s after the upload,
the sandbox's boot included; after that a look took ~0.4 s and an action
0.9–1.2 s. The same task passed both tests. A phone counts as ready once
its app answers, which can be before it has drawn anything, so a first look
that finds an empty screen waits up to 5 s for it to fill.

**Claude Code as the agent.** A separate `claude -p` session on Sonnet, with
only the staging endpoint (`--mcp-config`) and `curl`, was told to run Not a
Phone and pass Type and Scroll. It found the tools, uploaded with the
command start_phone gave, used `type` with `into` and `enter`, flung the
list with one `steps` call of eight swipes, read the counts (2 PASS) and
stopped the phone: 9 apk-stream calls, 60 s, $0.24, most of it Claude
Code's own context. It sent Back and a tap on the screen Back leads to as
two parallel calls, which can arrive in either order; calls on one phone now
run one at a time, and a tap whose label isn't there yet, while another call
waits, lets that call go first and tries again.

**Seen on the way.** Right after an install the socket answers before the
app's main thread can, and `dump-views` says `no main looper (not an app
process)` for a moment; `/views` retries. Every request on the socket puts
an `I droidsim-ctl: request: ...` line in logcat, a dozen per action, so
`/logcat` leaves that tag out (`droidsim-ctl:S`).

## A ceiling on what one phone costs

Tried 2026-12-20 in staging sandboxes (COS-414), before opening the front
door to anyone. The daily budget counts phone-hours, not dollars, and an
uploaded app could use the sandbox's whole 8 vCPU and 8 GB and send without
limit at $0.05/GB. Until then everything in the sandbox ran as root, so no
cap set inside it would have held.

**What the sandbox kernel offers.** cgroup v2 with cpu, cpuset, memory, io and
pids controllers, and nftables, but no traffic control at all (`tc qdisc`:
"Operation not supported", no `NET_SCH_*` in `/proc/config.gz`) and no nft
`limit` or `quota` ("No such file or directory" on load). Counters and
`meta skuid` work. Railway keeps a table of its own, `railway_idle`, which
counts what leaves eth0 to tell when a sandbox is idle. DNS is `fd12::10`;
the private network is `fd12::/16`.

**How it is held** (`session/limits.sh`, run as root before `start.sh`): the
app runs as the user `phone` with `setpriv --no-new-privs`, in the cgroup
`/sys/fs/cgroup/app`; Xvfb, server.py and ffmpeg stay root and outside it.
The Android CLI's `~/.android` (~1 GB) moves to the user's home in the
checkpoint (`limits.sh prepare`, 0.2 s), and a copy of the launcher goes in
`/usr/local/bin`.

| Tried as `phone` | What happened |
|---|---|
| 8 busy processes for 6 s | 12.18 s of CPU: 200%, the 2 vCPU cap |
| 5 GB of memory | killed at 3072 MB; the app's group goes with it and start.sh's loop starts the app again |
| `nft flush ruleset`, writing the cgroup's `cpu.max`, moving to another cgroup, `sudo` | refused |
| reading server.py's environment (the stream token) | refused; the app doesn't get the token either |
| 169.254.169.254, 10.0.0.1, `fd12::10:80`, port 25 | refused at once; DNS and HTTPS out work |
| UDP flood, 4 threads, 60 s | 37 MB through: the 20 MB start, ~3 MB before the first look, ~14 MB at a reopen, then held |

Sending is held by a loop that reads the app's counter five times a second
and drops its packets while it is past 20 MB plus 125 kB/s (1 Mbit/s) since
the start; it reopens once the allowance catches up. One thread sends ~40
MB/s from a sandbox, so what slips past between two looks is a few MB to
~15 MB. A 10-minute phone sends at most about 110 MB (half a cent). Checked
once a second, the first try let 42 MB out before it shut. The loop costs
0.3% of a vCPU.

The worst a phone can then cost an hour: ~2.5 vCPU (the app's 2 and the
stream's encoder) $0.14, ~4 GB with cache $0.11, the app's 1 Mbit/s $0.02
and the stream's 2 Mbit/s cap $0.05: about $0.32. A phone still started in
10 s (one APK) and 15 s (a split set) on staging, as before.

**Offline phones.** With the caps in, the front door starts a phone for
anyone, but without the password or an agent key the app's packets on eth0
are all refused, DNS included (`APP_ONLINE=0`). As the app's user on
staging: HTTPS fails at once, a lookup gives "Temporary failure in name
resolution", UDP to 1.1.1.1 gives EPERM. The VM's own vsock services (ports
3000 and 4000, Railway's) are out of reach too: an `AF_VSOCK` socket can't
even be made ("Address family not supported"). The app still starts and
runs the same; the page says "No internet on this one."

**Uploads need the password (COS-426).** Since 2026-12-20 only a sample
starts without the password or an agent key. A review that day found the
front door easy to knock over with an upload. Python's `zipfile` keeps every
entry of a zip's directory in memory: a 54 MB zip of a million empty entries
took 516 MB, so about 5 GB at the 512 MB limit. `universal.apk` is unpacked
with no size cap. And the limits are checked before the body is read, so
uploads sent together all pass them. None of that is fixed: a stranger's
upload is refused before its body is read, and whoever has the password is
trusted. The same goes for what an app could try from inside its sandbox
(Xvfb, ffmpeg and server.py run as root beside it): a stranger's code no
longer runs there, only the samples.

**The visitor's address.** Railway's edge sends `X-Real-IP` and
`X-Forwarded-For: <visitor>, <edge>` and replaces both whatever the visitor
sends (an echo server in a sandbox, with forged headers, 2026-12-20). The
edge's own address changes from one request to the next (152.233.29.3, .5),
so keying on the last entry counted every request as a new visitor; the
front door reads `X-Real-IP`.

## A faster start

Tried 2026-12-20 on staging (COS-398). A visitor waited 10-11 s from asking
for a phone to a phone that answers: ~3 s for the sandbox to boot and take
an exec, then ~7 s for the app, nearly all of it reading a cold disk.

**The disk.** A sandbox booted from the checkpoint reads its disk at ~100
MB/s with one reader, whatever the block size, and at 400-550 MB/s with
16-32 readers. It's waiting on each request, not short of bandwidth. The
same 700 MB took 1.1 s on one box and 6.2 s on another, so every time below
spreads.

**What a start read.** On a fresh boot, start.sh to `/display` took 7.0-8.3
s; on the same box again, with everything in the page cache, 2.9 s. After
one cold start the page cache held 1.1 GB (`mincore` on every file):

| What | Read | Why |
|---|---|---|
| WebView | 191 MB of webview.apk, and 186 MB written | droidsim unpacks libwebviewchromium.so into `~/.apksim/cache/webview` on its first start; no app had ever started in the checkpoint, so every phone did it again |
| `python3` | 132 MB | on the sandbox's PATH it is a mise shim, a 216 MB binary, and start.sh and server.py ran through it |
| Mesa (libLLVM, libgallium) | 133 MB | llvmpipe |
| The Android CLI's JVM | 77 MB | `android` runs `~/.android/bin/android-cli`, which loads the JRE in `cli/bundles` in-process (libjvm, modules, main.jar) on every call |
| The apksim pack | ~250 MB of 705 | framework.jar, libhwui, libart, ICU, fonts. The old warm-up read all 705 MB, the WebView too, one file at a time |

**What changed.**

- The checkpoint is saved after a phone has started in it
  (`spike/railway/warm.sh`, run by refresh.sh and setup.sh): droidsim's
  caches are on its disk (the unpacked WebView, a font map, Mesa's shaders,
  the time zones; 183 MB). A start then reads 660-710 MB and nothing of the
  WebView, and droidsim's own `since_start_ms` to first content went from
  4.9 s to 3.3 s on a cold disk.
- warm.sh then drops the page cache, sets every atime to 0, starts a phone
  again, and lists the pages it read, in the order it first opened each
  file (relatime stamps the first read): `/app/prefetch.list`, ~708 MB in
  ~1,000 runs, with ffmpeg's libraries (it also encodes a second, as the
  first viewer's ffmpeg does). The front door's first exec starts
  `session/prefetch.py`, which reads the list 32 at a time: 1-3 s on a
  fresh box (6.2 s once), mostly before the app needs it.
- start.sh: no fixed `sleep 1` (it waits for Xvfb's socket), `/usr/bin/python3`
  instead of the shim, the landscape profile written in the background.
  server.py looks for the app's socket every 50 ms, not 500. In podman on
  this machine a phone now answers 0.6 s after the container starts (2 s
  before).
- The front door makes three CLI calls in a row instead of six: create, the
  first exec (the prefetch, which is also the wait for the boot), and one
  exec that copies the APK in and starts the phone. Finding the URL runs
  beside them. One CLI call from the front door takes ~0.6 s.

**Times**, the notaphone sample (1.2 MB) through the staging front door, one
phone at a time:

| | Ready | First keyframe |
|---|---|---|
| Before | 10.2, 11.2 s | |
| Now | 4.3-8.0 s, most 4.8-6.2 (8 starts) | 0.6-0.7 s after ready |

The first keyframe is timed with a WebSocket client on this machine; the
player's decode adds milliseconds. The first phone after a refresh took
16.8 s once, maybe a newly saved checkpoint coming in slow; not seen again.

**Routes that didn't make it.**

- *A spare: a sandbox booted and prefetched ahead.* A phone that takes one
  skips the boot and the cold disk: ready in 1.8-2.4 s (20 starts), first
  keyframe 2.9-3.0 s. But it has to be a running sandbox, and one holds
  ~1-1.6 GB (the OS and the page cache): ~$20-30 a month each at sandbox
  rates, for nobody. Costa: not above a dollar a month. The code (a pool
  in backends.py, `SPARE_PHONES`) is in commit 5dbcddd, reverted after it.
- *A sleeping spare, or one with the app running.* A checkpoint, a fork and
  sleep all keep only the disk, and a sleeping sandbox boots again when
  woken: 2.7 s, onto a cold disk (prefetch 3.1 s). No faster than a new one.
- *Booting from a registry image* (tried with a public one,
  `eclipse-temurin:21-jdk`, through the API). Its disk is fast, 700-900
  MB/s from one reader, but the sandbox takes ~5 s to take its first exec,
  against 2.4-3.5 s from the checkpoint: more than the prefetch still
  costs.
- *Calling droidsim's engine without the CLI.* On a warm box the CLI's JVM
  takes ~0.4 s before it starts `apksim_engine`, and 77 MB of the list are
  its. Skipping it means writing droidsim's `launcher.conf` ourselves: tied
  to the CLI's internals, for 0.4 s.

**aglose/apksim**, another APK runner (Robolectric and its own runtime, not
related to droidsim), has a Cloud Run playground that scales to zero and
reaches a first frame in 4-8 s. Its speed is its own engine's: a pre-booted
JVM and caches of what the last launch loaded, neither of which reaches a
closed binary like droidsim. The two patterns that carry over are here:
start the app once before saving the image, and (dropped for cost) keep one
booted ahead.

## A phone on a GitHub runner

Tried 2026-12-20 for COS-428, the first step of agents testing an app in
someone's own pipeline (COS-427): the session image, built and run by
`spike/runner/phone.sh` on a standard `ubuntu-latest` runner, with no front
door and no Railway. It worked unchanged.

| | GitHub runner | this machine |
|---|---|---|
| Machine | 4 cores (Xeon 6973P-C), 15.6 GB, Docker 29.4.2 | 24 cores, 62.7 GB, podman |
| Image build | 78.9 s, nothing cached | 0.4 s, cached |
| Container start to first screen | 10.5 s (the server answered at 8.0 s) | 1.9 s |
| A look (`/views`) | 0.02 s | under 0.01 s |
| A tap, settle included | 0.52 s | 0.5 s |
| A screenshot | 0.04 s, 25 KB | the same |

The whole job took 96 s, 79 of them the build, so a ready-made or cached
image is what would make it quick (COS-429). Not a Phone's Touch test drew
correctly on the runner's llvmpipe. Only a Compose app was tried there: the
image is Debian trixie, whose Mesa crashes Flutter (see the survey).

### The APK after the phone starts

COS-429, the same day. A phone built with no app waits; `PUT /apk` gives it
one and answers once the app is up. So the image is the same for every app,
and the phone can start before the APK is built, as a `services:` container
does. On the runner the phone was started in one step and given Not a Phone
(1.2 MB) in a later one:

| | GitHub runner | this machine |
|---|---|---|
| Image build, no app in it | 81 s, nothing cached | 0.4 s, cached |
| `docker run` until it returns | 8 s | 0.4 s |
| Upload until the app is up | 2.4 s | 1.6 s |
| Upload until the first screen is read | 2.8 s | 2.1 s |
| The same upload again (replaces the app) | not tried | 2.2 s |

With the phone already running, the app's part is under 3 s; the other 89 s
are the image, which is still built on the runner. A `services:` container
needs an image the runner can pull, and none is published: the Android CLI
is under the Android SDK licence, whose clause 3.4 forbids redistributing it
(COS-429 has what was found). The workflow's `service` job is that variant,
run only when given an image, and has not run on GitHub.

A file apksim can't start is refused with apksim's reason ("not a readable
APK: AndroidManifest.xml is empty or truncated") in 1.8 s, and the phone
waits for another. A phone that started with its app, as every front door
phone does, refuses the upload (409).

## One agent, one charter

COS-431, 2026-12-20. `qa/test.sh` gives one agent (Claude Code on Sonnet,
with only the phone's tools) a charter and a phone and writes `report.json`.
Tried on this machine with the stability charter, Not a Phone in the local
session image, 8 minutes allowed:

| | Time used | Tool calls | Cost | What it reported |
|---|---|---|---|---|
| The first run's prompt (COS-427), three agents | 1 to 3 min | not counted | $0.11 to $0.33 | Throw's crash, called deliberate; real oddities under "not bugs" |
| A clock on every tool answer, "use all of it" | 2 min 36 s | 46 | $0.31 | Throw and Freeze with their traces, three oddities as bugs |
| The same, and "don't report before 7:00" | 7 min 17 s | 172 | $1.19 | The same two, three other oddities |
| That prompt on a GitHub runner | 7 min 11 s | 168 | $1.07 | The same two, three oddities |

**On a GitHub runner** (run 50660563920, a one-charter workflow since
folded into `qa.yml`): 9 min 8 s for
the whole job, 85 s of it the image build and 7 min 15 s the agent's step,
Claude Code's install included. 192 tokens in, 16,808 out, 5.05 M read from
the cache and 98 K written to it. The report is the run's artifact.

**An agent has no clock.** Told it has 8 minutes, it stops when it feels
done. So `mcp/phone_mcp.py` ends every answer with the time used
(`PHONE_MINUTES`). That alone wasn't enough: the agent read "2:19 of 8:00
used", wrote "the rest is covered" and reported, with two screens unopened
and listed as not covered. A floor in the prompt ("don't write the report
before the clock says 7:00", and nothing in not_covered because you chose to
stop) was: it reported at 7:00 on the clock, and what it left out it couldn't
do (two fingers, a camera).

**Time is what costs.** Nearly all the tokens are the conversation read back
from the cache on each turn (5.4 M of them in the long run), and the cost
followed the turns: 3.8 times as many, 3.8 times the money, about $0.007 a
turn in both. The extra five minutes bought a second pass (each crash pressed twice,
resize and dark mode in the middle of things) and one new low-confidence
finding, and lost one the short run had. On an app this small the short run
is the better buy; `MINUTES` is the dial.

**Crashes and doubts.** The prompt says a crash or ANR is always a bug with
its trace quoted, even when the app says it's on purpose, and that an oddity
is a bug with a confidence, not something to drop. Both runs then reported
Throw (`NumberFormatException: For input string: "seventeen"` at
`Integer.parseInt`) and Freeze (`ANR in dev.apkstream.notaphone`, at
`SystemClock.sleep`), each marked as announced by the app, and filed their
doubts as low or medium: Touch's progress lost on rotate, Motion's count
stuck at 14, the Type test passing without Enter.

**Where it runs.** In an empty folder, so the agent doesn't read a repo's
CLAUDE.md (ours describes the Crash test). `--json-schema` makes Claude Code
answer in the report's schema; `report.py` checks it again, for agents that
aren't Claude Code.

**Three minutes is the default** since the same day: on this machine the
stability charter then took 2 min 16 s and $0.25 and still reported both
crashes with their traces. Enough to see whether the idea works; `MINUTES`
buys a second pass.

## Three agents, one comment

COS-432, 2026-12-20. A workflow (now `qa.yml`) runs the three charters at once, a runner
and a phone each, and `qa/merge.py` makes one pull request comment of their
reports (run 50662560263, on pull request 1, a test one):

| | features | layouts | stability |
|---|---|---|---|
| Agent's time, of 3 min | 2 min 25 s | 2 min 10 s | 2 min 16 s |
| Turns | 64 | 84 | 52 |
| Cost | $0.28 | $0.39 | $0.28 |

The run took 4 min 36 s from start to comment, about 4 minutes a job (the
image build is 85 s of each), and $0.94 in all. Ten bugs came in and seven
went out: Throw's crash from all three, Touch's progress lost on a
configuration change from two, Scroll's counter from two. This time two
agents found what the first run's agents had filed under "not bugs": Scroll
says there is no battery while the Battery test finds one, and Scroll's
header stops at part 30 of 42. Nobody pressed Freeze in three minutes.

**Which bugs are the same**, with no model. A crash by its root exception
(the last "Caused by", with its message) or a stack frame in common: agents
quote different frames of the same trace, one the outer exception's and one
the cause's, so the top frame alone would have kept them apart. Anything
else by the words of its title and what happened, rare words counting for
more. On three real reports of the same app the same bug scored 0.14 to 0.30
and different bugs 0.06 or less; the line is at 0.12. A handful of reports
is all that number rests on. It leans towards two entries, and a merged
entry keeps every agent's own title.

**One comment.** A stub agent's run wrote the comment ("no bugs", what was
covered); the real run after it rewrote the same comment, found again by a
marker on its first line.

## QA from one line

COS-433, 2026-12-20. `qa.yml` is the three actions as a reusable workflow,
and `qa-sample.yml` calls it for Not a Phone.

**On this repo.** A pull request that touched `sample/` (pull request 2, a
test one) got its comment with nobody doing anything, 4 min 43 s after it
opened: three agents, nine bugs after merging (run 50663754785).

**From another repo.** A private scratch repo (`apk-stream-scratch`) calls
`CostaFot/apk-stream/.github/workflows/qa.yml@main` with an app that isn't
ours: a build job fetches Privacy Friendly Notes from F-Droid and uploads it
as an artifact, one charter is ours and one is a file of its own, and there
is an instructions file. A pull request there got its comment from two real
agents, 4 min 21 s after the run started (run 50664998506, second attempt;
the first had a mistyped credential): two bugs, one of them the drawer's
category counts, reported by both agents in different words and listed once.
The same app, charter and instructions with a real agent on this machine: 2 min 3 s, 53 turns,
$0.21. It made a text note and a checklist, edited, deleted and restored
them, and reported three low-confidence oddities (the drawer's "Default 0/2"
count, "Convert to checklist" doing nothing it could see, swipe-to-delete
asking in one direction only). A Views app, where Not a Phone is Compose.

**A called workflow has no files.** On the runner there is only the
caller's repo, so `qa.yml` checks its own repo out beside it
(`.apk-stream/`) and uses the actions from there. `job.workflow_repository`
and `job.workflow_sha` say which repo and commit that is; they came out
right for a local call and from the scratch repo. GitHub Enterprise Server
doesn't have them (its docs say so), so there `tools` names the mirror.

**What it still fetches at run time**, for the Enterprise case: Debian
packages and Google's Android CLI while the image builds (not with `image:`,
an image of one's own), Claude Code from npm when the runner has none, and
GitHub's checkout and artifact actions. Not tried on an Enterprise server.

## Not yet known

- Latency from other places and to other regions: one route was measured
  (London edge, Netherlands sandbox), above.
- Real games: Unity/Unreal/Godot/libGDX builds with x86_64 libs (F-Droid's
  games are SDL, Flutter and plain Android views), Vulkan-only games (no
  Vulkan in apksim), audio.
- Play Store APKs: how many are ARM only, and how many need Play Services.
