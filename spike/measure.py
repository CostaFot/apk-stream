"""CPU and memory of running apksim engines over a window.

usage: python3 measure.py [SECONDS]   (default 5)

CPU is % of one core, from /proc/PID/stat over the window. PSS splits shared
pages (the framework, ART) fairly between processes, so summing PSS is the
honest total; RSS counts shared pages once per process.
"""

import os
import re
import sys
import time

window = float(sys.argv[1]) if len(sys.argv) > 1 else 5.0
tick = os.sysconf("SC_CLK_TCK")


def engines() -> dict[int, str]:
    found = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
        except OSError:
            continue
        if not cmd or not cmd[0].endswith(b"apksim_engine"):
            continue
        args = " ".join(a.decode(errors="replace") for a in cmd)
        m = re.search(r"/\.apksim/run/([^/]+)/launcher\.conf", args)
        found[int(pid)] = m.group(1) if m else "?"
    return found


def cpu_ticks(pid: int) -> int:
    fields = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])  # utime + stime


def mem_kib(pid: int) -> tuple[int, int]:
    text = open(f"/proc/{pid}/smaps_rollup").read()
    rss = int(re.search(r"^Rss:\s+(\d+)", text, re.M).group(1))
    pss = int(re.search(r"^Pss:\s+(\d+)", text, re.M).group(1))
    return rss, pss


procs = engines()
if not procs:
    sys.exit("no apksim engines running")
before = {pid: cpu_ticks(pid) for pid in procs}
time.sleep(window)
total_cpu = total_pss = 0.0
for pid, name in sorted(procs.items(), key=lambda p: p[1]):
    cpu = (cpu_ticks(pid) - before[pid]) / tick / window * 100
    rss, pss = mem_kib(pid)
    total_cpu += cpu
    total_pss += pss
    print(f"{name:>10}  cpu {cpu:6.1f}%  rss {rss / 1024:6.0f} MB  pss {pss / 1024:6.0f} MB")
print(f"{len(procs)} engines: cpu {total_cpu:.0f}% of one core, pss {total_pss / 1024:.0f} MB total, "
      f"{total_pss / 1024 / len(procs):.0f} MB each")
