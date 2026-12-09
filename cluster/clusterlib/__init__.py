"""Distributed layer on top of the harness (quick_start/lib): one center (orchestrator) and many nodes.

    center.py       orchestrator: pipeline, dispatching, journal, monitoring
    node.py         worker: pool, booster, keep-alive; listens, the center connects to it
    pool.py         DynamicPool: lib.run_parallel's pool, but tasks can be added while it runs
    state.py        persistent cluster state (journal + replay), pure logic
    protocol.py     newline-delimited JSON over TCP
    monitor.py      terminal line + web page with the exploration map
    settings.py     the center's tunables (set in cluster/run_center.py)
    build.py        builds the solver subprojects once, remembered in a lock file

Nothing in quick_start/ is modified; this package only imports it.
"""
import sys
from pathlib import Path

_QUICK_START = str(Path(__file__).resolve().parents[2] / "quick_start")
if _QUICK_START not in sys.path:      # `lib` and `f_bound` live there
    sys.path.insert(0, _QUICK_START)
