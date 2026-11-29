"""Run every solver several times on one task and print score/time statistics.

    python quick_start/challenges/noise_challenge.py [number of runs]
"""
import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # make `lib` importable

from lib.paths import DEFAULT_TASK, SOLUTIONS
from lib.report import print_table
from lib.run_process import Command, RunResult
from lib.solve import solve
from lib.solvers import locate
from lib.verify import CheckResult, verify

Runs = list[tuple[RunResult, CheckResult]]


def run_solver_repeated(solver: Command, task: Path, outdir: Path, n_runs: int,
                        timeout: float = 35) -> Runs:
    """Run one solver n_runs times; each run writes to its own output file."""
    runs = []
    for i in range(n_runs):
        out_path = outdir / f"{solver.label}_{i}.txt"
        run_result = solve(solver, task, out_path, timeout)
        runs.append((run_result, verify(out_path)))
    return runs


def summarize(label: str, runs: Runs) -> tuple[float, list[str]]:
    """The table row of one solver, and its mean score (for sorting)."""
    n = len(runs)
    solved_count = sum(1 for run_result, check in runs if run_result.ok and check.solved)
    scores = [check.score if check.solved else 0 for _, check in runs]
    times = [run_result.time for run_result, _ in runs]
    errors = [run_result.error or check.error for run_result, check in runs]

    mean_score = statistics.mean(scores)
    row = [
        label,
        f"{solved_count}/{n}",
        f"{mean_score:.1f}",
        f"{statistics.pstdev(scores):.1f}",
        str(min(scores)),
        str(max(scores)),
        f"{statistics.mean(times):.1f}",
        f"{statistics.pstdev(times):.1f}",
        next((e for e in errors if e), ""),  # show one example error
    ]
    return mean_score, row


def main(n_runs: int = 5, task: Path = DEFAULT_TASK, outdir: Path = SOLUTIONS,
         authors: str = "ajts") -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    summaries = []
    for solver in locate(authors):
        runs = run_solver_repeated(solver, task, outdir, n_runs)
        summaries.append(summarize(solver.label, runs))

    summaries.sort(key=lambda item: -item[0])  # best mean score first
    header = ["Algorithm", "Solved", "Mean", "Std", "Min", "Max", "T mean", "T std", "Error"]
    print_table([header] + [row for _, row in summaries])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run every solver several times and compare.")
    parser.add_argument("n_runs", nargs="?", type=int, default=5, help="runs per solver (default 5)")
    main(parser.parse_args().n_runs)
