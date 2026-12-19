"""Time back-to-back screenshots over one control-socket connection.

usage: python3 fps.py INSTANCE [FRAMES]
"""

import sys
import time

from ctl import Ctl

instance = sys.argv[1]
frames = int(sys.argv[2]) if len(sys.argv) > 2 else 50

ctl = Ctl(instance)
print(ctl.cmd("display").decode().replace("\n", " ")[:120])
sizes = []
t0 = time.perf_counter()
for _ in range(frames):
    sizes.append(len(ctl.cmd("screenshot")))
dt = time.perf_counter() - t0
print(f"{frames} frames in {dt:.2f}s -> {frames / dt:.1f} fps, "
      f"{dt / frames * 1000:.0f} ms/frame, avg PNG {sum(sizes) / len(sizes) / 1024:.0f} KiB")
ctl.close()
