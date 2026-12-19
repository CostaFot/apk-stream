"""Cost of the window route: ffmpeg grabs an X display and encodes H.264.

usage: python3 capture.py DISPLAY WxH [SECONDS] [FPS] [OUT]

Reports ffmpeg's own CPU (from rusage) and the bitrate of the encoded stream.
"""

import os
import resource
import subprocess
import sys
import time

display, size = sys.argv[1], sys.argv[2]
seconds = sys.argv[3] if len(sys.argv) > 3 else "10"
fps = sys.argv[4] if len(sys.argv) > 4 else "30"
out = sys.argv[5] if len(sys.argv) > 5 else "/tmp/capture.ts"

t0 = time.perf_counter()
subprocess.run(
    ["ffmpeg", "-hide_banner", "-loglevel", "error",
     "-f", "x11grab", "-draw_mouse", "0", "-framerate", fps, "-video_size", size, "-i", display,
     "-t", seconds,
     "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
     "-pix_fmt", "yuv420p", "-b:v", "2M", "-maxrate", "2M", "-bufsize", "1M",
     "-g", str(int(fps) * 2), "-threads", "2", "-f", "mpegts", "-y", out],
    check=True)
wall = time.perf_counter() - t0
ru = resource.getrusage(resource.RUSAGE_CHILDREN)
frames = subprocess.run(
    ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
     "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", out],
    capture_output=True, text=True).stdout.strip()
print(f"ffmpeg x11grab+x264: {(ru.ru_utime + ru.ru_stime) / wall * 100:.0f}% of one core, "
      f"{frames} frames in {wall:.1f}s, stream {os.path.getsize(out) * 8 / wall / 1e6:.2f} Mbit/s")
