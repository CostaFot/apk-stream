# apk-stream

<!-- shot: real capture of the staging front door in headless Chrome over CDP (pointer and touch ring drawn in, headless has none): Not a Phone from the sample button, then its Touch test. 1280x860 cropped, the boot in real time and the painting at 2x, 15 fps -->
<img src="assets/screenshots/hero.gif" width="700" alt="Started in 5.2 s. No internet on this one.">

An Android device on the browser. Kind of.

Run an APK at **[apk-stream.costafotiadis.com](https://apk-stream.costafotiadis.com)** and use it in
the tab. No emulator: apksim, a hidden command in the Android CLI, runs Android 17 as a plain
Linux process. The screen comes to you as video, your taps go the other way.

## Try it

Press **Not a Phone**, the sample. With the password, drop an `.apk` on the page, or a
split set (`.apkm`, `.xapk`, `.apks`).

| | |
|---|---|
| A session | 10 minutes, or until you close the tab |
| An address | one device at a time, 30 minutes a day |
| Everyone | 4 hours of device time a day, shared. The header counts it down |
| Your own APK | needs the password |
| Internet | none, without the password |

Why the password? I like a stress-free life of not worrying what strangers do on a
machine I own.

## Using it

| Do | It |
|---|---|
| Click, drag | a tap, a swipe |
| Type | the app gets the keys |
| Back | Android's back |
| Rotate | turns the device. The one on the page lies on its side |
| Size | a phone, a foldable, a tablet, or any size in dp. Or drag the device's corner |
| Dark mode | the system theme, both ways |
| Tilt | drag the ball to whichever side is down |
| Location | a city, a latitude and longitude, where you are, or a walk in circles |
| Screenshot | the screen as a PNG |
| Restart | the app quits and starts again, on the same screen |
| Logcat | the app's log as it comes, over the screen: by level, the app's own lines, search, save. A crash's stack trace stays after the app starts again |

<!-- shot: same capture as the hero, full page width: Rotate, Dark mode, Rotate -->
<img src="assets/screenshots/turn.gif" width="700" alt="Rotate, then Dark mode">

<!-- shot: same capture, cropped to the device: the Tilt sheet's pad dragged in circles on Not a Phone's Tilt test -->
<img src="assets/screenshots/tilt.gif" width="300" alt="09 Tilt: it moved">

## Not a Phone

The sample app. A hardware test for a phone that isn't there: seventeen tests, and each
one marks itself PASS, FAKE or NONE.

<!-- shot: the player's Screenshot after Tilt, Location (London), Camera, Network and Battery were opened on an offline staging device; Camera's screen through /mcp's screenshot -->
<img src="assets/screenshots/limits.png" width="700" alt="Verdict so far: not a phone. It does a decent impression of one.">

No sound, no pinch to zoom, and no camera.

## What runs

<!-- shot: the first screen of every F-Droid app that started in the 2026-12-19 survey (spike/survey), tilted; Mahjong and Banana Split from a Railway sandbox -->
<img src="assets/screenshots/apps.jpg" width="700" alt="F-Droid apps, each on its first launch under apksim">

Most apps. If it has native code, it needs an x86_64 build of it: an ARM-only APK is
turned away before anything starts. No Google Play Services, so no Google sign-in, Maps
or push notifications.

Every screen above is an F-Droid app on its first launch here.
[FINDINGS.md](spike/FINDINGS.md#which-real-apks-run) has the ones that didn't start, and why.

## Agents

<!-- shot: rendered scene, not a screen recording: real look, tap and swipe answers from staging's /mcp and the screenshots taken after each, stepped frame by frame in headless Chrome -->
<img src="assets/screenshots/agent.gif" width="700" alt="look, tap Scroll, swipe up">

```bash
claude mcp add --transport http apk-stream https://apk-stream.costafotiadis.com/mcp
```

Your agent can start a device, read the screen as text, tap, type, swipe, make
it a tablet or a foldable, take screenshots and read logcat. Every device it
starts has a watch link: the same page you get, so you can watch it work and
take over. Without a key, it gets the sample, with no internet.

## QA on a pull request

Three agents test your APK at the same time, a device each, and leave one comment on
the pull request: every bug with its steps, the log lines, and which agents saw it.
[How it works](https://apk-stream.costafotiadis.com/qa), with pictures.

```yaml
jobs:
  qa:
    needs: build   # your job, which uploads the APK as an artifact
    permissions: { contents: read, pull-requests: write }
    uses: CostaFot/apk-stream/.github/workflows/qa.yml@main
    with:
      apk-artifact: app
    secrets:
      ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

About five minutes and a dollar a run. The devices run on your runners, nothing goes
through this site. The secret is the agent's: an Anthropic API key, or
`CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`.

Or take only the parts:

| | |
|---|---|
| Your own tests | `charters:` takes markdown files from your repo, one agent each. `instructions:` is a file about the app for all of them: a test login, what to leave alone. |
| Your own agent | `agent:` is the command that runs it. Claude Code unless you say otherwise; [qa/test.sh](qa/test.sh) says what another one gets. |
| The three actions | [actions/phone](actions/phone/action.yml) starts a device on the runner with your APK, [actions/test](actions/test/action.yml) runs one agent, [actions/report](actions/report/action.yml) writes the comment. Plain shell. |
| No GitHub | `session/` is the device as a container, [mcp/phone_mcp.py](mcp/phone_mcp.py) is the agent's tools for it, and `qa/test.sh` runs one agent and writes `report.json`. |

The reports are artifacts of the run too, each agent's and the merged one, for filing
somewhere else.

## How it works

<!-- shot: drawn in HTML in the front page's colours, rendered in headless Chrome at 2x -->
<img src="assets/screenshots/how.png" width="700" alt="The tab uploads the APK to the front door, which starts a Railway sandbox: apksim draws into Xvfb, ffmpeg turns that into H.264, server.py sends it to the tab over a WebSocket, and taps come back the same way">

Every device is a Railway sandbox of its own, made when you start it and destroyed
when it ends, upload included. [spike/FINDINGS.md](spike/FINDINGS.md) has the numbers:
frame rates, CPU and RAM per device, latency, what it costs.

## Run it yourself

```bash
cp frontdoor/samples/notaphone.apk session/app.apk
podman build -t apk-stream-session session/
python3 frontdoor/frontdoor.py
```

Then open http://127.0.0.1:8000. Here every device is online, there are no per-address
limits, and Ctrl-C stops them all.

Devices in Railway sandboxes instead: `spike/railway/setup.sh` makes the checkpoint they
start from, then

```bash
BACKEND=railway RAILWAY_PROJECT=<project id> python3 frontdoor/frontdoor.py
```

## Notes and limitations

- Exploration stage.
- Locally, Flutter apps crash under Debian's Mesa. On Railway they run.
- Not affiliated with Google. Android is a trademark of Google LLC.
- MIT, see [LICENSE](LICENSE).
