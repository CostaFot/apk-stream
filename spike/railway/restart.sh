# Runs inside the sandbox: (re)starts the session. Lives at /root/restart.sh in
# the apk-stream-session checkpoint.
# usage: STREAM_TOKEN=... bash /root/restart.sh "<APP_EXTRAS>" [FPS]
: "${STREAM_TOKEN:?set STREAM_TOKEN, or the stream is open to anyone with the URL}"
pkill -f /app/start.sh; pkill -f server.py; pkill -f apksim; pkill -f droidsim; pkill Xvfb; pkill ffmpeg; sleep 2
export PATH=/root/.local/bin:$PATH ANDROID_CLI_APKSIM=1 LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe PORT=8080 STREAM_TOKEN
export APP_EXTRAS="$1" FPS=${2:-30}
cd /app; setsid nohup bash /app/start.sh > /tmp/session.log 2>&1 < /dev/null &
