"""Settings of the center. They are written in plain code in cluster/run_center.py."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    # ---- network ---------------------------------------------------------
    # The only place where node addresses are stored. The center connects to every node:
    # "10.0.0.11" (uses node_port) or "10.0.0.11:7790" (several nodes on one machine).
    nodes: list[str] = field(default_factory=list)
    node_port: int = 7778      # default port the nodes listen on (run_node.py --port)
    token: str = ""            # optional shared secret, must match the node's --token
    status_port: int = 8080    # web monitor (0 = off)

    # ---- liveness --------------------------------------------------------
    keepalive_s: float = 5.0           # node -> center period (the node learns it in `welcome`)
    node_lost_after_s: float = 20.0    # silence longer than this -> ALERT
    node_requeue_after_s: float = 60.0 # silence longer than this -> its unfinished solves go back to the queue
    wait_for_all_nodes: bool = True    # do not start the pipeline until every node is connected

    # ---- folders ---------------------------------------------------------
    task_dir: str | Path = "tasks"            # input: folder with task .txt files
    state_dir: str | Path = "cluster_state"   # journal + collected solutions

    # ---- solve stage -----------------------------------------------------
    # Glob patterns on solver labels, most important first. The queue is built solver-major:
    # every task gets the first pattern's solvers before anything of the second pattern, etc.
    # Solvers that match nothing go last, in discovery order.
    solver_priority: list[str] = field(default_factory=list)
    solve_timeout_s: float = 600.0     # per command (the node's pool kills it afterwards)
    solve_phase_max_s: float | None = None  # optional cap on the whole solve stage
    prefetch: int = 2                  # commands kept on a node beyond its free slots

    # ---- boost stage / time budget --------------------------------------
    event_minutes: float = 80.0
    event_start_epoch: float | None = None  # real start of the event; default = first start of the center
    collect_reserve_s: float = 240.0   # kept free at the end for requesting solutions
    boost_margin_frac: float = 0.05    # extra safety: only this much less than 100% of the time is planned
    min_boost_s: float = 10.0          # a boost shorter than this is pointless: skip the task instead
    boost_slack_s: float = 12.0        # lib.solve.boost kills the booster at seconds+10; +2 for verification
    fetch_timeout_s: float = 60.0      # waiting for one solution to arrive
