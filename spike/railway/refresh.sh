#!/usr/bin/env bash
# Puts session/'s files in the apk-stream-session checkpoint, so the phones
# the front door starts from then on run them, and the front door's split-set
# samples (frontdoor/samples/<name>/ with a base.apk) at /app/samples/<name>,
# where a phone installs them from. Boots a sandbox from the checkpoint,
# copies the files over the old ones, saves the checkpoint under the same
# name (which replaces it), then boots it once more to check that the files
# came through. Everything else in the checkpoint stays: the packages,
# apksim, app.apk, any other /app/samples/<name>. Before saving, warm.sh
# starts a phone twice, which leaves droidsim's caches and /app/prefetch.list
# (what a phone reads from a cold disk) in the checkpoint: ~30 s more.
#
# .github/workflows/checkpoint.yml runs it on every push to main that changes
# session/ or frontdoor/samples/, with a project token in RAILWAY_TOKEN. By
# hand it needs the Railway CLI logged in.
#
# Files only: a change to the packages in session/Dockerfile still needs
# setup.sh's apt line run in the checkpoint, and setup.sh rebuilds it whole.
#
# The front door destroys every sandbox in the environment when it starts
# (SWEEP_ON_START), so a push that changes frontdoor/ as well can take this
# sandbox away mid-copy. Nothing is saved then, and the whole thing runs
# again a minute later, after the sweep.
set -euo pipefail
cd "$(dirname "$0")/../.."
PROJECT=${RAILWAY_PROJECT:-c10f0f4e-758b-45ff-b493-8bd29fa8ff36}
ENVIRONMENT=${RAILWAY_ENVIRONMENT:-production}
CHECKPOINT=${CHECKPOINT:-apk-stream-session}

if [ "${1:-}" != once ]; then
  for try in 1 2 3; do
    bash "$0" once && exit 0
    [ "$try" = 3 ] || { echo "refresh: try $try failed, again in 60 s"; sleep 60; }
  done
  echo "refresh: gave up; the checkpoint is as it was before the last good run"
  exit 1
fi

# Where each file sits in the sandbox, relative to /. checkpoint-commit says
# which commit the checkpoint holds.
stage=$(mktemp -d)
boxes=()
cleanup() {
  for id in "${boxes[@]}"; do
    railway sandbox destroy --id "$id" -p "$PROJECT" -e "$ENVIRONMENT" </dev/null >/dev/null 2>&1 || true
  done
  rm -rf "$stage"
}
trap cleanup EXIT
mkdir -p "$stage/app" "$stage/root"
cp session/profile.json session/server.py session/player.html session/start.sh session/limits.sh \
   session/prefetch.py "$stage/app/"
cp spike/railway/restart.sh spike/railway/cpu.sh spike/railway/warm.sh spike/railway/pagemap.py "$stage/root/"
git rev-parse HEAD > "$stage/app/checkpoint-commit"
files=(app/profile.json app/server.py app/player.html app/start.sh app/limits.sh app/prefetch.py
       app/checkpoint-commit root/restart.sh root/cpu.sh root/warm.sh root/pagemap.py)
# A sample's folder is replaced whole, so a part dropped from it goes too.
samples=()
for d in frontdoor/samples/*/; do
  [ -f "$d/base.apk" ] || continue
  n=$(basename "$d")
  samples+=("/app/samples/$n")
  mkdir -p "$stage/app/samples/$n"
  for f in "$d"*.apk; do
    cp "$f" "$stage/app/samples/$n/"
    files+=("app/samples/$n/$(basename "$f")")
  done
done
want=$(cd "$stage" && sha256sum "${files[@]}")

# Flags go before `--`: after it they are part of the command.
x() { local id=$1; shift; railway sandbox exec --id "$id" -p "$PROJECT" -e "$ENVIRONMENT" --timeout 300 -- "$@"; }

# Sets $id, and not through $(boot): a subshell would lose the boxes+=.
boot() {
  id=$(railway sandbox create --checkpoint "$CHECKPOINT" --idle-timeout-minutes 15 --json \
         -p "$PROJECT" -e "$ENVIRONMENT" </dev/null |
       python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
  boxes+=("$id")
  local deadline=$((SECONDS + 120))
  until x "$id" true </dev/null >/dev/null 2>&1; do
    [ "$SECONDS" -lt "$deadline" ] || { echo "refresh: sandbox $id did not start" >&2; return 1; }
    sleep 1
  done
}

boot
echo "refresh: copying $(git rev-parse --short HEAD) into sandbox $id"
# Files named one by one, so the tar has no directory entries to change
# /app's or /root's owner and mode.
[ ${#samples[@]} -eq 0 ] || x "$id" "rm -rf ${samples[*]} && mkdir -p ${samples[*]}" </dev/null
tar czf - -C "$stage" --owner=0 --group=0 "${files[@]}" | x "$id" 'tar xzf - -C /'
[ "$(x "$id" "cd / && sha256sum ${files[*]}" </dev/null)" = "$want" ] ||
  { echo "refresh: the files in sandbox $id don't match; not saving" >&2; exit 1; }
# The user the app runs as, with the Android CLI in its home (session/limits.sh).
x "$id" 'bash /app/limits.sh prepare' </dev/null
# droidsim's caches and the prefetch list (warm.sh).
x "$id" 'bash /root/warm.sh' </dev/null
railway sandbox checkpoint create "$CHECKPOINT" --id "$id" -p "$PROJECT" -e "$ENVIRONMENT" </dev/null
railway sandbox destroy --id "$id" -p "$PROJECT" -e "$ENVIRONMENT" </dev/null >/dev/null 2>&1 || true

# What a phone will see: a fresh boot of the checkpoint.
boot
got=$(x "$id" "cd / && sha256sum ${files[*]}" </dev/null)
if [ "$got" != "$want" ]; then
  echo "refresh: a fresh boot of $CHECKPOINT doesn't have the new files:" >&2
  diff <(echo "$want") <(echo "$got") >&2 || true
  exit 1
fi
x "$id" 'id phone >/dev/null && test -L /root/.android' </dev/null ||
  { echo "refresh: a fresh boot of $CHECKPOINT has no user for the app (limits.sh prepare)" >&2; exit 1; }
x "$id" 'test -s /app/prefetch.list && test -d /home/phone/.apksim/cache/webview && test ! -e /home/phone/.apksim/run/s' </dev/null ||
  { echo "refresh: a fresh boot of $CHECKPOINT has no prefetch list or caches, or a phone's data (warm.sh)" >&2; exit 1; }
echo "refresh: $CHECKPOINT holds $(git rev-parse --short HEAD); checked on a fresh boot"
