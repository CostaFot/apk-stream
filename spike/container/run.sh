#!/usr/bin/env bash
# Run a command in the no-GPU spike container with the Android CLI and its apksim
# pack mounted in. The pack mount is an overlay (:O): the container can write to
# it (the CLI does) without touching the host copy.
#   ./run.sh                      a shell
#   ./run.sh python3 measure.py   anything else
# Extra podman flags go in PODMAN_FLAGS, e.g. PODMAN_FLAGS="--cpus 2 -p 8765:8765".
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
spike=$(dirname "$here")

exec podman run --rm -it \
  --name "${NAME:-apk-stream-spike}" \
  -v "$HOME/.local/bin/android:/opt/android-cli/android:ro" \
  -v "$HOME/.android/cli:/root/.android/cli:O" \
  -v "$HOME/.android/bin:/root/.android/bin:O" \
  -v "$spike:/spike" \
  ${PODMAN_FLAGS:-} \
  apk-stream-spike "${@:-bash}"
