# apk-stream

Upload an APK, play it in a browser tab. A server runs the app with Google's
apksim (the hidden `android apksim` command in the Android CLI: Android 17 on
the host, no VM) and streams the screen to the browser, sending taps and keys back.

Exploration stage.

`session/` is one player's session as a container image: build it with
`podman build -t apk-stream-session session/` (put an APK at
`session/app.apk` first) and run it with
`podman run -p 8080:8080 -e STREAM_TOKEN=… apk-stream-session`, then open
`http://localhost:8080/?t=…`.

`spike/` holds the throwaway exploration code and
[`spike/FINDINGS.md`](spike/FINDINGS.md), the measurements: how apksim is
driven, how to get frames out, and what one player costs.

MIT licensed: see [LICENSE](LICENSE).
