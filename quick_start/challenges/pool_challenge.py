"""Run every solver on every task of the pool (test_pool/*.txt) and rank them.

    python quick_start/challenges/pool_challenge.py

Optional test_pool/index.csv (columns: file, rows, cols) gives bigger boards
a bigger weight (rows * cols); tasks missing from it weigh 1.
"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # make `lib` importable

from lib.paths import SOLUTIONS, TEST_POOL
from lib.report import print_table
from lib.solve import solve
from lib.solvers import locate
from lib.verify import CheckResult, verify


# ----------------------------------------------------------------------------
# Task discovery and weights
# ----------------------------------------------------------------------------

def load_index(path: Path) -> dict[str, dict]:
    """file name -> row dict from index.csv (empty if missing)."""
    if not path.is_file():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {row["file"]: row for row in csv.DictReader(f)}


def find_tasks(pool_dir: Path) -> list[str]:
    """Names of all *.txt files in the pool directory, sorted."""
    return sorted(
        p.name for p in pool_dir.iterdir()
        if p.is_file() and p.name.lower().endswith(".txt")
    )


def task_weight(info: dict | None) -> float:
    """Weight of a task: rows * cols. Tasks missing from index.csv get weight 1."""
    if not info:
        return 1.0
    try:
        return float(int(info["rows"]) * int(info["cols"]))
    except (KeyError, ValueError):
        return 1.0


# ----------------------------------------------------------------------------
# Ranking
# ----------------------------------------------------------------------------

def rank_points(checks: dict[str, CheckResult]) -> dict[str, tuple[int | None, int]]:
    """checks: {solver label: CheckResult} for ONE task.

    Solvers that solved the task are ranked by verified score (higher is
    better). Ties share a place (1, 1, 3, ...). A solver at place p among n
    solvers that solved the task gets n - p + 1 points, so the best one gets
    the most; solvers that didn't solve get 0.
    Returns {label: (place or None, points)}.
    """
    solved = sorted(
        ((label, check.score) for label, check in checks.items() if check.solved),
        key=lambda item: -item[1],
    )
    n = len(solved)

    out: dict[str, tuple[int | None, int]] = {label: (None, 0) for label in checks}
    place, previous = 0, None
    for i, (label, score) in enumerate(solved, start=1):
        if score != previous:
            place, previous = i, score
        out[label] = (place, n - place + 1)
    return out


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------

def main(authors: str = "ajt", pool_dir: Path = TEST_POOL, solutions_dir: Path = SOLUTIONS,
         timeout: float = 35) -> None:
    solvers = locate(authors)
    index = load_index(pool_dir / "index.csv")
    tasks = find_tasks(pool_dir)
    if not tasks:
        raise SystemExit(f"No .txt tasks found in {pool_dir}")
    if index:
        missing = [t for t in tasks if t not in index]
        if missing:
            print(f"Warning: {len(missing)} task(s) not in index.csv, weight=1: {missing[:5]}...")

    weights = {t: task_weight(index.get(t)) for t in tasks}
    total_weight = sum(weights.values())

    # Per-solver aggregates
    agg = {s.label: dict(points=0.0, solved=0, solved_w=0.0, time=0.0) for s in solvers}

    for ti, task in enumerate(tasks, start=1):
        in_path = pool_dir / task
        print(f"[{ti}/{len(tasks)}] {task} (weight {weights[task]:g})")

        times: dict[str, float] = {}
        checks: dict[str, CheckResult] = {}
        for solver in solvers:
            out_path = solutions_dir / solver.label / task
            result = solve(solver, in_path, out_path, timeout)
            times[solver.label] = result.time
            checks[solver.label] = verify(out_path)

        ranking = rank_points(checks)
        for label, check in checks.items():
            _, points = ranking[label]
            a = agg[label]
            a["points"] += points * weights[task]
            a["time"] += times[label]
            if check.solved:
                a["solved"] += 1
                a["solved_w"] += weights[task]

    # Final table, sorted by weighted points (best first)
    order = sorted(agg, key=lambda label: (-agg[label]["points"], agg[label]["time"]))
    n_tasks = len(tasks)
    data = [["Algorithm", "Points", "Solved", "Solved(w)", "Time total", "Time avg"]]
    for label in order:
        a = agg[label]
        data.append([
            label,
            f"{a['points'] / total_weight:.3f}",
            f"{a['solved']}/{n_tasks}",
            f"{100 * a['solved_w'] / total_weight:.1f}%",
            f"{a['time']:.1f}",
            f"{a['time'] / n_tasks:.2f}",
        ])
    print()
    print_table(data)


if __name__ == "__main__":
    main()
