# apk-stream — agent notes

Upload an APK, use it in a browser tab. apksim (the hidden `android apksim`
command in the Android CLI) runs the app as a plain Linux process, no VM; we
capture its window, stream it as H.264 and send touches back. Live at
https://apk-stream.costafotiadis.com, one Railway sandbox per phone.

`spike/FINDINGS.md` has every measurement (frame rates, CPU and RAM per phone,
latency, costs) and why things are the way they are. Read it before changing
direction.

## Board

Issues go in the Linear project **apk-stream** (team COS), label `android`;
the `board` skill has the commands. Follow-ups become issues there before the
session ends.

## Layout

- `session/`: one phone, as a container image.
  - `start.sh` runs Xvfb and the app in a window, restarting it when it
    exits, on `/tmp/profile.json` once server.py has written one (the
    screen as it was). A split APK set mounted at
    `/app/parts` (base named `base.apk`) is installed through apksim's adbd
    instead of `app.apk` (gitignored: copy one in). With neither, the phone
    starts empty and waits for an upload (`PUT /apk`, below).
  - `server.py` serves the player and a WebSocket: H.264 out, one frame per
    message; input and ping in. It follows the window when the app turns or
    the screen changes size (`size` messages), keeps the new size for the
    next restart, and sets tilt and location (or a walk) again when the app
    restarts or the display turns. It sends the app's log to every viewer as
    it comes (`AppLog`): I and up from apksim's stderr, which start.sh keeps
    in `/tmp/app.log` across restarts (the only place a crash's trace
    outlives the app), D and V from the running app's buffer, polled once a
    second while a viewer is connected, and a line for each run's end from
    `/tmp/app.out`. `/logcat` serves the same. `/views` is the screen as text (apksim's
    `dump-views`). `PUT /apk` (`curl -T app.apk`, the token as for the rest)
    gives a phone that started with no app its APK, or replaces the last
    upload, and answers once the app is up; a phone started with its app
    refuses it, so the front door's phones do. One APK, not a split set.
  - `player.html` decodes with WebCodecs: Back, Rotate, Size (presets, dp,
    or the front door's corner to drag), Dark mode, Tilt, Location (and a
    walk in circles), Screenshot, Restart, Logcat (a sheet over the screen,
    like Size), and the latency probe
    (`&probe=1`).
  - `prefetch.py`: on Railway, the front door's first exec in a new
    sandbox starts it; it reads what a start reads from the cold disk
    (`/app/prefetch.list`, made by `spike/railway/warm.sh`), 32 reads at a
    time, while the APK travels.
  - `limits.sh` runs first as root on Railway: the app runs as the user
    `phone`, held to 2 vCPU, 3 GB and 1 Mbit/s sent on average, with no mail
    ports and no private network.
- `frontdoor/`: the site.
  - `frontdoor.py`: upload, checks, picking a split set's parts, sessions,
    limits, the idle reaper. Its docstring lists every setting and default.
    `SAMPLES` are the apps offered without an upload, from `samples/`: Not a
    Phone (one APK), and Not a Phone as a split set, hidden, started only by
    ID, for testing the split install. A split sample runs from the
    checkpoint, where `refresh.sh` puts it.
  - `backends.py`: the one `start()`, for podman here or a Railway sandbox.
  - `agent.py`: the MCP endpoint at `/mcp` for other people's agents:
    start_phone and stop_phone, which phone a call means, keys, limits and
    the heartbeat. The tools that work on a phone are `phonetools.py`'s.
  - `phonetools.py`: an agent's tools for one phone, needing only its URL and
    token: read the screen as text, tap, type, swipe, back, batched steps,
    screen size, rotate, dark mode, screenshot, logcat. Their names and
    arguments (`TOOLS`) are a contract: add, don't rename. It lives here
    because the front door's image is built from this folder alone.
  - `index.html`: the page. Umami website `apk-stream`, counting only the
    custom domain; `umamiPage` folds every `/s/<id>` into `/s/`.
  - `og.png`: the share image, taken from a staging sandbox.
  - `qa.html`: the page at `/qa` (COS-437). It explains the idea, agents
    testing an app on CI, to someone who doesn't get it; it is not the
    workflow's manual and sells nothing, so it names no agent, model or key
    (`<AGENT_API_KEY>`), and its YAML is not for pasting: the README has the
    working one. A stepped scene of a run, why it works now, what's on the
    runner, the device, the markdown files, a real comment, a run's times,
    and the workflow as the testbed. Its pictures are `qa/` (served at
    `/qa/<name>`): Not a Phone's screens from a staging device through
    `/mcp`, and `og.png`, the scene itself. The scene is a re-enactment; the
    numbers are run 50663754785's (pull request 2) and FINDINGS.md's.
    `/qa?at=24` holds the scene at that second, for its picture.
- `mcp/`: `phone_mcp.py`, an MCP server over stdio for one phone that is
  already running, with no front door (`PHONE_URL`, `PHONE_TOKEN`): the same
  tools, for an agent on a CI runner or this machine. `phonetools.py` there
  is a link to the front door's. With `PHONE_MINUTES` every answer ends with
  the time the agent has used.
- `qa/`: agents test the app, one phone and one charter each, and their
  reports become one (COS-431, COS-432).
  - `test.sh`: one agent, for a phone that is already running: builds the
    prompt (`prompt.md`, then the charter), runs the agent command in an
    empty folder with only the phone's tools, and writes `report.json`. The
    agent is Claude Code unless `AGENT` says otherwise; its header says what
    a replacement gets and must leave. 3 minutes by default (`MINUTES`):
    about $0.25 a charter on Sonnet, and the cost follows the time.
  - `charters/`: what to test, one markdown file each (features, layouts,
    stability). A charter can be any file.
  - `report.schema.json`: the report. A contract, like the tool names: add,
    don't rename. `run` (charter, time, turns, cost, tokens) is `report.py`'s,
    which also checks the agent's report against the schema.
  - `merge.py`: several reports as one, a bug that several agents reported
    listed once (crashes by exception or stack frame, the rest by the words
    of title and what happened; its docstring has the rule and `SAME`, the
    threshold). No model. Also writes the pull request comment's markdown.
  - `comment.py`: puts that comment on a pull request, or updates the one
    already there (found by `merge.MARK` on its first line).
- `actions/`: the three blocks as composite actions, plain shell, for a
  workflow here or in another repo: `phone` (builds the session image,
  starts a phone, gives it the APK), `test` (`test.sh`) and `report`
  (`merge.py`, `comment.py`).
- `.github/workflows/qa.yml`: the three actions behind one `uses:` line, a
  reusable workflow for any repo (COS-433): an APK (an artifact of the run,
  or a file) and optionally an instructions file in, one agent per charter
  on its own runner and phone, the pull request comment and the reports as
  artifacts out. It checks its own repo out into `.apk-stream/` beside the
  caller's, because a called workflow has no files on the runner.
  `qa-sample.yml` calls it for Not a Phone on a pull request that changes
  `sample/` or `frontdoor/samples/`, and by hand
  (`gh workflow run qa-sample.yml -f charters='["stability"]'`).
  `CostaFot/apk-stream-scratch` is the same workflow used from
  another repo, on an app that isn't ours (Privacy Friendly Notes, as a build
  artifact, with a charter and an instructions file of its own). Costa keeps
  it as the example: don't delete it.
- `sample/`: Not a Phone, our sample app (Compose, release build). Sixteen
  hardware tests that show what the stream does and say what it can't (sound,
  two fingers, a camera); a test that can tell marks itself. The seventeenth,
  Crash, falls over on purpose (an uncaught exception, or an ANR) after a log
  line at every level tagged `NotAPhone`, for testing Logcat. `sample/build.sh`
  builds the APK and the split set into `frontdoor/samples/` (parts picked by
  the front door's own code); commit those with the source.
- `assets/screenshots/`: the README's pictures. The `<!-- shot: -->` comment
  above each in `README.md` says how it was made. Take them from staging,
  never this machine (it would show its CPU and GPU).
- `spike/`: exploration and ops scripts.
  - `railway/`: `setup.sh` builds a checkpoint from scratch, `refresh.sh`
    copies files into it, `staging.sh` and `try.sh` for staging, and the
    scripts they put in the sandbox. Both run `warm.sh` before saving: it
    starts a phone twice, leaving droidsim's caches (the unpacked WebView,
    fonts, shaders) and `/app/prefetch.list` (`pagemap.py`) on the disk.
  - `survey/`: runs a batch of F-Droid APKs (`pick.py`) and records which
    start.
  - `runner/phone.sh`: one phone with no front door and no Railway, on
    whatever machine runs it (docker or podman): builds the session image
    with no app, starts a phone, uploads Not a Phone to it, prints the screen
    as text before and after a tap, and times each part. With `PHONE_URL` it
    does the same to a phone that is already running.
    `.github/workflows/phone-on-runner.yml` runs it on a GitHub runner, by
    hand: the phone is started in one step and gets its APK in a later one.
    Its `service` job has the phone as a `services:` container, and needs an
    image the runner can pull (none is published: COS-429).
  - `ctl.py` (control-socket client), `measure.py`, `encode.py`,
    `capture.py`, `container/` (no-GPU density tests): measuring.
  - `testapps/spin`: a test app with three modes by launch extra: GL (400
    triangles, `--ei fps N` caps it), `--es mode compose`, `--es mode probe`
    (black, white while touched). Pass them in `APP_EXTRAS`; the image has
    no default.

## Running locally

One phone, no front door:

```bash
cp frontdoor/samples/notaphone.apk session/app.apk
podman build -t apk-stream-session session/
podman run --rm -p 127.0.0.1:8080:8080 -e STREAM_TOKEN=local apk-stream-session
# open http://127.0.0.1:8080/?t=local
```

Or a phone that starts empty and takes its app afterwards (the image built
with no `session/app.apk`):

```bash
podman run --rm -p 127.0.0.1:8080:8080 -e STREAM_TOKEN=local apk-stream-session
curl -T frontdoor/samples/notaphone.apk 'http://127.0.0.1:8080/apk?t=local'
```

The front door, with phones in podman (needs the image above) or in Railway
sandboxes (needs the Railway CLI logged in and the checkpoint from
`spike/railway/setup.sh`):

```bash
python3 frontdoor/frontdoor.py                      # http://127.0.0.1:8000
BACKEND=railway RAILWAY_PROJECT=c10f0f4e-758b-45ff-b493-8bd29fa8ff36 python3 frontdoor/frontdoor.py
```

Ctrl-C stops every phone it started. With no `FRONTDOOR_PASSWORD`, every
phone is online and there are no per-address limits.

apksim directly: `ANDROID_CLI_APKSIM=1 android apksim -- APP.apk --headless
--instance NAME`. Its own docs are the best ones: `android apksim -- help`
and `-- help COMMAND`.

## Production

Railway project `apk-stream`. Deploy nowhere but Railway without asking.

- **Front door**: service `frontdoor`, follows `main` on GitHub (root
  `/frontdoor`, watch path `/frontdoor/**`). Served at
  apk-stream.costafotiadis.com (CNAME and `_railway-verify` TXT at Porkbun;
  the blog's `AGENTS.md` has the zone). The generated
  `frontdoor-production-3d86bcf8.up.railway.app` still works: keep it, older
  agent setups point `/mcp` at it. The page builds its links from the
  request's host, so both give the right ones.
- **Phones**: sandboxes made from the checkpoint `apk-stream-session`. A
  push to `main` that changes `session/` or `frontdoor/samples/` refreshes it
  through `.github/workflows/checkpoint.yml` (`spike/railway/refresh.sh`,
  ~1 min: copies the files in, `warm.sh`, saves, checks a fresh boot). `refresh.sh`
  copies files only: a package change in `session/Dockerfile` needs
  `setup.sh`'s apt line run in the checkpoint too. `/app/checkpoint-commit`
  in a phone says which commit it runs.
- **Secrets**: the repo secret `RAILWAY_TOKEN` (workflow), and on the service
  `RAILWAY_TOKEN` (makes sandboxes), `FRONTDOOR_PASSWORD` and `AGENT_KEYS`.
  Costa sets them; never put any in the repo or a chat.

Every deploy ends running phones (`SWEEP_ON_START=1` destroys every sandbox
in the environment), so don't keep hand-made sandboxes there across a
redeploy. To deploy uncommitted work for a test, from the repo root (add
`-e staging` for staging; the service's root directory is `/frontdoor`, so
`--path-as-root` fails the build with "directory …/frontdoor does not
exist"):

```bash
railway up --service frontdoor --detach
```

### Who gets what

Anyone may start a sample, on a phone with no internet. An upload needs
the page's password or an agent's key from `AGENT_KEYS`, and with either the
app gets internet too: an uploaded app is anybody's code and anybody's zip
file, parsed by the front door, and nearly every way to abuse a phone goes
through its network (COS-426 has the review that led here). Without the
password an upload is refused before its body is read (`_access()` in
`frontdoor.py`, `start_phone` in `agent.py`). Offline phones are limited
per address (1 at once, 30 minutes a day, from `X-Real-IP`, set by Railway's
edge). Each phone's address, app and network go in the service log, for
abuse reports.

A POST or PUT a browser sends for another site's page is refused (its
`Origin` against the `Host`; on localhost the `Host` must be a local name
too), so a page elsewhere can't start phones from its visitors' addresses or
reach a front door running on this machine. curl and agents send no `Origin`
and pass. A connection quiet for 30 s is dropped.

### What bounds the bill

Each phone costs about $0.32 an hour at worst (the `limits.sh` caps). A
phone lasts at most 10 minutes, at most 5 run at once, and all phones share
4 hours a UTC day, counted from asking for a phone until it stops. Past
that nothing starts and running phones stop; the header counts it down. The
day's counts go to `usage.json` on the service's volume (`/data`), so a
redeploy keeps them; the volume costs a few seconds of downtime per deploy.
Railway's own spend limits are per workspace: its hard limit ($50) would
take the website and analytics offline too, so the daily budget is the real
limit.

## Staging

Test a change on staging before it goes to `main`. Agents test on staging,
never production: they don't sign in to production with Costa's password.

Staging is off unless someone is working on it: `staging.sh up` before,
`staging.sh down` after. It's the Railway environment `staging`: its own
`frontdoor` following the `staging` branch, its own checkpoint (refreshed on
pushes to `staging`, repo secret `RAILWAY_TOKEN_STAGING`), `MAX_PHONES=2`,
`DAILY_PHONE_HOURS=2`, and a test password of its own. The URL and that
password are in `.env.staging` at the repo root (gitignored; never
production's password).

```bash
git push origin HEAD:staging         # refreshes staging's checkpoint for session/; deploys frontdoor/ (which switches it on)
spike/railway/staging.sh up          # deploy the staging branch's latest commit
spike/railway/try.sh APP.apk         # or try.sh --sample notaphone-split; prints the /s/<id> page to open
spike/railway/staging.sh down        # when done: removes the deployment and any phones left
git push origin HEAD:main            # once it works on staging
```

A phone lives while its `/s/<id>` page is open (that page's polling is the
heartbeat). `RAILWAY_ENVIRONMENT=staging spike/railway/setup.sh` rebuilds
staging's checkpoint whole.

## Gotchas

- The control socket (`~/.apksim/run/<instance>/control.sock`) takes a text
  line and answers `OK <n>\n` plus n bytes. It serves one connection at a
  time; a second client hangs until the first disconnects. server.py holds
  it from the moment the app's window opens, so in a running session
  `spike/ctl.py` hangs: go through the page.
- apksim prints the app's log at I and up on its stderr, and nothing below
  that: D and V are only in the app's own buffer, which dies with it. So a
  crash keeps its trace, but the D and V lines of its last second or so
  (since the last poll) are gone.
- A phone takes an upload (`PUT /apk`) only if it started with no
  `/app/app.apk` and no `/app/parts`. The Railway checkpoint always has an
  `app.apk` (`setup.sh` puts one there, `warm.sh` starts it), so a sandbox
  never does. A file apksim can't start (exit code 2) is removed, and the
  phone waits for another.
- The stream captures the X window (Xvfb + ffmpeg `x11grab`). Don't drive it
  through `android apksim -- screenshot` (~430 ms of CLI start-up per call)
  or the socket's `screenshot` (PNG only, ~106 ms on a busy frame).
- `--renderer software` covers Android's UI only. An app's own GL goes to
  the host's EGL, which on this machine is the RTX 3080. To see a GPU-less
  box, use `spike/container/` (no `/dev/dri`, Mesa llvmpipe).
- APKs need x86_64 native libraries.
- Don't set `SDL_VIDEODRIVER`: it reaches the app, and a game's own SDL quits
  with "x11 not available". `DISPLAY` alone is enough.
- Keep `GLIBC_TUNABLES=glibc.rtld.execstack=2` where apps run: without it
  glibc 2.41+ won't load older Flutter builds' `libapp.so`.
- Debian trixie's Mesa (25.0.7) llvmpipe segfaults under Flutter's Impeller;
  Railway's Ubuntu 26.04 Mesa (26.2.4) is fine. Local Flutter crashes in
  `libgallium` are this, not apksim.
- Measure CPU machine-wide from `/proc/stat`; `podman stats` under-reports.
- Docker needs root on this machine; use rootless podman.
- After changing `session/`, rebuild the podman image.
- apksim resizes its window only for `rotate` on the control socket. When an
  app asks for landscape itself, the window stays portrait, so server.py
  moves and resizes it from the `DROIDSIM-RUN` lines in `/tmp/app.out`. An
  app that takes a turn itself (`relaunched=0`) keeps drawing at the old
  size, so one that asks for landscape at launch is started again on its
  side (FINDINGS.md, "Rotation and dark mode").
- On Railway the app runs as `phone`, not root: its `~/.android` is
  `/home/phone/.android` (root's links to it), its control socket is under
  `/home/phone/.apksim`, and anything of the app's (`android`, `adb`) goes
  through `as_app` in `start.sh`. A sandbox has no `tc` and no nft
  `limit`/`quota`; sending is held by `limits.sh hold`.
- `android apksim -- install` takes one APK; a split set goes in through
  `apksim -- adbd` and `adb install-multiple`. Merging the parts into one APK
  would mean re-signing it, which breaks Maps keys and Play Integrity.
- A split-set sample in `frontdoor/samples/<name>/` reaches the checkpoint at
  `/app/samples/<name>` through `refresh.sh`; one kept out of git goes in by
  hand (sandbox from the checkpoint, copy it in, checkpoint again).
- In a Railway sandbox `python3` on PATH is a mise shim (a 216 MB binary,
  read cold on a fresh boot); scripts there use `/usr/bin/python3`.
- A sandbox's disk comes up cold and reads ~100 MB/s for one reader, ~400-500
  MB/s for 32: read ahead in parallel, never one file after another.
- Railway sandboxes: `railway sandbox exec` passes stdin through (use it to
  copy files in) and waits for it to close, so give it `/dev/null` when there
  is nothing to send, `--detach` included. Flags like `-p`/`-e` go before
  `--`; after it they become part of the command. A command that leaves
  something running must background only that one process (`a; b &`, not
  `a && b &`), or exec never returns. `pkill -f` patterns must not match the
  exec'd command line itself, or the command kills its own shell.
