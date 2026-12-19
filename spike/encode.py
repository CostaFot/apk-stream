"""Cost of turning an instance's screen into H.264: PNG grabs piped into ffmpeg.

usage: python3 encode.py INSTANCE [SECONDS] [FPS] [OUT]

Reports grab time, frames, ffmpeg's own CPU (from rusage) and the bitrate of the
resulting stream. Run measure.py alongside it for the engine's side.
"""

import resource
import subprocess
import sys
import time

from ctl import Ctl

instance = sys.argv[1]
seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 10
fps = int(sys.argv[3]) if len(sys.argv) > 3 else 30
out = sys.argv[4] if len(sys.argv) > 4 else "/dev/null"

ffmpeg = subprocess.Popen(
    ["ffmpeg", "-hide_banner", "-loglevel", "error",
     "-f", "image2pipe", "-c:v", "png", "-framerate", str(fps), "-i", "-",
     "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
     "-pix_fmt", "yuv420p", "-b:v", "2M", "-maxrate", "2M", "-bufsize", "1M",
     "-g", str(fps * 2), "-threads", "2", "-f", "mpegts", "-y", "pipe:1"],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE)

ctl = Ctl(instance)
frames = 0
grab_s = 0.0
png_bytes = 0
period = 1 / fps
t_start = time.perf_counter()


def drain():
    # collect the encoded stream on a thread so ffmpeg never blocks on stdout
    import threading
    box = {"bytes": 0}

    def run():
        with open(out, "wb") as f:
            while chunk := ffmpeg.stdout.read(65536):
                box["bytes"] += len(chunk)
                f.write(chunk)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, box


reader, encoded = drain()
while time.perf_counter() - t_start < seconds:
    t0 = time.perf_counter()
    png = ctl.cmd("screenshot")
    grab_s += time.perf_counter() - t0
    png_bytes += len(png)
    ffmpeg.stdin.write(png)
    frames += 1
    time.sleep(max(0, period - (time.perf_counter() - t0)))
wall = time.perf_counter() - t_start
ffmpeg.stdin.close()
ffmpeg.wait()
reader.join()

ru = resource.getrusage(resource.RUSAGE_CHILDREN)
ff_cpu = ru.ru_utime + ru.ru_stime
print(f"{frames} frames in {wall:.1f}s = {frames / wall:.1f} fps (target {fps})")
print(f"grab: avg {grab_s / frames * 1000:.1f} ms, PNG avg {png_bytes / frames / 1024:.0f} KiB "
      f"= {png_bytes * 8 / wall / 1e6:.1f} Mbit/s raw")
print(f"ffmpeg x264: {ff_cpu / wall * 100:.0f}% of one core, "
      f"stream {encoded['bytes'] * 8 / wall / 1e6:.2f} Mbit/s")
