#!/usr/bin/env bash
# Run every APK in a directory through probe.sh, each in its own throwaway spike
# container (no GPU, Mesa llvmpipe; network on), JOBS at a time. Results land in
# OUTDIR/<apk name>/. Needs the apk-stream-spike image (../container).
#   survey.sh APK_DIR OUTDIR [SECS]      JOBS=4 by default
# APKSIM_ARGS, GALLIUM_DRIVER (e.g. softpipe) and GLIBC_TUNABLES pass through.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
spike=$(dirname "$here")
apks=$(cd "$1" && pwd); outdir=$(mkdir -p "$2" && cd "$2" && pwd); secs=${3:-30}

one() {
  local apk=$1 name; name=$(basename "$apk" .apk)
  [ -f "$outdir/$name/exit" ] && return 0
  podman run --rm --name "survey-$name" --cpus "${CPUS:-3}" --memory 4g \
    -e APKSIM_ARGS -e GALLIUM_DRIVER -e GLIBC_TUNABLES \
    -v "$HOME/.local/bin/android:/opt/android-cli/android:ro" \
    -v "$HOME/.android/cli:/root/.android/cli:O" \
    -v "$HOME/.android/bin:/root/.android/bin:O" \
    -v "$spike:/spike:ro" -v "$apks:/apks:ro" -v "$outdir:/out" \
    apk-stream-spike bash /spike/survey/probe.sh "/apks/$name.apk" "/out/$name" "$secs" \
    >/dev/null 2>&1 || true
  echo "$name $(cat "$outdir/$name/exit" 2>/dev/null || echo 'no result')"
}
export -f one; export outdir apks spike secs

ls "$apks"/*.apk | xargs -P "${JOBS:-4}" -I{} bash -c 'one "$@"' _ {}
