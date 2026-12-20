#!/usr/bin/env bash
# One phone on whatever machine runs this, with no front door and no Railway:
# builds the session image with no app in it, starts a phone from it, uploads
# Not a Phone to it (PUT /apk), prints the screen as text, taps the first
# button and prints the screen again, and says how long each part took.
# Written for a GitHub runner (COS-428, COS-429); runs the same here.
#
#   spike/runner/phone.sh              # docker if it's there, else podman
#   RUNTIME=podman APK=some.apk spike/runner/phone.sh
#   PHONE_URL=http://127.0.0.1:8080 PHONE_TOKEN=... spike/runner/phone.sh
#                                      # a phone that is already running with
#                                      # no app (a services: container, or one
#                                      # an earlier step started): needs only
#                                      # curl and python3
#   APK_IN_IMAGE=1 spike/runner/phone.sh   # the APK built into the image
#
# With GITHUB_STEP_SUMMARY set (in a workflow) the numbers go there too.
set -euo pipefail
cd "$(dirname "$0")/../.."
APK=${APK:-frontdoor/samples/notaphone.apk}
PORT=${PORT:-8080}
NAME=apk-stream-runner-$$
URL=${PHONE_URL:-}
now() { date +%s.%N; }
took() { awk -v a="$1" -v b="$(now)" 'BEGIN { printf "%.2f", b - a }'; }
rows=()
row() { rows+=("$1|$2"); echo "== $1: $2"; }

ctx=$(mktemp -d)
cleanup() {
  [ -n "${PHONE_URL:-}" ] || "$RUNTIME" rm -f "$NAME" >/dev/null 2>&1 || true
  rm -rf "$ctx"
}
trap cleanup EXIT
machine="$(nproc) cores, $(awk '/MemTotal/ { printf "%.1f GB", $2 / 1048576 }' /proc/meminfo), $(uname -sr)"

if [ -n "$URL" ]; then
  TOKEN=${PHONE_TOKEN:-}
  row "machine" "$machine"
  t=$(now)
else
  RUNTIME=${RUNTIME:-$(command -v docker >/dev/null && echo docker || echo podman)}
  TOKEN=$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')
  URL="http://127.0.0.1:$PORT"
  row "machine" "$machine, $("$RUNTIME" --version)"

  # Built from a copy: session/app.apk isn't in git, and one left there would
  # go into the image. Without it the image is the same for any app.
  cp -r session/. "$ctx/"
  rm -f "$ctx/app.apk"
  [ -z "${APK_IN_IMAGE:-}" ] || cp "$APK" "$ctx/app.apk"
  t=$(now)
  "$RUNTIME" build -q -t apk-stream-session:runner "$ctx" >/dev/null
  row "image build" "$(took "$t") s, $("$RUNTIME" image inspect apk-stream-session:runner --format '{{.Size}}' | awk '{ printf "%.2f GB", $1 / 1e9 }')"

  t=$(now)
  "$RUNTIME" run -d --name "$NAME" -p "127.0.0.1:$PORT:8080" -e STREAM_TOKEN="$TOKEN" \
    apk-stream-session:runner >/dev/null
fi
for _ in $(seq 1 300); do
  curl -fsS -o /dev/null "$URL/health" 2>/dev/null && break
  sleep 0.2
done
[ -n "${PHONE_URL:-}" ] || row "server answers" "$(took "$t") s after the container started"

# The phone has no app until one is uploaded; the answer comes once it is up.
if [ -z "${APK_IN_IMAGE:-}" ]; then
  u=$(now)
  out=$(curl -sS -w '\n%{http_code}' -T "$APK" "$URL/apk?t=$TOKEN")
  if [ "${out##*$'\n'}" != 200 ]; then
    echo "The phone didn't take $APK: ${out%$'\n'*}" >&2
    [ -n "${PHONE_URL:-}" ] || "$RUNTIME" logs --tail 60 "$NAME" >&2 || true
    exit 1
  fi
  row "upload and start" "$(took "$u") s for $(wc -c < "$APK" | awk '{ printf "%.1f MB", $1 / 1e6 }'), until the app is up"
fi

# The screen as text: one line per thing to read or touch, as an agent gets it.
show() {
  python3 -c '
import json, sys
v = json.load(sys.stdin)
if "error" in v:
    sys.exit("  " + v["error"])
print("  {app}, {width}x{height}".format(**v) + (", a canvas" if v.get("canvas") else "")
      + ("" if v.get("settled", True) else ", still moving"))
for i in v["items"]:
    print("  {kind:7}{label!r} @{x},{y}".format(**i))
'
}
first_button() {
  python3 -c '
import json, sys
b = [i for i in json.load(sys.stdin).get("items", []) if i["kind"] == "button"]
if b: print(b[0]["x"], b[0]["y"], b[0]["label"])
'
}

# Ready when the app has drawn something to list, not just when it answers.
screen=
for _ in $(seq 1 300); do
  screen=$(curl -fsS "$URL/views?t=$TOKEN" 2>/dev/null || true)
  [ -n "$(first_button <<< "$screen" 2>/dev/null)" ] && break
  sleep 0.2
done
if [ -z "$(first_button <<< "$screen" 2>/dev/null)" ]; then
  echo "No screen after 60 s." >&2
  [ -n "${PHONE_URL:-}" ] || "$RUNTIME" logs --tail 60 "$NAME" >&2 || true
  exit 1
fi
if [ -n "${PHONE_URL:-}" ]; then row "first screen" "$(took "$t") s after this script started"
else row "first screen" "$(took "$t") s after the container started"; fi
show <<< "$screen"

t=$(now)
curl -fsS "$URL/views?t=$TOKEN" >/dev/null
row "a look" "$(took "$t") s"

read -r x y label <<< "$(first_button <<< "$screen")"
t=$(now)
after=$(curl -fsS -X POST "$URL/act?t=$TOKEN" -H 'Content-Type: application/json' \
  -d "{\"actions\": [{\"t\": \"tap\", \"x\": $x, \"y\": $y}]}")
row "a tap on '$label'" "$(took "$t") s, the wait for the screen to settle included"
show <<< "$after"
[ "$(python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["items"]))' <<< "$after")" != \
  "$(python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["items"]))' <<< "$screen")" ] ||
  { echo "The tap changed nothing on the screen." >&2; exit 1; }

t=$(now)
curl -fsS -o "$ctx/shot.png" "$URL/screenshot?t=$TOKEN"
row "a screenshot" "$(took "$t") s, $(wc -c < "$ctx/shot.png" | awk '{ printf "%d KB", $1 / 1024 }')"
[ -n "${SHOT:-}" ] && cp "$ctx/shot.png" "$SHOT"

[ -n "${PHONE_URL:-}" ] ||
  row "the container, by its runtime" "$("$RUNTIME" stats --no-stream --format '{{.CPUPerc}} CPU, {{.MemUsage}}' "$NAME")"

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  { echo "| | |"; echo "|---|---|"; printf '| %s |\n' "${rows[@]//|/ | }"; } >> "$GITHUB_STEP_SUMMARY"
fi
