#!/usr/bin/env bash
# A test line for the QA workflow (COS-433). Not to merge.
# Builds Not a Phone for the front door, as both kinds of sample it offers:
#
#   frontdoor/samples/notaphone.apk    the release APK
#   frontdoor/samples/notaphone/       the same app as a split set: the parts
#                                      the front door keeps from its .apks
#                                      (base.apk, the density closest to the
#                                      phone's, the languages)
#   sample/app/build/notaphone.apks    every split bundletool makes, to try
#                                      an .apks upload with
#
# Release builds (R8, not debuggable), signed with the debug key so anyone can
# rebuild them. The launcher icons in app/src/main/res/drawable-*/ come from
# art/icon.svg: `rsvg-convert -w 48 -h 48 art/icon.svg -o .../drawable-mdpi/ic_launcher.png`,
# 72 for hdpi, 96 xhdpi, 144 xxhdpi, 192 xxxhdpi.
#
# Needs the Android SDK (local.properties or ANDROID_HOME), Java 17+, and
# bundletool: on the PATH, or BUNDLETOOL="java -jar bundletool-all.jar"
# (github.com/google/bundletool/releases).
set -euo pipefail
cd "$(dirname "$0")"
root=$(cd .. && pwd)
ks=${KEYSTORE:-$HOME/.android/debug.keystore}

./gradlew -q --console=plain :app:assembleRelease :app:bundleRelease

if [ -n "${BUNDLETOOL:-}" ]; then read -ra bt <<< "$BUNDLETOOL"
elif command -v bundletool >/dev/null; then bt=(bundletool)
else
  # The copy the Kotlin CLI keeps, with its dependencies beside it.
  jars=$(ls -d "$HOME"/.cache/JetBrains/Kotlin/cli/*/extra/jars 2>/dev/null | sort -V | tail -1)
  [ -n "$jars" ] || { echo "build: no bundletool; put it on the PATH or set BUNDLETOOL" >&2; exit 1; }
  bt=(java -cp "$jars/*" com.android.tools.build.bundletool.BundleToolMain)
fi
# bundletool's own aapt2 isn't in every copy of it: the SDK's newest one.
sdk=${ANDROID_HOME:-$(sed -n 's/^sdk.dir=//p' local.properties 2>/dev/null)}
aapt2=$(ls -d "$sdk"/build-tools/*/aapt2 2>/dev/null | sort -V | tail -1)
"${bt[@]}" build-apks --overwrite ${aapt2:+--aapt2 "$aapt2"} \
  --bundle app/build/outputs/bundle/release/app-release.aab \
  --output app/build/notaphone.apks \
  --ks "$ks" --ks-pass pass:android --ks-key-alias androiddebugkey --key-pass pass:android

mkdir -p "$root/frontdoor/samples"
cp app/build/outputs/apk/release/app-release.apk "$root/frontdoor/samples/notaphone.apk"

# The set's parts, picked by the front door's own code, as for an upload.
tmp=$(mktemp -d)
cp app/build/notaphone.apks "$tmp/set.apks"
folder=$(cd "$root/frontdoor" && python3 -c '
import json, sys
import frontdoor
folder, info = frontdoor.unpack_set(sys.argv[1], "notaphone.apks")
print(json.dumps(info), file=sys.stderr)
print(folder)' "$tmp/set.apks")
rm -rf "$tmp" "$root/frontdoor/samples/notaphone"
mv "$folder" "$root/frontdoor/samples/notaphone"
chmod 755 "$root/frontdoor/samples/notaphone"
ls -l "$root/frontdoor/samples/notaphone.apk" "$root/frontdoor/samples/notaphone"
