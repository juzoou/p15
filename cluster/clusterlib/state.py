"""Cluster state = replay of an append-only journal.

Every fact the center learns or decides is appended to journal.jsonl (flushed and fsync'ed) BEFORE
anything depends on it. A restarted center replays the file and is exactly where it was: same
tasks, same published queue, same results, same phase. Commands that were in flight are
reconciled with the nodes when they reconnect (see Center._on_hello).
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

PHASES = ["init", "prepare", "solve", "boost", "collect", "done"]
OPEN = ("queued", "assigned", "accepted")          # command states that still need work


@dataclass
class Task:
    id: str
    sha: str
    valid: bool
    solvable: bool
    bound: int | None            # F upper bound (None when the task is invalid)
    error: str = ""
    closed: bool = False         # a solution reached the bound: nothing more to do
    holders: dict[str, int] = field(default_factory=dict)   # node ip -> best verified score it holds
    collected: dict | None = None                           # {"node", "score", "path"}

    @property
    def usable(self) -> bool:
        return self.valid and self.solvable

    @property
    def best(self) -> int | None:
        return max(self.holders.values(), default=None)

    @property
    def best_node(self) -> str | None:
        return max(self.holders, key=self.holders.get, default=None)


@dataclass
class Cmd:
    id: str
    kind: str                    # "solve" | "boost"
    task: str
    solver: str                  # solver label, or "boost"
    state: str = "queued"        # queued | assigned | accepted | done | skipped
    node: str | None = None
    seconds: int = 0             # boost only
    score: int | None = None
    status: str = ""
    solved: bool = False
    time: float = 0.0
    error: str = ""
    improved: bool = False


class ClusterState:
    def __init__(self):
        self.phase = "init"
        self.phase_t: dict[str, float] = {}
        self.event_start: float | None = None
        self.tasks: dict[str, Task] = {}
        self.cmds: dict[str, Cmd] = {}          # insertion order = queue order (solve), then boosts
        self.solvers: list[str] = []            # solver labels in priority order (columns of the map)

    # ---- queries ----
    def of_kind(self, kind: str):
        return [c for c in self.cmds.values() if c.kind == kind]

    def open_cmds(self, kind: str):
        return [c for c in self.cmds.values() if c.kind == kind and c.state in OPEN]

    def active_on(self, node: str, kind: str = "solve") -> int:
        return sum(1 for c in self.cmds.values() if c.kind == kind and c.node == node and c.state in ("assigned", "accepted"))

    # ---- the one mutation entry point ----
    def apply(self, ev: dict) -> None:
        e = ev["e"]
        if e == "start":
            self.event_start = ev["epoch"]
        elif e == "phase":
            self.phase = ev["phase"]
            self.phase_t[ev["phase"]] = ev["t"]
        elif e == "task":
            self.tasks[ev["id"]] = Task(ev["id"], ev["sha"], ev["valid"], ev["solvable"], ev["bound"], ev.get("error", ""))
        elif e == "queue":
            self.solvers = ev["solvers"]
            for task, solver in ev["cmds"]:
                cid = f"{task}@{solver}"
                self.cmds[cid] = Cmd(cid, "solve", task, solver)
        elif e == "assign":
            c = self.cmds[ev["cmd"]]
            c.state, c.node = "assigned", ev["node"]
        elif e == "accept":
            c = self.cmds[ev["cmd"]]
            if c.state in OPEN:
                c.state = "accepted"
        elif e == "requeue":
            c = self.cmds[ev["cmd"]]
            c.state = "queued"
            if c.kind == "solve":
                c.node = None
        elif e == "result":
            c = self.cmds[ev["cmd"]]
            c.state = "done"
            c.node = ev["node"]
            c.score, c.status, c.solved = ev["score"], ev["status"], ev["solved"]
            c.time, c.error, c.improved = ev["time"], ev.get("error", ""), ev.get("improved", False)
            if ev.get("node_best") is not None:
                self.tasks[c.task].holders[ev["node"]] = ev["node_best"]
        elif e == "skip":
            for cid in ev["cmds"]:
                if cid in self.cmds and self.cmds[cid].state in OPEN:
                    self.cmds[cid].state = "skipped"
        elif e == "close":
            self.tasks[ev["task"]].closed = True
        elif e == "boost_plan":
            for b in ev["cmds"]:
                self.cmds[b["id"]] = Cmd(b["id"], "boost", b["task"], "boost", node=b["node"], seconds=b["seconds"])
        elif e == "solution":
            self.tasks[ev["task"]].collected = {"node": ev["node"], "score": ev["score"], "path": ev["path"]}


class Journal:
    """Append-only JSON-lines file."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._f = None

    def replay(self, state: ClusterState) -> int:
        """Apply every stored event to `state`; returns how many.

        A torn last line (the center died mid-write) is cut off, so later appends start clean.
        """
        n, good = 0, 0
        if self.path.is_file():
            with open(self.path, "rb") as f:
                for line in f:
                    try:
                        state.apply(json.loads(line))
                    except (ValueError, KeyError):
                        break
                    n += 1
                    good += len(line)
            if good < self.path.stat().st_size:
                with open(self.path, "r+b") as f:
                    f.truncate(good)
        return n

    def append(self, state: ClusterState, **ev) -> None:
        """Write the event to disk, then apply it."""
        ev["t"] = ev.get("t", time.time())
        line = json.dumps(ev, separators=(",", ":")) + "\n"
        with self._lock:
            if self._f is None:
                self._f = open(self.path, "a", encoding="utf-8")
            self._f.write(line)
            self._f.flush()
            os.fsync(self._f.fileno())
        state.apply(ev)
