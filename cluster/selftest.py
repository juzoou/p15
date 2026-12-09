"""End-to-end self-test: 2 nodes + center on loopback (nodes on ports 17781/17782) with fake solvers (3x3 boards).

    python cluster/selftest.py [--no-crash | --kill-node]

It starts the center first (the nodes are not up yet: it keeps retrying), then the nodes, kills the center in the
middle of the solve stage, restarts it, and checks that the pipeline finishes with verified solutions for every solvable task.
"""
import argparse
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = HERE / "selftest_run"
sys.path.insert(0, str(HERE))


def make_tasks(folder: Path) -> None:
    folder.mkdir(parents=True)
    rnd = random.Random(7)
    goal = [1, 2, 3, 4, 5, 6, 7, 8, 0]

    def scramble(n):
        board = goal[:]
        for _ in range(n):
            b = board.index(0)
            r, c = divmod(b, 3)
            options = [b + d for d, ok in ((3, r < 2), (-3, r > 0), (1, c < 2), (-1, c > 0)) if ok]
            s = rnd.choice(options)
            board[b], board[s] = board[s], board[b]
        return board

    def text(board, cost=None):
        cells = " ".join("=" if v == 0 else str(v) for v in board)
        return f"DATA\nSIZE 3 3\n{cells}\n/\n" + (f"COST\n{cost}\n/\n" if cost else "")

    for i, n in enumerate((4, 8), 1):                       # trivial: closed by the upper bound at once
        (folder / f"easy{i}.txt").write_text(text(scramble(n)))
    for i, cost in enumerate((None, "2 1 3 1", "1 5 1 5", "3 3 1 1"), 1):   # mixed boards, odd costs
        (folder / f"hard{i}.txt").write_text(text(scramble(300), cost))
    broken = goal[:]; broken[0], broken[1] = broken[1], broken[0]
    (folder / "bad_unsolvable.txt").write_text(text(broken))
    (folder / "bad_format.txt").write_text("this is not a task")


def run_role(role: str, n: int) -> None:
    """Child process: a center or a node wired to the fake solvers (the real entry points take no arguments)."""
    import clusterlib.fake_solvers  # noqa: F401  registers the fake solvers in lib.solvers
    if role == "center":
        from clusterlib.center import Center
        from clusterlib.settings import Settings
        Center(Settings(**json.loads((RUN / "settings.json").read_text()))).run()
    else:
        from clusterlib.node import Node
        Node(17780 + n, "127.0.0.1", RUN / f"node{n}", "t", slots=2).run()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", choices=["center", "node"], help=argparse.SUPPRESS)
    ap.add_argument("--n", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--no-crash", action="store_true")
    ap.add_argument("--kill-node", action="store_true", help="kill node 2 for a while instead of the center")
    args = ap.parse_args()
    if args.role:
        run_role(args.role, args.n)
        return 0
    crash = not (args.no_crash or args.kill_node)

    shutil.rmtree(RUN, ignore_errors=True)
    make_tasks(RUN / "tasks")
    settings = {
        "nodes": ["127.0.0.1:17781", "127.0.0.1:17782"], "status_port": 18080,
        "task_dir": str(RUN / "tasks"), "state_dir": str(RUN / "state"),
        "solver_priority": ["fake_bfs", "fake_sloppy"], "solve_timeout_s": 20,
        "keepalive_s": 1, "node_lost_after_s": 6, "node_requeue_after_s": 15,
        "event_minutes": 1.6, "collect_reserve_s": 12, "min_boost_s": 2, "boost_slack_s": 12,
    }
    (RUN / "settings.json").write_text(json.dumps(settings))

    procs, logs = {}, {}

    def start(name, *args):
        logs[name] = open(RUN / f"{name}.log", "ab")
        procs[name] = subprocess.Popen([sys.executable, *args], cwd=HERE, stdout=logs[name], stderr=subprocess.STDOUT)

    def start_node(i):
        start(f"node{i}", "selftest.py", "--role", "node", "--n", str(i))

    center_args = ("selftest.py", "--role", "center")
    start("center", *center_args)                           # the center starts first and keeps retrying
    time.sleep(2)
    for i in (1, 2):
        start_node(i)

    journal = RUN / "state" / "journal.jsonl"

    def results() -> int:
        return journal.read_text().count('"e":"result"') if journal.exists() else 0

    t0 = time.time()
    if crash:
        while results() < 10 and time.time() - t0 < 60:
            time.sleep(0.3)
        print(f"-- killing the center after {results()} results")
        procs["center"].kill(); procs["center"].wait()
        time.sleep(4)
        print("-- restarting the center")
        start("center", *center_args)

    if args.kill_node:
        while results() < 8 and time.time() - t0 < 60:
            time.sleep(0.3)
        print(f"-- killing node2 after {results()} results")
        procs["node2"].kill(); procs["node2"].wait()
        time.sleep(22)
        print("-- restarting node2")
        start_node(2)

    while procs["center"].poll() is None and time.time() - t0 < 150:
        time.sleep(0.5)
    finished = procs["center"].poll() is not None
    for p in procs.values():
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
    for f in logs.values():
        f.close()

    print((RUN / "center.log").read_text(errors="replace")[-7000:])
    report = RUN / "state" / "report.txt"
    ok = finished and report.exists()
    if ok:
        import clusterlib  # noqa: F401  puts quick_start on sys.path
        from lib.verify import verify
        for p in sorted((RUN / "state" / "solutions").glob("*.txt")):
            check = verify(p)
            ok &= check.valid and check.solved
            print(f"verify {p.name}: valid={check.valid} solved={check.solved} F={check.score}")
        ok &= len(list((RUN / "state" / "solutions").glob("*.txt"))) == 6
        events = [json.loads(l) for l in (RUN / "state" / "journal.jsonl").read_text().splitlines()]
        partial = [e for e in events if e["e"] == "result" and e["cmd"].endswith("@fake_partial") and e["status"] == "ok"]
        rejected = bool(partial) and all(e["score"] is None and "not solved" in e["error"] for e in partial)
        print(f"unsolved files from fake_partial rejected: {rejected} ({len(partial)} results)")
        ok &= rejected
    print("SELFTEST", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
