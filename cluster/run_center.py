"""Center entry point: orchestrates the whole event.

    python cluster/run_center.py

Settings are plain code, edit them below and commit. The center is the only place that knows the
nodes: it connects to every address in `nodes` (each node runs cluster/run_node.py and listens).
Restarting resumes from the journal in state_dir; set FRESH = True to start a new event instead.
"""
from pathlib import Path
from netbirb import get_netbird_cli_peers

HERE = Path(__file__).resolve().parent

# ============================== SETTINGS ==============================
SETTINGS_KW = dict(
    # --- nodes: "ip" (uses node_port) or "ip:port" ---
    
    # Tribouchet coding here
    # nodes=["10.0.0.11", "10.0.0.12", "10.0.0.13"],
    nodes=[i.netbird_ip for i in get_netbird_cli_peers()],

    node_port=7778,                     # = PORT in run_node.py
    token="",                           # = TOKEN in run_node.py
    status_port=18080,                   # web monitor: http://<center>:8080/   (0 = off)

    # --- folders ---
    # task_dir=HERE / "tasks",            # input: the task .txt files
    # task_dir = r"C:\Users\User\Desktop\Учеба\Лабы\OPT\p15\test_pool",
    task_dir = input("You forgot to assign task foldeer, idiot: "),

    state_dir=HERE / "state",           # journal.jsonl, collected solutions, report.txt

    # --- solve stage ---
    # Glob patterns on solver labels, most important first. Every task gets the solvers of the
    # first pattern before any task gets the second pattern's; unmatched solvers go last.
    solver_priority = [
        "alexb_*",
        "tribouchet_d12*",
        "tribouchet_*",
        "juzoou*",
        "sermer_*",
    ],
    solve_timeout_s=600,                # per command
    solve_phase_max_s=None,             # optional cap on the whole solve stage

    # --- time budget ---
    event_minutes=80,
    event_start_epoch=None,             # real start (unix time) if the event began before the center
    collect_reserve_s=240,              # kept free at the end for requesting solutions
    boost_margin_frac=0.05,             # plan only 95% of the time that is left for boosting

    # --- liveness ---
    keepalive_s=5,
    node_lost_after_s=20,               # silence -> ALERT
    node_requeue_after_s=60,            # silence -> its unfinished solves go back to the queue
    wait_for_all_nodes=False,            # do not start before every node is connected
)
FRESH = False                           # True: archive the old journal and start a new event
LINGER = True                          # True: keep the monitor up after the pipeline is done
BUILD_AUTHORS = ""                      # the center runs no solver; e.g. "tjasb" to build here as well
CONFIRM_BUILD = True                    # ask "build now? [y/N]" first (only when BUILD_AUTHORS needs building)
LOCK_FILE = HERE / ".build.lock.json"

if SETTINGS_KW["task_dir"] == "":
    print("Bruh")
    exit(1)
# ======================================================================

from clusterlib.build import ensure_built  # noqa: E402  (importing clusterlib also puts quick_start on sys.path)
from clusterlib.center import Center  # noqa: E402
from clusterlib.settings import Settings  # noqa: E402


def main() -> None:
    if BUILD_AUTHORS:
        ensure_built(BUILD_AUTHORS, LOCK_FILE, CONFIRM_BUILD)
    Center(Settings(**SETTINGS_KW), fresh=FRESH).run(linger=LINGER)


if __name__ == "__main__":
    main()
