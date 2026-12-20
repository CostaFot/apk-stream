# apk-stream — agent notes

A BrowserStack-style idea: upload any APK, use it in a browser tab. Google's
apksim (the hidden `android apksim` command in the Android CLI) runs the app as
a plain Linux process, no VM; we capture its screen, stream it, and send touches
back. Exploration stage.

Read `spike/FINDINGS.md` before changing direction: every measurement so far
(frame rates, CPU and RAM per player, latency, costs) is there.

## Board and hosting

- Issues for this repo go in the Linear project **apk-stream** (team COS),
  with the area label `android`; the `board` skill has the commands. The open
  ideas are there. Follow-ups become issues there before the session ends.
- Phones run in Railway sandboxes (Railway project `apk-stream`, checkpoint
  `apk-stream-session`; numbers in FINDINGS.md). Hosting is otherwise open
  (COS-395 compares hosts). Deploy nowhere but Railway without asking.

## Layout

- `session/`: one player's session as a container image. `start.sh` runs Xvfb
  and the app in a window; `server.py` serves the page and a WebSocket (H.264
  out, one frame per message; input and ping in), and follows the window when
  the app turns (`size` messages), and sets the tilt and location again when
  the app restarts or the display turns; `player.html` decodes with
  WebCodecs, has Back, Rotate, Dark mode, Tilt, Location and Screenshot, and
  the latency probe. `app.apk` is gitignored: copy one in.
  A split APK set mounted at `/app/parts` (base named `base.apk`) runs
  instead; `start.sh` installs it through apksim's adbd. On Railway,
  `limits.sh` runs first as root: the app runs as the user `phone`, held to
  2 vCPU, 3 GB and 1 Mbit/s sent on average, with no mail ports and no
  private network (FINDINGS.md, "A ceiling on what one phone costs").
- `frontdoor/`: the page that takes an APK or a split APK set (`.apkm`,
  `.xapk`, `.apks`) and starts a phone for it. `frontdoor.py` is the server
  (upload, checks, picking a set's parts, sessions, the idle reaper);
  its `SAMPLES` lists apps the page offers to run without an upload (Not a
  Phone, one APK) and hidden ones that start only by ID (Not a Phone as a
  split set, for testing the split install), all in `frontdoor/samples/`; a
  split set runs from the checkpoint, where `refresh.sh` puts it);
  `backends.py` holds the one `start()` call, for podman here or a Railway
  sandbox per player; `index.html` is the page (with Costa's Umami, website `apk-stream`,
  `10f62f4e-53ec-474f-87e4-1dcdc5ef4409`, counting only
  apk-stream.costafotiadis.com, every `/s/<id>` folded into `/s/` by
  `umamiPage`); `og.png` its share image (Not a Phone's
  screen from a staging sandbox, not this machine, which would show its CPU). `agent.py` is the MCP
  endpoint at `/mcp` for other people's agents (COS-412): start a phone,
  read its screen as text (server.py's `/views`, from apksim's
  `dump-views`), tap, type, swipe, batched steps, screenshot, logcat. Keys
  in `AGENT_KEYS` (`name=key,...`) are optional: a key gets phones with
  internet, no key gets offline ones, like the page without the password.
- `sample/`: Not a Phone, our own sample app (Compose, release build): a
  hardware test for a phone that isn't there. Sixteen tests show what the
  stream does (touch, scrolling, typing, Rotate, Dark mode, animation, GL,
  the latency probe) and say what it can't do yet (tilt, location, sound,
  two fingers, a camera); a test that can tell passes by itself once the
  player can do it. `sample/build.sh` builds the APK and the split set into
  `frontdoor/samples/` (the set's parts picked by the front door's own code);
  commit those with the source.
- `assets/screenshots/`: the README's pictures. The `<!-- shot: -->` comment
  above each one in `README.md` says how it was made (real ones from
  staging, never this machine).
- `spike/`: throwaway exploration. `ctl.py` is the control-socket client;
  `serve.py` the first screenshot-based stream; `measure.py`, `encode.py`,
  `capture.py` the measuring scripts; `container/` the no-GPU density tests;
  `profiles/stream.json` a phone layout at half the pixels;
  `testapps/spin` the test app; `railway/` the sandbox setup
  (`setup.sh`), the checkpoint refresh (`refresh.sh`), the scripts they
  put in the sandbox, `staging.sh` (staging on and off) and `try.sh` (a phone
  on staging); `survey/` runs a
  batch of APKs (F-Droid's, picked by `pick.py`) and records which start.

## Running

```bash
cp spike/testapps/spin/app/build/outputs/apk/debug/app-debug.apk session/app.apk
podman build -t apk-stream-session session/
podman run --rm -p 127.0.0.1:8080:8080 -e STREAM_TOKEN=local apk-stream-session
# open http://127.0.0.1:8080/?t=local
```

The front door, with phones in podman here (needs the image above) or in
Railway sandboxes (needs the Railway CLI logged in and the
`apk-stream-session` checkpoint from `spike/railway/setup.sh`):

```bash
python3 frontdoor/frontdoor.py                      # http://127.0.0.1:8000
BACKEND=railway RAILWAY_PROJECT=c10f0f4e-758b-45ff-b493-8bd29fa8ff36 python3 frontdoor/frontdoor.py
```

Ctrl-C stops every phone it started. Locally, with no `FRONTDOOR_PASSWORD`,
every phone is online and there are no per-address limits.

It also runs as the Railway service `frontdoor` in the apk-stream project,
at https://apk-stream.costafotiadis.com (since 2026-12-20: a CNAME
`apk-stream` → `3cuscuuj.up.railway.app` and a `_railway-verify.apk-stream`
TXT at Porkbun, which hosts the costafotiadis.com zone; the blog's
`AGENTS.md` keeps the zone's table). The generated
`frontdoor-production-3d86bcf8.up.railway.app` still works; keep it, as
agents set up before the move point their `/mcp` at it. The page builds its
links (`og:url`, the share image, the MCP address in the FAQ) from the
request's host, so either address gives the right ones. The service
follows `main` on GitHub: a push that changes `frontdoor/` deploys it
(root directory `/frontdoor`, watch path `/frontdoor/**`). The phones run
from the checkpoint instead, and a push that changes `session/` or
`frontdoor/samples/` refreshes it: the
GitHub workflow `checkpoint.yml` runs `spike/railway/refresh.sh` (about 25 s),
which copies the files in, saves the checkpoint and checks a fresh boot of
it. `/app/checkpoint-commit` in a phone says which commit it runs. The
workflow needs the repo secret `RAILWAY_TOKEN`, a project token for
production. Every deploy ends running phones (`SWEEP_ON_START`). To deploy
uncommitted work for a test:

```bash
railway up frontdoor --path-as-root --service frontdoor --detach
```

Anyone may start a phone (COS-414), but its app gets no internet unless
the page is given `FRONTDOOR_PASSWORD` or an agent uses a key from
`AGENT_KEYS`: nearly every way to abuse a phone goes through its network,
and an offline phone can only draw for the person who started it. Offline
phones are limited per address (`IP_PHONES` 1 at once, `IP_MINUTES` 30 a
day, from `X-Real-IP`, which Railway's edge sets); each phone's address, app
and network go in the service log, for abuse reports. The service also
needs `RAILWAY_TOKEN`, a project token for the production environment, which
its Railway CLI uses to make sandboxes. Costa sets the password and the
token; never put either in the repo or a chat. `MAX_PHONES=5` caps
phones at once and `SWEEP_ON_START=1` destroys every sandbox in the
environment when it starts, so don't keep hand-made sandboxes there while it
redeploys.

What bounds the bill: each phone's app is held to 2 vCPU, 3 GB and (online)
1 Mbit/s sent (`session/limits.sh`), about $0.32 an hour at worst; a phone
lasts at most `MAX_MINUTES` (10), and all phones share `DAILY_PHONE_HOURS`
(4) per UTC day, counted from a phone being asked for until it stops. Past that, nothing starts and running phones stop;
the page's header counts the time down. Railway's own spend limits are
per workspace, and its hard limit ($50) would take every project offline,
the website and analytics included. The day's counts (the total and each
address's minutes) are written every few seconds to `usage.json` on the
service's volume, mounted at `/data`, so a redeploy carries them over. A
service with a volume has a few seconds of downtime on each deploy, as
Railway never runs two deployments on one volume. Without a volume
(`RAILWAY_VOLUME_MOUNT_PATH`) or `USAGE_FILE`, the counts are in memory and
a restart resets them.

`APP_EXTRAS` sets the launch extras (default `--es mode probe`, the black
screen that turns white while touched, which "Measure latency" needs; the
button shows only with `&probe=1` in the player's URL);
`-e APP_EXTRAS="--ei fps 30"` runs the GL load instead. `FPS=60` captures
faster.

The test app (`spike/testapps/spin`, build with `./gradlew :app:assembleDebug`)
has three modes by launch extra: default GL (400 triangles; `--ei fps N` caps
it like a game), `--es mode compose`, `--es mode probe`.

apksim directly: `ANDROID_CLI_APKSIM=1 android apksim -- APP.apk --headless
--instance NAME`. Its own docs are the best ones: `android apksim -- help` and
`-- help COMMAND`.

### Staging

Test a change on staging before it goes to `main`. Staging is off unless
someone is working on it (Costa, 2026-12-19): `staging.sh up` before testing,
`staging.sh down` after, so its URL serves nothing the rest of the time. The
Railway environment
`staging` in the same project is a copy of production: its own `frontdoor`
follows the `staging` branch, and
its own `apk-stream-session` checkpoint (checkpoints belong to an
environment), which `checkpoint.yml` refreshes on pushes to `staging` with
the repo secret `RAILWAY_TOKEN_STAGING`. Its service has `MAX_PHONES=2`,
`DAILY_PHONE_HOURS=2`, a project token for staging in `RAILWAY_TOKEN`, and a
test password of its own, kept with the URL in `.env.staging` at the repo
root (gitignored; never production's password). Its `SWEEP_ON_START` only
reaches staging's sandboxes.

```bash
git push origin HEAD:staging                     # refreshes staging's checkpoint for session/; deploys frontdoor/ (and so switches it on)
spike/railway/staging.sh up                      # deploy the staging branch's latest commit
spike/railway/try.sh APP.apk                     # or try.sh --sample notaphone-split; prints the /s/<id> page to open
spike/railway/staging.sh down                    # when done: removes the deployment and any phones left
git push origin HEAD:main                        # once it works on staging
```

The phone lives while its `/s/<id>` page is open (that page's polling is the
heartbeat). `RAILWAY_ENVIRONMENT=staging spike/railway/setup.sh` rebuilds
staging's checkpoint whole. Agents test on staging, never on production:
they don't sign in to production with Costa's password.

## Gotchas

- The control socket (`~/.apksim/run/<instance>/control.sock`) takes a text
  line and answers `OK <n>\n` plus n bytes. It serves one connection at a
  time: a second client hangs until the first disconnects. Share one.
  server.py holds it from the moment the app's window opens, so in a running
  session a second client (`spike/ctl.py`) hangs: go through the page.
- Never drive a stream through `android apksim -- screenshot`: each CLI call
  costs ~430 ms of start-up. Talk to the socket.
- `screenshot` is PNG only and takes ~106 ms on a busy game frame. Fine for
  ordinary apps; games need the window route (Xvfb + ffmpeg `x11grab`).
- `--renderer software` covers Android's UI only. An app's own GL goes to the
  host's EGL, which here is the RTX 3080. To see what a GPU-less box does, use
  the containers (no `/dev/dri`, Mesa llvmpipe).
- APKs need x86_64 native libraries.
- Don't set `SDL_VIDEODRIVER`: it reaches the app, and a game's own SDL quits
  with "x11 not available". `DISPLAY` alone is enough for apksim.
- Keep `GLIBC_TUNABLES=glibc.rtld.execstack=2` where apps run: without it
  glibc 2.41+ won't load older Flutter builds' `libapp.so`.
- Debian trixie's Mesa (25.0.7) llvmpipe segfaults under Flutter's Impeller;
  Railway's Ubuntu 26.04 Mesa (26.2.4) is fine. Local Flutter crashes in
  `libgallium` are this, not apksim.
- Measure CPU machine-wide from `/proc/stat`; `podman stats` under-reports.
- Docker needs root on this machine; use rootless podman.
- Railway sandboxes: `railway sandbox exec` passes stdin through (use it to
  copy files in) and waits for it to close, so give it `/dev/null` when there
  is nothing to send, `--detach` included. Flags like `-p`/`-e` go before
  `--`; after it they become part of the command. A command that leaves
  something running must background only that one process (`a; b &`, not
  `a && b &`), or exec never returns. `pkill -f` patterns must not match the
  exec'd command line itself, or the command kills its own shell.
- After changing anything in `session/`, rebuild the podman image; the
  Railway checkpoint follows on the push to `main`, or by hand with
  `spike/railway/refresh.sh`. That copies files only: a package change in
  `session/Dockerfile` needs `setup.sh`'s apt line run in the checkpoint too.
  A split-set sample in `frontdoor/samples/<name>/` goes in at
  `/app/samples/<name>` the same way; one kept out of git goes in by hand
  (create a sandbox from the checkpoint, copy it in, checkpoint again).
- apksim resizes its window only for `rotate` on the control socket; when an
  app asks for landscape itself, the window stays portrait and the turned
  display is letterboxed in it. server.py moves and resizes the window itself
  (top left, the display's size) from the `DROIDSIM-RUN` lines in
  `/tmp/app.out`. An app that takes a turn itself (`relaunched=0`) keeps
  drawing at the old size, so one that asks for landscape at launch is
  started again on its side (FINDINGS.md, "Rotation and dark mode").
- On Railway the app runs as `phone`, not root (`session/limits.sh`): its
  `~/.android` is `/home/phone/.android` (root's is a link to it), its
  control socket is under `/home/phone/.apksim`, and anything of the app's
  (`android`, `adb`) goes through `as_app` in `start.sh`. A sandbox has no
  `tc` and no nft `limit`/`quota`; sending is held by `limits.sh hold`.
- `android apksim -- install` takes one APK; a split set goes in through
  `apksim -- adbd` and `adb install-multiple`. Merging the parts into one
  APK would mean re-signing it, which breaks Maps keys and Play Integrity.
