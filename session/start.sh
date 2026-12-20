#!/usr/bin/env bash
# Container entrypoint: a virtual display, the app in a window on it (restarted
# if it exits), and the session server in front.
#
# The app is /app/app.apk, or a split APK set: the .apk files in /app/parts
# (a base and its config splits, as the Play Store hands them out). With
# neither, the phone waits for one: server.py takes an APK on PUT /apk and
# puts it at /app/app.apk (APP_UPLOAD), and a later PUT replaces it.
set -u
W=${WIDTH:-540}; H=${HEIGHT:-1200}

# A square screen, so the app's window fits either way up and at any size the
# player may pick (server.py's screen_size(): a tablet, 1680 pixels a side at
# most). server.py keeps the window in the top left corner and captures only
# that much of the screen.
S=${SCREEN_SIDE:-1680}; S=$(( W > S ? W : S )); S=$(( H > S ? H : S ))
export SCREEN_SIDE=$S
Xvfb :99 -screen 0 "${S}x${S}x24" -br -nolisten tcp &
# apksim's stdout goes here too: server.py follows the window's size from its
# "DROIDSIM-RUN window" and "display-changed" lines.
EVENTS=${APP_EVENTS:-/tmp/app.out}
: > "$EVENTS"
# apksim's stderr, every run's: the app's log at I and up, and the only place
# a crash's stack trace outlives the app (the log buffer dies with it).
# server.py's Logcat reads it. It still goes to this script's stderr as well.
APP_LOG=${APP_LOG:-/tmp/app.log}
: > "$APP_LOG"
# The device as it is now: server.py writes the profile again with the
# screen's size whenever it changes (Size, Rotate, an app that asks for
# landscape), and the loop below starts the app on it, so an app that starts
# again finds the screen as it left it.
NOW=${APP_PROFILE:-/tmp/profile.json}
rm -f "$NOW"
# The distribution's Python, not whatever PATH finds first: in a Railway
# sandbox that is a mise shim, a 216 MB binary read cold before Python starts.
PY=/usr/bin/python3; [ -x "$PY" ] || PY=python3
# Only DISPLAY: apksim finds X11 by itself, and SDL_VIDEODRIVER=x11 would reach
# the app too, where a game's own SDL (built for Android) quits with "x11 not
# available". The tunable lets glibc 2.41+ load libraries that ask for an
# executable stack (older Flutter builds' libapp.so); without it they don't start.
# Both from the APK survey (spike/FINDINGS.md).
export DISPLAY=:99 GLIBC_TUNABLES=glibc.rtld.execstack=2

# On Railway the app runs as APP_USER, in the cgroup limits.sh set up, so
# nothing it does can lift the caps on what it costs; in podman, as whoever
# runs this. It doesn't get the stream's token.
as_app() {
  if [ -z "${APP_USER:-}" ]; then "$@"; return; fi
  sh -c 'echo $$ > /sys/fs/cgroup/app/cgroup.procs && exec "$@"' as_app \
    setpriv --reuid="$APP_USER" --regid="$APP_USER" --init-groups --no-new-privs \
    env -u STREAM_TOKEN HOME="/home/$APP_USER" PATH=/usr/local/bin:/usr/bin:/bin "$@"
}
# Every call to the Android CLI goes through cli. --no-metrics, because without
# it the CLI sends usage metrics to Google, opted out or not; ~/.androidrc has
# it too (the Dockerfile, limits.sh), this is in case that's missing. And the
# CLI looks for a newer version of itself once a day:
# the image or checkpoint keeps the time of its last look, so a day after it
# was made every phone would look again as it starts (a request to Google,
# ~0.8 s, maybe a version we haven't tried). Writing now's time there skips
# it, so the CLI changes only when the Dockerfile or setup.sh installs it.
cli() {
  as_app sh -c 'printf %s "$(date +%s)" > "$HOME/.android/cli/last_update_check"' 2>/dev/null
  as_app android --no-metrics "$@"
}
apksim() { cli apksim -- "$@"; }

# A line starting "apk-stream: " is for the front door, which shows it to the
# player instead of waiting for a frame that won't come.
install_parts() {
  # apksim's own install takes one APK; its adb endpoint takes a set. Only
  # once: the restart loop runs the installed package.
  apksim adbd --instance s --headless > /tmp/adbd.log 2>&1 &
  local adbd=$! out pkg
  for _ in $(seq 1 60); do
    as_app adb devices 2>/dev/null | grep -q '^emulator-5554[[:space:]]*device' && break
    sleep 0.5
  done
  out=$(as_app adb -s emulator-5554 install-multiple /app/parts/*.apk 2>&1)
  echo "$out" >&2
  as_app adb kill-server >/dev/null 2>&1
  kill "$adbd"; wait "$adbd" 2>/dev/null
  if ! grep -q '^Success' <<< "$out"; then
    why=$(grep -o 'INSTALL_[A-Z_]*[^]]*' <<< "$out" | head -1)
    echo "apk-stream: Android refused to install the set: ${why:-$(tail -1 <<< "$out")}" >&2
    return 1
  fi
  # The front door names the base part base.apk.
  pkg=$(cli analyze --analysis=basic --format=json /app/parts/base.apk |
    "$PY" -c 'import json,sys; print(json.load(sys.stdin)["results"][0]["basic"]["appInfo"]["packageName"])')
  [ -n "$pkg" ] || { echo "apk-stream: couldn't read the package name from base.apk" >&2; return 1; }
  echo "$pkg"
}

if compgen -G '/app/parts/*.apk' > /dev/null; then
  pkg=$(install_parts) || pkg=
  APP=(run "$pkg")
else
  APP=(/app/app.apk)
  # No app yet: only then does server.py take one, so a phone started with
  # its app (the front door's) keeps it.
  [ -s /app/app.apk ] || export APP_UPLOAD=/app/app.apk
fi
# The app's window needs the display: wait for Xvfb's socket, at most 5 s.
for _ in $(seq 1 250); do [ -S /tmp/.X11-unix/X99 ] && break; sleep 0.02; done

if [ "${APP[0]}" != run ] || [ -n "${APP[1]}" ]; then
  (
    while true; do
      if [ -n "${APP_UPLOAD:-}" ] && [ ! -s "$APP_UPLOAD" ]; then
        echo "no app yet: waiting for an APK on PUT /apk" >&2
        until [ -s "$APP_UPLOAD" ]; do sleep 0.1; done
      fi
      profile=/app/profile.json
      [ -s "$NOW" ] && profile=$NOW
      # Which file this run is, and how it ended, for server.py: an upload's
      # answer waits for its own run to come up or fail.
      run=$(stat -c %i "${APP[0]}" 2>/dev/null || echo 0)
      echo "apk-stream run $run" >> "$EVENTS"
      # APP_EXTRAS: launch-intent extras, e.g. "--es mode probe" or "--ei fps 30"
      apksim "${APP[@]}" --window --scale 1 --audio null \
        --profile "$profile" --instance s ${APKSIM_ARGS:-} -- ${APP_EXTRAS:-} \
        > >(tee -a "$EVENTS") 2> >(tee -a "$APP_LOG" >&2)
      rc=$?
      echo "app exited with $rc, restarting" >&2
      # 2 is apksim's "it couldn't start" (not an APK, no x86_64 code, minSdk
      # too high): an uploaded one goes, and the phone waits for another.
      [ "$rc" != 2 ] || [ -z "${APP_UPLOAD:-}" ] || rm -f "$APP_UPLOAD"
      echo "apk-stream exit $run $rc" >> "$EVENTS"
      sleep 1
    done
  ) &
fi

# server.py stays root, outside the app's caps, and finds the app's socket in
# the app's home.
[ -n "${APP_USER:-}" ] && export APKSIM_SOCK="/home/$APP_USER/.apksim/run/s/control.sock"
exec "$PY" /app/server.py
