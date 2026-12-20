# One player's session: Xvfb + an APK running under apksim in a window +
# server.py streaming it as H.264 over a WebSocket. Host-agnostic: any container
# host that gives it a few CPU cores and an HTTP port. A split APK set mounted
# at /app/parts runs instead of app.apk (adb installs it; see start.sh). Built
# with no app.apk beside this file, the phone starts empty and takes its app
# on PUT /apk (server.py).
#
# No GPU is assumed: Mesa llvmpipe renders GL on the CPU. On a GPU host, drop
# LIBGL_ALWAYS_SOFTWARE/GALLIUM_DRIVER and pass the GPU in.
FROM docker.io/library/debian:trixie-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb xauth ffmpeg curl ca-certificates python3 procps adb \
      libegl1 libgles2 libgl1 libegl-mesa0 libgl1-mesa-dri libglx-mesa0 \
      libx11-6 libxext6 libxrandr2 libxcursor1 libxi6 libxfixes3 libxss1 \
      libxkbcommon0 libxrender1 libxinerama1 \
    && rm -rf /var/lib/apt/lists/*

# Google's own installer puts the launcher in ~/.local/bin; the first runs
# fetch the CLI itself and the apksim pack, so do both at build time. Flags in
# ~/.androidrc go on every call, the installer's own included: no usage metrics.
RUN printf -- '--no-metrics\n' > /root/.androidrc && curl -fsSL https://dl.google.com/android/cli/latest/linux_x86_64/install.sh | bash
ENV PATH=/root/.local/bin:$PATH \
    ANDROID_CLI_APKSIM=1 \
    LIBGL_ALWAYS_SOFTWARE=1 \
    GALLIUM_DRIVER=llvmpipe
RUN android --no-metrics --version && android --no-metrics apksim -- --version

# app.ap[k]: app.apk if it is there (a pattern may match nothing, a name may not).
COPY app.ap[k] profile.json server.py player.html start.sh /app/
ENV PORT=8080
EXPOSE 8080
CMD ["bash", "/app/start.sh"]
