"""The center (orchestrator).

Pipeline (the numbers are the steps of the spec):
    prepare  1  check the nodes are connected, load the tasks, check solvability, F upper bound, share them
    solve    2  publish the queue of (task, solver) commands, solver-major in priority order
             3-5  node accepts -> center stores accept -> node solves, publishes result
             a task whose score reaches its upper bound is closed: its other commands are dropped
    boost    6  divide the remaining time per task (with margin), publish boost commands
             7-9  node accepts -> center stores accept -> node boosts (one at a time), publishes result
    collect  10 request the solutions

The queue is published incrementally (each node holds at most slots + prefetch commands) so that the
global priority order is respected, a dead node's work can be re-assigned, and a closed task wastes
nothing. Everything is journaled; see state.py.
"""
from __future__ import annotations

import fnmatch
import re
import socket
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from f_bound import upper_bound
from lib.puzzle import _parse_input
from lib.verify import check_task, verify

from .monitor import serve_http, status_line
from .protocol import Channel
from .settings import Settings
from .state import OPEN, PHASES, ClusterState, Journal

TASK_ID = re.compile(r"[A-Za-z0-9._-]+")


class NodeLink:
    """What the center knows about one node. `ip` is the entry of settings.nodes (also its identity)."""

    def __init__(self, ip: str, default_port: int):
        self.ip = ip
        host, _, port = ip.partition(":")
        self.addr = (host, int(port) if port else default_port)
        self.ch: Channel | None = None
        self.connected = False
        self.ever = False
        self.last_seen = time.time()
        self.last_alert = 0.0
        self.lost = False
        self.requeued = False
        self.solvers: list[str] = []
        self.slots = 1
        self.tasks: dict[str, str] = {}       # task id -> sha the node confirmed
        self.sent: set[str] = set()           # tasks sent on this connection
        self.stats: dict = {}


def order_solvers(labels: list[str], patterns: list[str]) -> list[str]:
    """Priority order: labels matching the first pattern, then the second, ...; the rest last."""
    out: list[str] = []
    for pattern in patterns:
        out += [l for l in labels if fnmatch.fnmatch(l, pattern) and l not in out]
    return out + [l for l in labels if l not in out]


class Center:
    def __init__(self, settings: Settings, fresh: bool = False):
        self.s = settings
        self.dir = Path(settings.state_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        jpath = self.dir / "journal.jsonl"
        if fresh and jpath.exists():
            jpath.rename(self.dir / f"journal.{int(time.time())}.old")
        self.state = ClusterState()
        self.journal = Journal(jpath)
        replayed = self.journal.replay(self.state)
        self.lock = threading.RLock()
        self.links = {n: NodeLink(n, settings.node_port) for n in settings.nodes}
        self.alerts: deque[tuple[float, str, str]] = deque(maxlen=100)
        self.started = time.time()
        self._waiters: dict[str, dict] = {}
        self._texts: dict[str, str] = {}
        self._tty = __import__("sys").stdout.isatty()
        if replayed:
            self.alert(f"recovered {replayed} journal events; phase={self.state.phase}", "INFO")
            if self.state.phase == "done":
                self.alert("this journal belongs to a finished event; set FRESH = True in run_center.py "
                           "to start a new one", "INFO")

    # =================================================================== helpers
    def J(self, **ev) -> None:
        self.journal.append(self.state, **ev)

    def alert(self, msg: str, level: str = "ALERT") -> None:
        self.alerts.append((time.time(), level, msg))
        color = {"ALERT": "\033[1;31m", "WARN": "\033[33m", "INFO": "\033[36m"}.get(level, "") if self._tty else ""
        print(f"{color}[{time.strftime('%H:%M:%S')}] {level}: {msg}{chr(27) + '[0m' if color else ''}", flush=True)

    @property
    def deadline(self) -> float:
        return (self.state.event_start or time.time()) + self.s.event_minutes * 60

    def connected_links(self) -> list[NodeLink]:
        return [l for l in self.links.values() if l.connected]

    def broadcast(self, type: str, **fields) -> None:
        for l in self.connected_links():
            l.ch.send(type, **fields)

    # =================================================================== network
    def _node_loop(self, link: NodeLink) -> None:
        """Keeps one connection to one node alive for as long as the center runs (the center initiates)."""
        while True:
            try:
                sock = socket.create_connection(link.addr, timeout=5)
            except OSError:
                time.sleep(1.0)                                # not up (yet): the watchdog tells the user
                continue
            sock.settimeout(10)                                # the node must answer quickly
            ch = Channel(sock)
            ch.send("welcome", token=self.s.token, keepalive_s=self.s.keepalive_s)
            hello = ch.recv()
            if not hello or hello.get("type") != "hello":
                if time.time() - link.last_alert > 15:
                    link.last_alert = time.time()
                    self.alert(f"node {link.ip} did not accept the connection (wrong token?)", "WARN")
                ch.close()
                time.sleep(2.0)
                continue
            sock.settimeout(None)
            self._on_hello(link, ch, hello)
            try:
                while (msg := ch.recv()) is not None:
                    link.last_seen = time.time()
                    try:
                        self._on_message(link, ch, msg)
                    except Exception as exc:
                        self.alert(f"error handling {msg.get('type')} from {link.ip}: {exc!r}", "WARN")
            finally:
                with self.lock:
                    if link.ch is ch and link.connected:
                        link.connected = False
                        link.last_alert = time.time()          # this alert counts as the first reminder
                        self.alert(f"node {link.ip} disconnected")
                ch.close()
            time.sleep(1.0)

    def _on_hello(self, link: NodeLink, ch: Channel, msg: dict) -> None:
        with self.lock:
            if link.ch is not None and link.ch is not ch:
                link.ch.close()
            link.ch, link.connected, link.last_seen = ch, True, time.time()
            link.solvers, link.slots = msg["solvers"], int(msg["slots"])
            link.tasks = {t: sha for t, sha in msg["tasks"].items()
                          if t in self.state.tasks and self.state.tasks[t].sha == sha}
            link.sent = set()
            if link.ever:
                self.alert(f"node {link.ip} is back", "INFO")
            else:
                self.alert(f"node {link.ip} connected ({len(link.solvers)} solvers, {link.slots} slots)", "INFO")
            link.ever, link.lost, link.requeued = True, False, False

            # reconcile with what the node really holds (the center may have restarted, or the node)
            jobs = msg["jobs"]
            for c in list(self.state.cmds.values()):
                if c.node == link.ip and c.state in ("assigned", "accepted"):
                    if c.id in jobs:
                        if c.state == "assigned":
                            self.J(e="accept", cmd=c.id)
                    else:
                        self.J(e="requeue", cmd=c.id)          # the node never got it, or lost it
            stale = [cid for cid in jobs
                     if cid not in self.state.cmds or self.state.cmds[cid].node != link.ip
                     or self.state.cmds[cid].state in ("done", "skipped")]
            if stale:
                ch.send("cancel", cmd_ids=stale)
            self._sync_tasks(link)

    def _on_message(self, link: NodeLink, ch: Channel, msg: dict) -> None:
        kind = msg["type"]
        with self.lock:
            if kind == "keepalive":
                link.stats = msg
                ch.send("pong")
            elif kind == "task_ack":
                task = self.state.tasks.get(msg["task_id"])
                if task and msg["sha"] == task.sha and msg["ok"]:
                    link.tasks[task.id] = task.sha
                    if (msg["valid"], msg["solvable"]) != (task.valid, task.solvable):
                        self.alert(f"{link.ip} disagrees about {task.id}: valid={msg['valid']} solvable={msg['solvable']}", "WARN")
                else:
                    self.alert(f"{link.ip} stored {msg['task_id']} with a wrong checksum", "WARN")
                    link.sent.discard(msg["task_id"])
            elif kind == "accept":
                cmd = self.state.cmds.get(msg["cmd_id"])
                if cmd and cmd.state in OPEN:
                    self.J(e="accept", cmd=cmd.id)             # step 4 / 8: store the accept
            elif kind == "reject":
                cmd = self.state.cmds.get(msg["cmd_id"])
                self.alert(f"{link.ip} rejected {msg['cmd_id']}: {msg['reason']}", "WARN")
                if cmd and cmd.state in OPEN:
                    self.J(e="result", cmd=cmd.id, node=link.ip, score=None, status="rejected", solved=False,
                           time=0, error=msg["reason"], improved=False, node_best=None)
            elif kind == "result":
                self._on_result(link, ch, msg)
            elif kind == "solution":
                waiter = self._waiters.get(msg["req_id"])
                if waiter:
                    waiter["msg"] = msg
                    waiter["ev"].set()
            elif kind == "error":
                self.alert(f"{link.ip} reports: {msg.get('message')} (while {msg.get('about')})", "WARN")

    def _on_result(self, link: NodeLink, ch: Channel, msg: dict) -> None:
        cmd = self.state.cmds.get(msg["cmd_id"])
        if cmd is not None and cmd.state != "done":
            self.J(e="result", cmd=cmd.id, node=link.ip, score=msg["score"], status=msg["status"],
                   solved=msg["solved"], time=msg["time"], error=msg.get("error", ""),
                   improved=msg.get("improved", False), node_best=msg.get("node_best"))
            task = self.state.tasks[cmd.task]
            score = msg["score"]
            if score is not None and task.bound is not None:
                if score > task.bound:
                    self.alert(f"{cmd.id}: score {score} is ABOVE the upper bound {task.bound} - bound or checker is wrong", "WARN")
                if score >= task.bound and not task.closed:
                    self._close_task(task, cmd)
        ch.send("ack_result", cmd_id=msg["cmd_id"])           # only after it is journaled

    def _close_task(self, task, cmd) -> None:
        """A solution reached the upper bound: nothing else can improve this task."""
        self.J(e="close", task=task.id)
        skipped = [c.id for c in self.state.cmds.values() if c.task == task.id and c.state in OPEN]
        if skipped:
            self.J(e="skip", cmds=skipped)
        self.broadcast("cancel_task", task_id=task.id)
        self.alert(f"{task.id} reached its upper bound ({task.bound}) with {cmd.solver}; "
                   f"{len(skipped)} command(s) dropped", "INFO")

    # ----- tasks
    def _task_text(self, tid: str) -> str:
        if tid not in self._texts:
            self._texts[tid] = (Path(self.s.task_dir) / tid).read_text(encoding="utf-8")
        return self._texts[tid]

    def _sync_tasks(self, link: NodeLink) -> None:
        for task in self.state.tasks.values():
            if task.usable and task.id not in link.tasks and task.id not in link.sent:
                link.ch.send("task", task_id=task.id, sha=task.sha, text=self._task_text(task.id))
                link.sent.add(task.id)

    def _synced(self, link: NodeLink) -> bool:
        return all(t.id in link.tasks for t in self.state.tasks.values() if t.usable)

    # =================================================================== watchdog / dispatch / monitor
    def _watchdog(self) -> None:
        while True:
            time.sleep(1.0)
            now = time.time()
            with self.lock:
                for l in self.links.values():
                    silent = now - l.last_seen
                    if l.connected and silent > self.s.node_lost_after_s:
                        self.alert(f"node {l.ip} sends no keep-alive for {silent:.0f}s - connection dropped")
                        l.connected, l.last_alert = False, now
                        l.ch.close()
                    if not l.connected:
                        if now - l.last_alert > 15:
                            l.last_alert = now
                            what = "was lost" if l.ever else "has NOT connected yet"
                            self.alert(f"node {l.ip} {what} (silent for {silent:.0f}s)")
                        if l.ever and not l.requeued and silent > self.s.node_requeue_after_s:
                            l.requeued = True
                            lost = [c.id for c in self.state.cmds.values()
                                    if c.kind == "solve" and c.node == l.ip and c.state in ("assigned", "accepted")]
                            for cid in lost:
                                self.J(e="requeue", cmd=cid)
                            if lost:
                                self.alert(f"{len(lost)} command(s) of {l.ip} returned to the queue", "WARN")

    def _dispatch_loop(self) -> None:
        while True:
            time.sleep(0.3)
            try:
                with self.lock:
                    self._dispatch_once()
            except Exception as exc:
                self.alert(f"dispatcher error: {exc!r}", "WARN")

    def _dispatch_once(self) -> None:
        st = self.state
        if st.phase == "solve":
            queued = [c for c in st.cmds.values() if c.kind == "solve" and c.state == "queued"]
            for link in sorted(self.connected_links(), key=lambda l: l.ip):
                if not queued or not self._synced(link):
                    continue
                free = link.slots + self.s.prefetch - st.active_on(link.ip)
                for c in list(queued):
                    if free <= 0:
                        break
                    if c.solver in link.solvers:
                        self._send(link, c)
                        queued.remove(c)
                        free -= 1
        elif st.phase == "boost":
            for c in st.cmds.values():
                if c.kind == "boost" and c.state == "queued" and self.links[c.node].connected:
                    self._send(self.links[c.node], c)

    def _send(self, link: NodeLink, c) -> None:
        self.J(e="assign", cmd=c.id, node=link.ip)
        extra = {"solver": c.solver, "timeout": self.s.solve_timeout_s} if c.kind == "solve" else {"seconds": c.seconds}
        link.ch.send("command", cmd_id=c.id, kind=c.kind, task_id=c.task, **extra)

    def _monitor_loop(self, every: float = 5.0) -> None:
        while True:
            time.sleep(every)
            print(status_line(self.snapshot()), flush=True)

    def snapshot(self) -> dict:
        with self.lock:
            now, st = time.time(), self.state
            cols = list(st.solvers) + (["boost"] if st.of_kind("boost") else [])
            cells: dict[str, dict] = {t: {} for t in st.tasks}
            for c in st.cmds.values():
                cells[c.task][c.solver] = [c.state, c.score, c.status]
            return {
                "now": now, "phase": st.phase, "deadline": self.deadline if st.event_start else None,
                "nodes": [{"ip": l.ip, "connected": l.connected, "silent": round(now - l.last_seen, 1),
                           "running": len(l.stats.get("running", [])), "waiting": l.stats.get("waiting", 0),
                           "slots": l.slots, "boosting": l.stats.get("boosting"),
                           "cpu": l.stats.get("cpu"), "ram": l.stats.get("ram")} for l in self.links.values()],
                "solvers": cols,
                "tasks": [{"id": t.id, "usable": t.usable, "error": t.error, "bound": t.bound, "best": t.best,
                           "node": t.best_node, "closed": t.closed, "cells": cells[t.id]} for t in st.tasks.values()],
                "counts": {k: sum(1 for c in st.cmds.values() if c.kind == "solve" and c.state == k)
                           for k in ("queued", "assigned", "accepted", "done", "skipped")},
                "boosts": {k: sum(1 for c in st.cmds.values() if c.kind == "boost" and c.state == k)
                           for k in ("queued", "assigned", "accepted", "done", "skipped")},
                "alerts": [[round(t), lvl, m] for t, lvl, m in list(self.alerts)[-15:]],
            }

    # =================================================================== pipeline
    def run(self, linger: bool = False) -> None:
        for target in (self._watchdog, self._dispatch_loop, self._monitor_loop):
            threading.Thread(target=target, daemon=True).start()
        for link in self.links.values():
            threading.Thread(target=self._node_loop, args=(link,), daemon=True).start()
        self.alert(f"connecting to {len(self.links)} node(s): {', '.join(f'{l.addr[0]}:{l.addr[1]}' for l in self.links.values())}", "INFO")
        if self.s.status_port:
            try:
                serve_http(self, self.s.status_port)
                self.alert(f"web monitor on http://localhost:{self.s.status_port}/", "INFO")
            except OSError as exc:                       # the monitor is optional: never stop the event for it
                self.alert(f"web monitor disabled, cannot use port {self.s.status_port}: {exc}. "
                           f"Free the port or change status_port in run_center.py; the terminal line still works", "WARN")
        try:
            self._pipeline()
            if linger:
                while True:
                    time.sleep(3600)
        except KeyboardInterrupt:
            self.alert("interrupted; the journal is intact, start again to resume", "INFO")

    def _phase(self, name: str) -> None:
        self.J(e="phase", phase=name)
        self.alert(f"phase: {name}  ({max(0, (self.deadline - time.time()) / 60):.1f} min left)", "INFO")

    def _at_least(self, phase: str) -> bool:
        return PHASES.index(self.state.phase) >= PHASES.index(phase)

    def _pipeline(self) -> None:
        if self.state.event_start is None:
            self.J(e="start", epoch=self.s.event_start_epoch or time.time())
        self._wait_for_nodes()
        if not self._at_least("solve"):
            self._prepare()
        if self.state.phase == "solve":
            self._run_solve()
        if self.state.phase == "boost":
            self._run_boost()
        if self.state.phase == "collect":
            self._collect()
        self._report()

    def _wait_for_nodes(self) -> None:
        announced = False
        while True:
            up = self.connected_links()
            if len(up) == len(self.links) or (up and not self.s.wait_for_all_nodes):
                return
            if not announced:
                self.alert("waiting for all nodes to connect before starting", "INFO")
                announced = True
            time.sleep(1.0)

    # ---- steps 1-2
    def _prepare(self) -> None:
        self._phase("prepare")
        if not self.state.tasks:
            for p in sorted(Path(self.s.task_dir).iterdir()):
                if not (p.is_file() and p.name.lower().endswith(".txt")):
                    continue
                if not TASK_ID.fullmatch(p.name):
                    self.alert(f"{p.name}: unusable file name, skipped", "WARN")
                    continue
                data = p.read_bytes()
                check = check_task(p)
                bound = None
                if check.valid_format:
                    bound = upper_bound(_parse_input(data.decode("utf-8")))
                self.J(e="task", id=p.name, sha=__import__("hashlib").sha256(data).hexdigest()[:16],
                       valid=check.valid_format, solvable=check.solvable, bound=bound, error=check.error)
                if not check.valid_format:
                    self.alert(f"{p.name}: invalid task ({check.error})", "WARN")
                elif not check.solvable:
                    self.alert(f"{p.name}: cannot be solved - excluded", "WARN")
        usable = [t for t in self.state.tasks.values() if t.usable]
        self.alert(f"{len(usable)} usable task(s) of {len(self.state.tasks)}", "INFO")

        while True:                                              # share every task with every node
            with self.lock:
                nodes = self.connected_links()
                for l in nodes:
                    self._sync_tasks(l)
                everyone = len(nodes) == len(self.links) or not self.s.wait_for_all_nodes
                if nodes and everyone and all(self._synced(l) for l in nodes):
                    break
            time.sleep(0.5)

        with self.lock:
            labels: list[str] = []
            for l in self.connected_links():
                labels += [s for s in l.solvers if s not in labels]
            solvers = order_solvers(labels, self.s.solver_priority)
            cmds = [[t.id, solver] for solver in solvers for t in sorted(usable, key=lambda t: t.id)]
            self.J(e="queue", solvers=solvers, cmds=cmds)
            self.alert(f"queue published: {len(cmds)} commands = {len(usable)} tasks x {len(solvers)} solvers; "
                       f"order: {', '.join(solvers[:4])}{'...' if len(solvers) > 4 else ''}", "INFO")
        self._phase("solve")

    # ---- steps 3-5
    def _hard_stop(self) -> float:
        return self.deadline - self.s.collect_reserve_s

    def _run_solve(self) -> None:
        began = self.state.phase_t.get("solve", time.time())
        cap = began + self.s.solve_phase_max_s if self.s.solve_phase_max_s else float("inf")
        while True:
            with self.lock:
                if not self.state.open_cmds("solve"):
                    break
                if time.time() > min(self._hard_stop(), cap):
                    open_ids = [c.id for c in self.state.open_cmds("solve")]
                    self.J(e="skip", cmds=open_ids)
                    self.broadcast("cancel", cmd_ids=open_ids)
                    self.alert(f"solve stage out of time: {len(open_ids)} command(s) dropped", "WARN")
                    break
            time.sleep(0.5)
        self._phase("boost")

    # ---- step 6-9
    def plan_boosts(self) -> list[dict]:
        """Divide the remaining time per task, node by node (a boost needs the solution a node holds)."""
        usable_s = (self._hard_stop() - time.time()) * (1 - self.s.boost_margin_frac)
        plan: list[dict] = []
        per_node: dict[str, list] = {}
        for t in self.state.tasks.values():
            if t.usable and not t.closed and t.best is not None:
                per_node.setdefault(t.best_node, []).append(t)
        for ip, tasks in per_node.items():
            tasks.sort(key=lambda t: -(t.bound - t.best))        # most room for improvement first
            min_slot = self.s.min_boost_s + self.s.boost_slack_s
            if usable_s < min_slot:
                self.alert(f"no time left to boost on {ip}", "WARN")
                continue
            tasks = tasks[: int(usable_s // min_slot)]           # what does not fit is dropped
            seconds = int(usable_s / len(tasks) - self.s.boost_slack_s)
            plan += [{"id": f"{t.id}@boost", "task": t.id, "node": ip, "seconds": seconds} for t in tasks]
        return plan

    def _run_boost(self) -> None:
        with self.lock:
            if not self.state.of_kind("boost"):
                plan = self.plan_boosts()
                self.J(e="boost_plan", cmds=plan)
                if plan:
                    self.alert(f"boost plan: {len(plan)} task(s), {', '.join(sorted({str(p['seconds']) + 's' for p in plan}))} each; "
                               f"{max(0, (self._hard_stop() - time.time()) / 60):.1f} min until the collection reserve", "INFO")
                else:
                    self.alert("nothing to boost", "INFO")
        while True:
            with self.lock:
                if not self.state.open_cmds("boost"):
                    break
                if time.time() > self._hard_stop() + 5:
                    open_ids = [c.id for c in self.state.open_cmds("boost")]
                    self.J(e="skip", cmds=open_ids)
                    self.broadcast("cancel", cmd_ids=open_ids)
                    self.alert(f"boost stage out of time: {len(open_ids)} command(s) dropped", "WARN")
                    break
            time.sleep(0.5)
        self._phase("collect")

    # ---- step 10
    def _fetch(self, ip: str, task_id: str) -> dict | None:
        req = uuid.uuid4().hex
        waiter = {"ev": threading.Event(), "msg": None}
        with self.lock:
            link = self.links[ip]
            if not link.connected:
                return None
            self._waiters[req] = waiter
            link.ch.send("get_solution", task_id=task_id, req_id=req)
        waiter["ev"].wait(self.s.fetch_timeout_s)
        self._waiters.pop(req, None)
        msg = waiter["msg"]
        return msg if msg and "text" in msg else None

    def _collect(self) -> None:
        out = self.dir / "solutions"
        out.mkdir(exist_ok=True)
        for t in list(self.state.tasks.values()):
            if not t.usable or t.collected:
                continue
            for ip in sorted(t.holders, key=t.holders.get, reverse=True):
                msg = self._fetch(ip, t.id)
                if msg is None:
                    self.alert(f"{t.id}: no solution received from {ip}", "WARN")
                    continue
                path = out / t.id
                path.write_text(msg["text"], encoding="utf-8")
                check = verify(path)
                if not (check.valid and check.solved):
                    self.alert(f"{t.id}: solution from {ip} is not a valid, solved file: {check.error or 'not solved'}", "WARN")
                    continue
                if check.score != msg["score"]:
                    self.alert(f"{t.id}: node claimed {msg['score']}, center verified {check.score}", "WARN")
                self.J(e="solution", task=t.id, node=ip, score=check.score, path=str(path))
                break
            else:
                self.alert(f"{t.id}: NO SOLUTION collected", "WARN")
        self._phase("done")

    def _report(self) -> None:
        rows = [("task", "bound", "score", "gap", "status")]
        total = 0
        for t in self.state.tasks.values():
            if not t.usable:
                rows.append((t.id, "-", "-", "-", "invalid" if not t.valid else "unsolvable"))
                continue
            score = t.collected["score"] if t.collected else None
            total += score or 0
            rows.append((t.id, str(t.bound), str(score), "" if score is None else str(t.bound - score),
                         "optimal" if t.closed else ("" if score is not None else "NO SOLUTION")))
        widths = [max(len(r[i]) for r in rows) for i in range(5)]
        text = "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths)) for r in rows)
        text += f"\n\ntotal score: {total}"
        (self.dir / "report.txt").write_text(text + "\n", encoding="utf-8")
        print("\n" + text, flush=True)
