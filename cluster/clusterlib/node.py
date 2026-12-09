"""The node (client): connects to the center, keeps alive, accepts tasks and commands.

The node only LISTENS. The center knows the node addresses and connects to them, so nodes
need no configuration about the center. A new center connection replaces the old one.

Operations:
    keep-alive         periodic `keepalive` (+ load), the center answers `pong`; silence -> the link is dropped and the center reconnects
    accept task file   `task` -> stored under workdir/tasks, `task_ack` (with a local format/solvability check)
    execute command    `command kind=solve` -> `accept`, runs in the DynamicPool, then `result` with the score
    boost command      `command kind=boost` -> `accept`, runs ONE AT A TIME (the booster is multi-threaded)
    send solution      `get_solution` -> `solution` (best file this node has for the task)

Everything a result needs to survive is on disk (workdir/outbox, workdir/best.json), so a
restarted center - or node - loses nothing: unacknowledged results are re-sent after every `hello`.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

from lib.paths import ROOT
from lib.run_process import RunResult
from lib.solve import boost
from lib.solvers import locate
from lib.verify import CheckResult, check_task, verify

from .pool import DynamicPool
from .protocol import Channel

_SAFE = re.compile(r"[^A-Za-z0-9._@-]")


def log(msg: str) -> None:
    print(f"[node {time.strftime('%H:%M:%S')}] {msg}", flush=True)


@dataclass
class Job:
    cmd_id: str
    kind: str                 # "solve" | "boost"
    task_id: str
    label: str                # solver label or "boost"
    out: Path
    seconds: int = 0          # boost only
    index: int = -1           # pool index (solve only)
    state: str = "queued"     # queued | running | done | cancelled
    cancelled: bool = False


class Node:
    def __init__(self, port: int = 7778, listen_host: str = "0.0.0.0", workdir: str | Path = "node_work",
                 authors: str = "tjas", token: str = "", slots: int | None = None,
                 solve_timeout: float = 600.0, boost_waits_for_pool: bool = True):
        self.port, self.listen_host = port, listen_host
        self.token = token
        self.name = f"{socket.gethostname()}:{port}"
        self.workdir = Path(workdir).resolve()
        for sub in ("tasks", "solutions", "outbox"):
            (self.workdir / sub).mkdir(parents=True, exist_ok=True)
        self.boost_waits_for_pool = boost_waits_for_pool

        self.solvers = {c.label: c for c in locate(authors.replace("b", ""))}   # the booster is not a solver
        self.keepalive_s = 5.0
        self.last_rx = time.time()

        self._lock = threading.RLock()
        self.jobs: dict[str, Job] = {}
        self._by_index: dict[int, str] = {}
        self.tasks: dict[str, str] = {p.name: self._sha(p.read_bytes()) for p in (self.workdir / "tasks").iterdir()}
        self.best: dict[str, dict] = self._load_best()          # task -> {score, path, label}
        self.unacked: dict[str, dict] = self._load_outbox()      # cmd_id -> result message
        self.ch: Channel | None = None

        self._done_q: queue.Queue[tuple[str, RunResult]] = queue.Queue()
        self._boost_q: queue.Queue[str] = queue.Queue()
        self._boosting: str | None = None
        self._boost_count = 0
        self.pool = DynamicPool(lambda i, command, result: self._done_q.put((self._by_index.get(i, ""), result)),
                                solve_timeout, slots=slots)

    # ------------------------------------------------------------------ run
    def run(self) -> None:
        log(f"{len(self.solvers)} solvers, {self.pool.max_processes} slots")
        for target in (self.pool.serve, self._finisher, self._boost_worker):
            threading.Thread(target=target, daemon=True).start()
        srv = socket.socket()
        if os.name != "nt":                      # on Windows SO_REUSEADDR hides "port in use" behind WinError 10013
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind((self.listen_host, self.port))
        except OSError as exc:
            raise SystemExit(f"cannot listen on port {self.port}: {exc}\n"
                             f"Is another node (or program) using it? Change PORT in run_node.py and the "
                             f"matching entry in `nodes` in run_center.py.")
        srv.listen(8)
        srv.settimeout(1.0)       # a blocking accept() cannot be interrupted by Ctrl+C on Windows
        log(f"listening on {self.listen_host}:{self.port}, waiting for the center (Ctrl+C stops the node)")
        try:
            while True:
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                threading.Thread(target=self._serve_connection, args=(conn, addr[0]), daemon=True).start()
        except KeyboardInterrupt:
            log("stopping")
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        """Stop the pool, drop the connection and kill every solver/booster process that is still running."""
        self.pool.stop()
        if self.ch is not None:
            self.ch.close()
        try:
            children = psutil.Process().children(recursive=True)
        except psutil.Error:
            children = []
        for child in children:
            try:
                child.kill()
            except psutil.Error:
                pass
        if children:
            log(f"killed {len(children)} running process(es); their results are lost, the center will requeue them")

    def _serve_connection(self, conn: socket.socket, peer: str) -> None:
        conn.settimeout(10)                                   # the center speaks first
        ch = Channel(conn)
        welcome = ch.recv()
        if not welcome or welcome.get("type") != "welcome" or welcome.get("token", "") != self.token:
            log(f"connection from {peer} refused (no welcome or wrong token)")
            ch.close()
            return
        conn.settimeout(None)
        if self.ch is not None:                               # the center reconnected: the old link is stale
            self.ch.close()
        log(f"center {peer} connected")
        self.keepalive_s = float(welcome.get("keepalive_s", self.keepalive_s))
        self._session(ch)
        log(f"center {peer} disconnected")

    def _session(self, ch: Channel) -> None:
        self.ch = ch
        self.last_rx = time.time()
        with self._lock:
            # queued/running jobs, plus finished ones whose result the center has not acknowledged yet
            jobs = {j.cmd_id: j.state for j in self.jobs.values()
                    if j.state in ("queued", "running") or j.cmd_id in self.unacked}
            pending = list(self.unacked.values())
        ch.send("hello", name=self.name, solvers=list(self.solvers),
                slots=self.pool.max_processes, tasks=dict(self.tasks), jobs=jobs)
        for result in pending:                                # results that finished while nobody listened
            ch.send(**result)
        stop = threading.Event()
        threading.Thread(target=self._keepalive, args=(ch, stop), daemon=True).start()
        try:
            while (msg := ch.recv()) is not None:
                self.last_rx = time.time()
                try:
                    self._handle(ch, msg)
                except Exception as exc:
                    log(f"error handling {msg.get('type')}: {exc!r}")
                    ch.send("error", message=repr(exc), about=msg.get("type"))
        finally:
            stop.set()
            ch.close()
            if self.ch is ch:
                self.ch = None

    def _keepalive(self, ch: Channel, stop: threading.Event) -> None:
        while not stop.wait(self.keepalive_s):
            if time.time() - self.last_rx > 4 * self.keepalive_s:
                log("center is silent: dropping the connection")
                ch.close()
                return
            ch.send("keepalive", **self._stats())

    def _stats(self) -> dict:
        s = self.pool.stats()
        return {"running": s["running"], "waiting": s["waiting"], "slots": s["slots"],
                "boosting": self._boosting, "boost_queue": self._boost_q.qsize(),
                "cpu": psutil.cpu_percent(None), "ram": psutil.virtual_memory().percent}

    # ------------------------------------------------------------- messages
    def _handle(self, ch: Channel, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "pong":
            pass
        elif kind == "task":
            self._on_task(ch, msg)
        elif kind == "command":
            self._on_command(ch, msg)
        elif kind == "cancel":
            for cmd_id in msg.get("cmd_ids", []):
                self._cancel(lambda j: j.cmd_id == cmd_id)
        elif kind == "cancel_task":
            self._cancel(lambda j: j.task_id == msg["task_id"])
        elif kind == "get_solution":
            self._on_get_solution(ch, msg)
        elif kind == "ack_result":
            with self._lock:
                self.unacked.pop(msg["cmd_id"], None)
            self._outbox_path(msg["cmd_id"]).unlink(missing_ok=True)

    # ----- tasks
    @staticmethod
    def _sha(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()[:16]

    def _on_task(self, ch: Channel, msg: dict) -> None:
        data = msg["text"].encode("utf-8")
        path = self.workdir / "tasks" / msg["task_id"]
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)
        sha = self._sha(data)
        self.tasks[msg["task_id"]] = sha
        check = check_task(path)
        ch.send("task_ack", task_id=msg["task_id"], sha=sha, ok=sha == msg.get("sha", sha),
                valid=check.valid_format, solvable=check.solvable)

    # ----- commands
    def _solution_path(self, task_id: str, name: str) -> Path:
        return self.workdir / "solutions" / task_id / f"{name}.txt"

    def _on_command(self, ch: Channel, msg: dict) -> None:
        cmd_id, task_id, kind = msg["cmd_id"], msg["task_id"], msg["kind"]
        with self._lock:
            known = self.jobs.get(cmd_id)
            if known is not None:                         # the center asks again: just confirm
                ch.send("accept", cmd_id=cmd_id)
                if cmd_id in self.unacked:
                    ch.send(**self.unacked[cmd_id])
                return
            if task_id not in self.tasks:
                return self._reject(ch, cmd_id, "unknown task")
            if kind == "solve":
                solver = self.solvers.get(msg["solver"])
                if solver is None:
                    return self._reject(ch, cmd_id, f"unknown solver {msg['solver']}")
                out = self._solution_path(task_id, solver.label)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.unlink(missing_ok=True)               # a stale file must never pass for a result
                job = Job(cmd_id, "solve", task_id, solver.label, out)
                command = solver.with_args((self.workdir / "tasks" / task_id).resolve(), out.resolve())
                job.index = self.pool.submit(command, msg.get("timeout"))
                self._by_index[job.index] = cmd_id
                self.jobs[cmd_id] = job
            elif kind == "boost":
                if task_id not in self.best:
                    return self._reject(ch, cmd_id, "no solution to boost")
                job = Job(cmd_id, "boost", task_id, "boost", Path(), seconds=int(msg["seconds"]))
                self.jobs[cmd_id] = job
                self._boost_q.put(cmd_id)
            else:
                return self._reject(ch, cmd_id, f"unknown kind {kind}")
        ch.send("accept", cmd_id=cmd_id)

    @staticmethod
    def _reject(ch: Channel, cmd_id: str, reason: str) -> None:
        ch.send("reject", cmd_id=cmd_id, reason=reason)

    def _cancel(self, match) -> None:
        with self._lock:
            victims = [j for j in self.jobs.values() if j.state in ("queued", "running") and match(j)]
        for job in victims:
            job.cancelled = True
            if job.kind == "solve":
                self.pool.cancel(job.index)               # waiting -> dropped, running -> killed
            job.state = "cancelled"
        if victims:
            log(f"cancelled {[j.cmd_id for j in victims]}")

    # ----- results
    def _finisher(self) -> None:
        """Verifies finished solves (off the pool thread) and publishes their results."""
        while True:
            cmd_id, run = self._done_q.get()
            job = self.jobs.get(cmd_id)
            if job is None or job.cancelled:
                continue
            check = verify(job.out) if job.out.is_file() else None
            self._publish(job, run, check)

    def _publish(self, job: Job, run: RunResult, check: CheckResult | None) -> None:
        valid = bool(check and check.valid and check.solved)   # a file counts only if every tile is placed
        improved = False
        with self._lock:
            if valid:
                current = self.best.get(job.task_id)
                if current is None or check.score > current["score"]:
                    self.best[job.task_id] = {"score": check.score, "path": str(job.out), "label": job.label}
                    improved = True
                    self._save_best()
            best = self.best.get(job.task_id)
        msg = dict(
            type="result", cmd_id=job.cmd_id, task_id=job.task_id, kind=job.kind, solver=job.label,
            status=run.status, code=run.code, time=round(run.time, 2),
            cpu_peak=round(run.cpu_peak, 1), ram_peak=round(run.ram_peak, 1),
            valid=valid, solved=valid,
            score=check.score if valid else None, moves=check.moves if check else 0,
            error="" if (valid and run.ok) else self._why(check, run)[:300],
            improved=improved, node_best=best["score"] if best else None,
        )
        job.state = "done"
        with self._lock:
            self.unacked[job.cmd_id] = msg
        self._outbox_path(job.cmd_id).write_text(json.dumps(msg), encoding="utf-8")
        ch = self.ch
        if ch:
            ch.send(**msg)
        log(f"{job.cmd_id}: {run.status}, score={msg['score']}")

    @staticmethod
    def _why(check: CheckResult | None, run: RunResult) -> str:
        if check is None:
            return run.error or "no output file"
        if not check.valid:
            return check.error
        if not check.solved:
            return f"not solved: {check.placed_tiles} of {check.tile_count} tiles placed"
        return run.error

    # ----- boost: one at a time
    def _boost_worker(self) -> None:
        while True:
            job = self.jobs[self._boost_q.get()]
            if job.cancelled:
                continue
            while self.boost_waits_for_pool and not self.pool.idle() and not job.cancelled:
                time.sleep(1.0)                           # never fight the solvers for the cores
            if job.cancelled:
                continue
            with self._lock:
                source = Path(self.best[job.task_id]["path"])
            self._boost_count += 1
            job.out = self._solution_path(job.task_id, f"boost_{self._boost_count}")
            job.state, self._boosting = "running", job.cmd_id
            try:
                run = boost(source, job.out, job.seconds)  # lib.solve.boost, unchanged
            except Exception as exc:
                run = RunResult("boost", "", -1, repr(exc), "fail", 0, 0, 0, 0, 0)
            self._boosting = None
            if job.cancelled:
                continue
            self._publish(job, run, verify(job.out) if job.out.is_file() else None)

    # ----- solutions
    def _on_get_solution(self, ch: Channel, msg: dict) -> None:
        with self._lock:
            best = self.best.get(msg["task_id"])
        if best is None or not Path(best["path"]).is_file():
            ch.send("solution", req_id=msg["req_id"], task_id=msg["task_id"], error="no solution")
            return
        ch.send("solution", req_id=msg["req_id"], task_id=msg["task_id"], score=best["score"],
                label=best["label"], text=Path(best["path"]).read_text(encoding="utf-8"))

    # ----- persistence
    def _outbox_path(self, cmd_id: str) -> Path:
        return self.workdir / "outbox" / (_SAFE.sub("_", cmd_id) + ".json")

    def _load_outbox(self) -> dict[str, dict]:
        out = {}
        for p in (self.workdir / "outbox").glob("*.json"):
            try:
                msg = json.loads(p.read_text(encoding="utf-8"))
                out[msg["cmd_id"]] = msg
                self.jobs[msg["cmd_id"]] = Job(msg["cmd_id"], msg["kind"], msg["task_id"], msg["solver"],
                                               Path(), state="done")
            except (ValueError, KeyError, OSError):
                pass
        return out

    def _load_best(self) -> dict[str, dict]:
        try:
            return json.loads((self.workdir / "best.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_best(self) -> None:
        tmp = self.workdir / "best.json.part"
        tmp.write_text(json.dumps(self.best), encoding="utf-8")
        tmp.replace(self.workdir / "best.json")