#!/usr/bin/env python3
"""Reads what a phone's start will read into the page cache, ahead of it.

    prefetch.py [PATH...]

A sandbox booted from the checkpoint has a cold disk: the first read of each
file comes from Railway's storage, and the app's start read ~660 MB that way
(the Android CLI and its JVM, the apksim pack, Mesa, Python, X). One at a
time that is ~150 MB/s; 32 at a time, ~400-500 MB/s, so the front door starts
this at the sandbox's first exec and it is done before the app needs most of
it (spike/FINDINGS.md, "A faster start").

/app/prefetch.list says what to read: 'offset length path' runs of the pages
a start read on a cold disk, in the order it first opened each file. It is
written into the checkpoint by spike/railway/warm.sh. Each PATH (a file or a
folder, such as a split set's parts) is read whole as well, after the list.
"""
import os
import sys
import threading
import time

LIST = os.environ.get("PREFETCH_LIST", "/app/prefetch.list")
THREADS = int(os.environ.get("PREFETCH_THREADS", "32"))
CHUNK = 1 << 20


def runs():
    try:
        with open(LIST) as f:
            for line in f:
                off, ln, path = line.rstrip("\n").split(" ", 2)
                yield path, int(off), int(ln)
    except FileNotFoundError:
        pass
    for p in sys.argv[1:]:
        for root, _, names in os.walk(p) if os.path.isdir(p) else [("", [], [p])]:
            for n in names:
                f = os.path.join(root, n)
                try:
                    yield f, 0, os.path.getsize(f)
                except OSError:
                    pass


def main():
    t0 = time.monotonic()
    jobs = [(path, o, min(CHUNK, off + ln - o))
            for path, off, ln in runs() for o in range(off, off + ln, CHUNK)]
    jobs.reverse()  # pop() from the end takes them in order
    lock, fds, done = threading.Lock(), {}, [0]

    def work():
        while True:
            with lock:
                if not jobs:
                    return
                path, o, n = jobs.pop()
                if path not in fds:
                    try:
                        fds[path] = os.open(path, os.O_RDONLY)
                    except OSError:
                        fds[path] = -1
                fd = fds[path]
            if fd < 0:
                continue
            try:
                got = len(os.pread(fd, n, o))
            except OSError:
                got = 0
            with lock:
                done[0] += got

    threads = [threading.Thread(target=work) for _ in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    dt = time.monotonic() - t0
    print(f"prefetch: {done[0] / 1e6:.0f} MB in {dt:.2f} s", flush=True)


if __name__ == "__main__":
    main()
