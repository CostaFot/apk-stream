#!/usr/bin/env python3
"""pagemap.py ROOT... : every file under ROOT with pages in the page cache,
as 'atime_ns offset length path' runs of cached pages, sorted by the file's
atime and then offset. warm.sh drops the cache, starts a phone, and runs this:
the result is what a phone reads from disk, in the order it opened the files
(warm.sh sets every atime to 0 first, so relatime stamps the first read).
Hard links are listed once; /proc, /sys, /dev, /run and /tmp are skipped."""
import ctypes
import mmap
import os
import sys

libc = ctypes.CDLL("libc.so.6", use_errno=True)
libc.mmap.restype = ctypes.c_void_p
libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int,
                      ctypes.c_int, ctypes.c_long]
libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
libc.mincore.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
PAGE = os.sysconf("SC_PAGE_SIZE")
SKIP = ("/proc", "/sys", "/dev", "/run", "/tmp")


def cached(path, size):
    """(offset, length) of each run of the file's pages that are in the cache."""
    # O_NOATIME: looking must not stamp the atime that orders the list.
    fd = os.open(path, os.O_RDONLY | os.O_NOATIME)
    try:
        addr = libc.mmap(None, size, mmap.PROT_READ, mmap.MAP_SHARED, fd, 0)
        if addr in (None, ctypes.c_void_p(-1).value):
            return []
        n = (size + PAGE - 1) // PAGE
        vec = (ctypes.c_ubyte * n)()
        libc.mincore(addr, size, vec)
        libc.munmap(addr, size)
    finally:
        os.close(fd)
    out, start = [], None
    for i in range(n + 1):
        on = i < n and vec[i] & 1
        if on and start is None:
            start = i
        elif not on and start is not None:
            out.append((start * PAGE, min((i - start) * PAGE, size - start * PAGE)))
            start = None
    return out


def main():
    seen, rows = set(), []
    for root in sys.argv[1:]:
        for d, dirs, names in os.walk(root):
            if d.startswith(SKIP):
                dirs[:] = []
                continue
            for name in names:
                p = os.path.join(d, name)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if not os.path.isfile(p) or os.path.islink(p) or st.st_size == 0:
                    continue
                if (st.st_dev, st.st_ino) in seen:
                    continue
                seen.add((st.st_dev, st.st_ino))
                try:
                    rows += [(st.st_atime_ns, off, ln, p) for off, ln in cached(p, st.st_size)]
                except OSError:
                    pass
    rows.sort()
    for row in rows:
        print(*row)


if __name__ == "__main__":
    main()
