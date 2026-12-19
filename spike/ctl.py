"""Minimal client for an apksim instance's control socket.

Wire format (found by poking it): send one text line per command; the reply is
"OK <n>\\n" followed by exactly n bytes of payload. One connection takes any
number of commands in sequence.
"""

import os
import socket


class Ctl:
    def __init__(self, instance: str):
        path = os.path.expanduser(f"~/.apksim/run/{instance}/control.sock")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.buf = b""

    def _read_line(self) -> bytes:
        while b"\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("control socket closed")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return line

    def _read_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(max(65536, n - len(self.buf)))
            if not chunk:
                raise ConnectionError("control socket closed")
            self.buf += chunk
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def cmd(self, line: str) -> bytes:
        self.sock.sendall(line.encode() + b"\n")
        header = self._read_line().decode()
        status, _, size = header.partition(" ")
        if status != "OK":
            raise RuntimeError(f"{line!r} -> {header}")
        return self._read_exact(int(size))

    def close(self):
        self.sock.close()
