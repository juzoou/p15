"""Newline-delimited JSON over TCP.

Node -> center: hello, keepalive, task_ack, accept, reject, result, solution
Center -> node: welcome, pong, task, command, cancel, cancel_task, get_solution, ack_result
"""
from __future__ import annotations

import json
import queue
import socket
import threading

MAX_LINE = 1 << 30  # a solution file can be megabytes


class Channel:
    """One TCP connection. send() never blocks (a writer thread does the sending)."""

    def __init__(self, sock: socket.socket):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        self.sock = sock
        self._rfile = sock.makefile("rb")
        self._out: queue.Queue[bytes | None] = queue.Queue()
        self.closed = threading.Event()
        threading.Thread(target=self._write_loop, daemon=True).start()

    def send(self, type: str, **fields) -> bool:
        if self.closed.is_set():
            return False
        self._out.put((json.dumps({"type": type, **fields}, separators=(",", ":")) + "\n").encode("utf-8"))
        return True

    def recv(self) -> dict | None:
        """Next message, or None when the connection is closed."""
        while True:
            try:
                line = self._rfile.readline(MAX_LINE)
            except (OSError, ValueError):
                return None
            if not line:
                return None
            try:
                return json.loads(line)
            except ValueError:
                continue  # garbage line: skip it

    def _write_loop(self) -> None:
        while True:
            data = self._out.get()
            if data is None:
                return
            try:
                self.sock.sendall(data)
            except OSError:
                self.close()
                return

    def close(self) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        self._out.put(None)
        for call in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                call()
            except OSError:
                pass
