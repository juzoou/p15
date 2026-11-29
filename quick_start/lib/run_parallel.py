"""A resource-aware process pool.

Public: run_parallel. TrackLogger and _Pool are internal.
"""
import os
import sys
import threading
import time

import psutil

from .run_process import Command, ProcessGroup, RunResult

__all__ = ["run_parallel"]

RESET, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
GREEN, RED = "\033[32m", "\033[31m"
TRACK_COLOR = DIM


class TrackLogger:
    """Each CPU core is a column ("track"). A process occupies a track from its
    start record (┬) to its end record (┴); rows in between show │."""

    def __init__(self, n_tracks: int, cell_width: int = 20):
        self.w = cell_width
        self.tracks: list[object | None] = [None] * n_tracks
        self.where: dict[object, int] = {}
        self.t0 = time.perf_counter()
        self._lock = threading.Lock()

        self.color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
        if self.color and os.name == "nt":
            os.system("")  # enables ANSI escape processing in the Windows console

        self._header()

    # ---------- formatting ----------
    def _paint(self, text: str, *styles: str) -> str:
        styles = [s for s in styles if s]
        if not self.color or not text or not styles:
            return text
        return "".join(styles) + text + RESET

    def _start_cell(self, label: str) -> str:
        """'┬' in the track style, label in normal text. Padding uses plain length."""
        text = f"┬ {label}"
        if len(text) > self.w:
            text = text[: self.w - 1] + "…"
        return self._paint(text[0], TRACK_COLOR) + text[1:] + " " * (self.w - len(text))

    def _cell(self, text: str, *styles: str) -> str:
        """Truncate/pad using the PLAIN text length, then color only the text."""
        if len(text) > self.w:
            text = text[: self.w - 1] + "…"
        return self._paint(text, *styles) + " " * (self.w - len(text))

    def _print(self, cells: list[str]) -> None:
        elapsed = self._paint(f"{time.perf_counter() - self.t0:.2f}s".rjust(9), DIM)
        print(f"{elapsed}  " + "  ".join(cells))

    def _header(self) -> None:
        cells = [self._cell(f"core {i}", BOLD) for i in range(len(self.tracks))]
        print(self._paint("time".rjust(9), BOLD) + "  " + "  ".join(cells))

    def _base(self) -> list[str]:
        return [
            self._cell("│", TRACK_COLOR) if k is not None else self._cell("")
            for k in self.tracks
        ]

    # ---------- events ----------
    def start(self, key, label: str) -> None:
        with self._lock:
            idx = next((i for i, k in enumerate(self.tracks) if k is None), None)
            if idx is None:  # more processes than tracks: add one
                self.tracks.append(None)
                idx = len(self.tracks) - 1
                self._header()
            cells = self._base()
            cells[idx] = self._start_cell(label)
            self.tracks[idx] = key
            self.where[key] = idx
            self._print(cells)

    def end(self, key, status: str, ok: bool) -> None:
        with self._lock:
            idx = self.where.pop(key, None)
            if idx is None:
                return
            cells = self._base()
            cells[idx] = self._cell(f"┴ {status}", DIM, GREEN if ok else RED)
            self.tracks[idx] = None
            self._print(cells)


class _Pool:
    """Starts commands while CPU and RAM budgets allow; kills on timeout or on
    sustained RAM overflow (the heaviest process first)."""

    def __init__(self, commands: list[Command], timeout: float, cwd,
                 refresh_s: float = 0.5, ram_fraction: float = 0.9,
                 ram_hold_s: float = 4.0):
        self.commands = list(commands)
        self.timeout = timeout
        self.cwd = cwd
        self.refresh_s = refresh_s
        self.ram_hold_s = ram_hold_s

        self.max_processes = psutil.cpu_count(logical=False) or psutil.cpu_count() or 1
        self.cpu_budget = psutil.cpu_count(logical=True) or self.max_processes
        self.cpu_per_process = self.cpu_budget / self.max_processes
        self.ram_budget_mb = psutil.virtual_memory().available * ram_fraction / 1024 / 1024
        self.ram_per_process = self.ram_budget_mb / self.max_processes

        self.waiting = list(range(len(self.commands)))          # indices, in order
        self.running: dict[int, ProcessGroup] = {}              # index -> group
        self.results: list[RunResult | None] = [None] * len(self.commands)
        self.overflow_since: float | None = None

        width = max([len(c.label) for c in self.commands] + [12]) + 2
        self.log = TrackLogger(self.max_processes, width)

    def run(self) -> list[RunResult]:
        try:
            while True:
                self._step()
                if not self.waiting and not self.running:
                    break
                time.sleep(self.refresh_s)
        except BaseException:  # Ctrl-C included: leave no orphaned solvers behind
            for group in self.running.values():
                group.kill()
            raise
        return self.results

    def _step(self) -> None:
        for i, group in list(self.running.items()):
            if group.done():
                self._finish(i, group, None)

        usage = {i: group.sample() for i, group in self.running.items()}
        current_cpu = sum(cpu for cpu, _ in usage.values())
        current_ram = sum(ram for _, ram in usage.values())
        self._contain_memory(usage, current_ram)
        self._contain_time()

        if self.waiting and self._can_start(current_cpu, current_ram):
            self._open()

    def _can_start(self, current_cpu: float, current_ram: float) -> bool:
        if len(self.running) >= self.max_processes:
            return False
        if current_cpu > self.cpu_budget - self.cpu_per_process:
            return False
        if current_ram > self.ram_budget_mb - self.ram_per_process:
            return False
        return True

    def _open(self) -> None:
        i = self.waiting.pop(0)
        command = self.commands[i]
        self.running[i] = ProcessGroup(command.command, self.cwd)
        self.log.start(i, command.label)

    def _finish(self, i: int, group: ProcessGroup, status: str | None) -> None:
        command = self.commands[i]
        result = group.result(command.label, command.command, status)
        self.results[i] = result
        del self.running[i]
        if status is None:
            self.log.end(i, f"done ({result.code})", ok=result.ok)
        else:
            self.log.end(i, f"killed: {result.status}", ok=False)

    def _kill(self, i: int, status: str) -> None:
        group = self.running[i]
        group.kill()
        self._finish(i, group, status)

    def _contain_memory(self, usage: dict[int, tuple[float, float]], current_ram: float) -> None:
        if current_ram <= self.ram_budget_mb:
            self.overflow_since = None
            return
        now = time.perf_counter()
        if self.overflow_since is None:
            self.overflow_since = now
        elif now - self.overflow_since > self.ram_hold_s:
            heaviest = max(usage, key=lambda i: usage[i][1])
            self._kill(heaviest, "ram_overflow")
            self.overflow_since = None  # give the freed memory time to show up

    def _contain_time(self) -> None:
        for i, group in list(self.running.items()):
            if group.elapsed() > self.timeout:
                self._kill(i, "timeout")


def run_parallel(commands: list[Command], timeout: float = 60, cwd=None) -> list[RunResult]:
    """Run commands in a resource-aware pool and block until all are done.

    Starts at most one process per physical core and only while CPU and RAM
    budgets allow. A command running longer than `timeout` seconds is killed
    (status "timeout"); if total RAM stays over budget the heaviest command is
    killed (status "ram_overflow"). Killed commands are not retried; the caller
    decides what to do with them. Ctrl-C kills everything still running.

    Results come back in the order of `commands`. Their `time` is accurate to
    the pool's refresh interval (0.5 s).
    """
    if not commands:
        return []
    return _Pool(commands, timeout, cwd).run()
