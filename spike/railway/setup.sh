#!/usr/bin/env bash
# One apk-stream session in a Railway sandbox, saved as the checkpoint
# `apk-stream-session` so per-player sandboxes boot from it.
#
# Needs: the Railway CLI logged in, Priority Boarding on (Sandboxes),
# session/app.apk present. RAILWAY_ENVIRONMENT=staging builds staging's own
# checkpoint (checkpoints belong to an environment).
# The front door's split-set samples (frontdoor/samples/<name>/)
# go in too, at /app/samples/<name>, if they are here.
# These are the steps run by hand on 2026-12-19, collected in one place.
# To update only the session files in it, refresh.sh (a push does that).
#
# Then a session:
#   railway sandbox create --checkpoint apk-stream-session --private-network --domain 8080 --json
#   railway sandbox exec --id ID -- 'STREAM_TOKEN=... bash /root/restart.sh "--es mode probe" 30'
#   open https://<its domain>/?t=...
set -euo pipefail
cd "$(dirname "$0")/../.."
q() { grep -v '^Warning: Railway' || true; }
PROJECT=${RAILWAY_PROJECT:-c10f0f4e-758b-45ff-b493-8bd29fa8ff36}
ENVIRONMENT=${RAILWAY_ENVIRONMENT:-production}
# `railway sandbox <command>` in the right project and environment; flags go
# before any `--`, past which they would be part of the command.
rs() { local cmd=("$1"); shift; [ "${cmd[0]}" = checkpoint ] && { cmd+=("$1"); shift; }
       railway sandbox "${cmd[@]}" -p "$PROJECT" -e "$ENVIRONMENT" "$@"; }

ID=$(rs create --private-network --domain 8080 --idle-timeout-minutes 180 --json 2>/dev/null |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
until rs exec --id "$ID" -- true >/dev/null 2>&1; do sleep 1; done
x() { rs exec --id "$ID" --timeout 900 -- "$@" 2>&1 | q; }

# The standard sandbox image is Ubuntu; same packages as session/Dockerfile.
x 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends \
  xvfb xauth ffmpeg curl ca-certificates python3 procps adb \
  libegl1 libgles2 libgl1 libegl-mesa0 libgl1-mesa-dri libglx-mesa0 \
  libx11-6 libxext6 libxrandr2 libxcursor1 libxi6 libxfixes3 libxss1 \
  libxkbcommon0 libxrender1 libxinerama1 >/dev/null'
x 'curl -fsSL https://dl.google.com/android/cli/latest/linux_x86_64/install.sh | bash >/dev/null &&
  PATH=/root/.local/bin:$PATH ANDROID_CLI_APKSIM=1 android --no-metrics apksim -- --version'

# exec passes stdin through, which is how files get in.
tar czf - -C session app.apk profile.json server.py player.html start.sh limits.sh prefetch.py |
  rs exec --id "$ID" -- 'mkdir -p /app && tar xzf - -C /app' 2>&1 | q
# The user the app runs as, with the Android CLI in its home.
x 'bash /app/limits.sh prepare'
for d in frontdoor/samples/*/; do
  [ -f "$d/base.apk" ] || continue
  tar -C frontdoor/samples -I 'gzip -1' -cf - "$(basename "$d")" |
    rs exec --id "$ID" --timeout 900 -- 'mkdir -p /app/samples && tar xzf - -C /app/samples' 2>&1 | q
done
rs exec --id "$ID" -- 'cat > /root/restart.sh' < spike/railway/restart.sh 2>&1 | q
rs exec --id "$ID" -- 'cat > /root/cpu.sh' < spike/railway/cpu.sh 2>&1 | q
rs exec --id "$ID" -- 'cat > /root/warm.sh' < spike/railway/warm.sh 2>&1 | q
rs exec --id "$ID" -- 'cat > /root/pagemap.py' < spike/railway/pagemap.py 2>&1 | q
git rev-parse HEAD | rs exec --id "$ID" -- 'cat > /app/checkpoint-commit' 2>&1 | q
# droidsim's caches and /app/prefetch.list, what a phone reads from a cold
# disk (warm.sh): a phone's start reads it ahead (session/prefetch.py).
x 'bash /root/warm.sh'

rs checkpoint create apk-stream-session --id "$ID" 2>&1 | q
echo "set up in sandbox $ID ($ENVIRONMENT); destroy it with: railway sandbox destroy --id $ID -e $ENVIRONMENT"
