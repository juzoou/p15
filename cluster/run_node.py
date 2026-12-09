"""Node entry point: builds the solvers (once), then serves the center.

    python cluster/run_node.py

Settings are plain code, edit them below and commit. The node only listens; the center
(cluster/run_center.py, `nodes = [...]`) connects to it, so no center address is needed here.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ============================== SETTINGS ==============================
PORT = 7778                     # must match the node's port in run_center.py (default node_port)
TOKEN = ""                      # shared secret, must equal SETTINGS.token in run_center.py
SOLVER_AUTHORS = "tjas"         # solvers to build and offer: a alexb, j juzoou, s sermer, t tribouchet
BOOSTER = True                  # build the booster (tribouchet_boost) too
CONFIRM_BUILD = True            # ask "build now? [y/N]" before building (only asked when something needs building)
SLOTS = None                    # parallel solvers; None = physical cores (what lib.run_parallel uses)
WORKDIR = HERE / "node_work"    # received tasks, solutions, unsent results
LOCK_FILE = HERE / ".build.lock.json"
# ======================================================================

from clusterlib.build import ensure_built  # noqa: E402  (importing clusterlib also puts quick_start on sys.path)
from clusterlib.node import Node  # noqa: E402


def main() -> None:
    failed = ensure_built(SOLVER_AUTHORS + ("b" if BOOSTER else ""), LOCK_FILE, CONFIRM_BUILD)
    authors = "".join(a for a in SOLVER_AUTHORS if a not in failed)
    if not authors:
        sys.exit("no solver is built (failed or skipped): nothing to offer")
    if BOOSTER and "b" in failed:
        print("WARNING: the booster is not built; boost commands will fail on this node", flush=True)
    Node(PORT, "0.0.0.0", WORKDIR, authors, TOKEN, SLOTS).run()


if __name__ == "__main__":
    main()
