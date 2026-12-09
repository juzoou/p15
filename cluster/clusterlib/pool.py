"""DynamicPool: the pool of lib.run_parallel, but commands can be added (and cancelled) while it runs.

lib/run_parallel.py is used as it is: DynamicPool subclasses its internal _Pool and reuses its
scheduling (one process per physical core, CPU/RAM budgets, RAM-overflow killing, track log).
Only what a static pool cannot do is added: submit(), cancel(), a per-command timeout, a
finish callback and a loop that does not end when the queue is empty.
"""
from __future__ import annotations

import threading
from typing import Callable

from lib.paths import ROOT
from lib.run_parallel import _Pool
from lib.run_process import Command, RunResult


class DynamicPool(_Pool):
    def __init__(self, on_finish: Callable[[int, Command, RunResult], None],
                 default_timeout: float = 600.0, cwd=ROOT, slots: int | None = None,
                 label_width: int = 26, **kwargs):
        # _Pool sizes its track log from the labels it is given: hand it one long dummy label.
        super().__init__([Command("x" * label_width, "")], default_timeout, cwd, **kwargs)
        self.commands.clear(); self.waiting.clear(); self.results.clear()
        if slots:  # override the detected number of physical cores
            self.max_processes = slots
            self.cpu_per_process = self.cpu_budget / slots
            self.ram_per_process = self.ram_budget_mb / slots
        self._on_finish = on_finish          # called under the pool lock: must only enqueue, never block
        self._timeouts: dict[int, float] = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()

    # ---------- public API (thread-safe) ----------
    def submit(self, command: Command, timeout: float | None = None) -> int:
        """Queue a command; returns its index."""
        with self._lock:
            i = len(self.commands)
            self.commands.append(command)
            self.results.append(None)
            self._timeouts[i] = timeout or self.timeout
            self.waiting.append(i)
        self._wake.set()
        return i

    def cancel(self, i: int) -> bool:
        """Drop a waiting command or kill a running one. True if there was something to cancel."""
        with self._lock:
            if i in self.waiting:
                self.waiting.remove(i)
                command = self.commands[i]
                result = RunResult(command.label, command.command, -1, "", "cancelled", 0.0, 0.0, 0.0, 0.0, 0.0)
                self.results[i] = result
                self._on_finish(i, command, result)
                return True
            if i in self.running:
                self._kill(i, "cancelled")
                return True
        return False

    def idle(self) -> bool:
        with self._lock:
            return not self.waiting and not self.running

    def stats(self) -> dict:
        with self._lock:
            return {
                "running": [self.commands[i].label for i in self.running],
                "waiting": len(self.waiting),
                "slots": self.max_processes,
            }

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    # ---------- the loop ----------
    def serve(self) -> None:
        """Run until stop(); kills what is still running on the way out."""
        try:
            while not self._stop.is_set():
                try:
                    self._step()
                except Exception as exc:  # a broken step must not kill the node
                    print(f"[pool] step failed: {exc!r}")
                self._wake.wait(self.refresh_s)
                self._wake.clear()
        finally:
            with self._lock:
                for group in self.running.values():
                    group.kill()

    # ---------- hooks into _Pool ----------
    def _step(self) -> None:
        with self._lock:
            super()._step()

    def _finish(self, i, group, status) -> None:
        super()._finish(i, group, status)
        self._on_finish(i, self.commands[i], self.results[i])

    def _contain_time(self) -> None:
        for i, group in list(self.running.items()):
            if group.elapsed() > self._timeouts.get(i, self.timeout):
                self._kill(i, "timeout")
