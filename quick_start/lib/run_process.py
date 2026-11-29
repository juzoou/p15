"""Running a single shell command with a timeout and resource statistics.

Public: Command, RunResult, run.
ProcessGroup is the internal building block shared with run_parallel.
"""
import itertools
import os
import shlex
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

import psutil

__all__ = ["Command", "RunResult", "run"]


def _quote(arg) -> str:
    arg = str(arg)
    return subprocess.list2cmdline([arg]) if os.name == "nt" else shlex.quote(arg)


@dataclass(frozen=True)
class Command:
    """A labelled shell command line."""
    label: str
    command: str

    @classmethod
    def of(cls, label: str, *parts) -> "Command":
        """Build a command from parts; every part is quoted for the shell."""
        return cls(label, " ".join(_quote(p) for p in parts))

    def with_args(self, *args) -> "Command":
        """The same command with extra (quoted) arguments appended."""
        return Command(self.label, " ".join([self.command, *(_quote(a) for a in args)]))


@dataclass(frozen=True)
class RunResult:
    """Outcome of one command (returned by run, run_parallel, solve and boost)."""
    label: str
    command: str
    code: int          # exit code (of the killed process, if it was killed)
    output: str        # stdout and stderr together
    status: str        # "ok" | "fail" | "timeout" | "ram_overflow"
    time: float        # seconds
    cpu_avg: float     # % of the whole machine
    cpu_peak: float
    ram_avg: float     # MB, whole process tree
    ram_peak: float

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def error(self) -> str:
        """One-line description of a failed run ('' if it succeeded)."""
        if self.ok:
            return ""
        return " ".join(self.output.split()) or self.status


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


class ProcessGroup:
    """Internal. A started shell command plus its process tree, measured with psutil.

    Shared by run (one group) and run_parallel (many groups). Output is drained
    in a background thread, so a chatty child can never block on a full pipe.
    """

    def __init__(self, command: str, cwd=None):
        self.process = subprocess.Popen(
            command,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            cwd=cwd,
        )
        self._started = time.perf_counter()
        self._ended: float | None = None
        self._chunks: list[str] = []
        self._reader = threading.Thread(target=self._drain, daemon=True)
        self._reader.start()

        try:
            self._root: psutil.Process | None = psutil.Process(self.process.pid)
        except psutil.Error:
            self._root = None
        self._tracked: dict[tuple[int, float], psutil.Process] = {}
        self._cpu_cores: list[float] = []
        self._ram_mb: list[float] = []
        self._tree()  # prime the CPU counters

    def _drain(self) -> None:
        for line in iter(self.process.stdout.readline, ""):
            self._chunks.append(line)

    def _tree(self) -> tuple[list[psutil.Process], bool]:
        """Current process tree (children first, root last) and whether any
        member was already known (CPU percentages need a previous reading)."""
        if self._root is None:
            return [], False
        try:
            procs = self._root.children(recursive=True)[::-1] + [self._root]
        except psutil.Error:
            self._tracked.clear()
            return [], False
        tree, seen, known = [], set(), False
        for p in procs:
            try:
                key = (p.pid, p.create_time())
                seen.add(key)
                if key in self._tracked:
                    known = True
                else:
                    p.cpu_percent(None)  # first call always returns 0.0
                    self._tracked[key] = p
                tree.append(self._tracked[key])
            except psutil.Error:
                pass
        for key in list(self._tracked):
            if key not in seen:
                del self._tracked[key]
        return tree, known

    # ---------- state ----------
    def _mark_ended(self) -> None:
        if self._ended is None:
            self._ended = time.perf_counter()

    def elapsed(self) -> float:
        return (self._ended or time.perf_counter()) - self._started

    def done(self) -> bool:
        if self.process.poll() is None:
            return False
        self._mark_ended()
        return True

    def wait(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds; True if the process has finished."""
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        self._mark_ended()
        return True

    # ---------- measuring ----------
    def sample(self) -> tuple[float, float]:
        """Take one reading: (CPU in cores, RAM in MB) of the whole tree."""
        tree, known = self._tree()
        cores = mb = 0.0
        for p in tree:
            try:
                cores += p.cpu_percent(None) / 100
                mb += p.memory_info().rss / 1024 / 1024
            except psutil.Error:
                pass
        if known:
            self._cpu_cores.append(cores)
            self._ram_mb.append(mb)
        return cores, mb

    def kill(self) -> None:
        tree, _ = self._tree()
        for p in tree:
            try:
                p.kill()
            except psutil.Error:
                pass
        try:
            self.process.kill()
        except OSError:
            pass
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        self._mark_ended()

    def result(self, label: str, command: str, status: str | None = None) -> RunResult:
        """Collect the final RunResult. `status` overrides ok/fail (e.g. "timeout")."""
        self._reader.join(timeout=1)
        code = self.process.returncode
        if code is None:
            code = -1
        if status is None:
            status = "ok" if code == 0 else "fail"
        ncpu = psutil.cpu_count() or 1
        cpu = [c / ncpu * 100 for c in self._cpu_cores]
        return RunResult(
            label=label,
            command=command,
            code=code,
            output="".join(self._chunks),
            status=status,
            time=self.elapsed(),
            cpu_avg=_mean(cpu),
            cpu_peak=max(cpu, default=0.0),
            ram_avg=_mean(self._ram_mb),
            ram_peak=max(self._ram_mb, default=0.0),
        )


def run(command: str, label: str = "Running...", show_output: bool = False,
        cwd=None, timeout: float | None = 30) -> RunResult:
    """Run one shell command, show a spinner, and report time, CPU and RAM.

    `timeout=None` means no limit. A command that exceeds it is killed together
    with its child processes and comes back with status "timeout".
    """
    group = ProcessGroup(command, cwd)
    spinner = itertools.cycle("|/-\\")
    status = None
    try:
        while not group.done():
            remaining = None if timeout is None else timeout - group.elapsed()
            if remaining is not None and remaining <= 0:
                status = "timeout"
                group.kill()
                break
            if group.wait(0.1 if remaining is None else min(0.1, remaining)):
                break
            group.sample()
            sys.stdout.write(f"\r{label} {next(spinner)}")
            sys.stdout.flush()
    except BaseException:
        group.kill()
        raise

    result = group.result(label, command, status)
    print(
        f"\r{label} {result.status} ({result.time:.1f}s) | "
        f"CPU: {result.cpu_avg:.1f}% avg, {result.cpu_peak:.1f}% peak | "
        f"RAM: {result.ram_avg:.1f}/{result.ram_peak:.1f} MB avg/peak"
    )
    if show_output:
        print(result.output, end="")
    return result
