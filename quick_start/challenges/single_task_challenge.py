"""Run every solver one after another on one task and print a results table.

    python quick_start/challenges/single_task_challenge.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # make `lib` importable

from lib.paths import DEFAULT_TASK, SOLUTIONS
from lib.report import print_table, verdict
from lib.run_process import RunResult
from lib.solve import solve
from lib.solvers import locate
from lib.verify import CheckResult, verify


def run_challenge(task: Path, outdir: Path, authors: str = "ajts",
                  timeout: float = 35) -> list[tuple[RunResult, CheckResult]]:
    """Solve the task with every solver (synchronously) and verify each solution."""
    outdir.mkdir(parents=True, exist_ok=True)
    results = []
    for solver in locate(authors):
        out_path = outdir / f"{solver.label}.txt"
        run_result = solve(solver, task, out_path, timeout)
        results.append((run_result, verify(out_path)))
    return results


def make_table(results: list[tuple[RunResult, CheckResult]]) -> list[list[str]]:
    ranked = sorted(results, key=lambda item: -item[1].score)
    header = ["Algorithm", "Solution", "Score", "Time", "Error"]
    rows = [
        [run_result.label, verdict(run_result, check), str(check.score),
         f"{run_result.time:.1f}", run_result.error or check.error]
        for run_result, check in ranked
    ]
    return [header] + rows


def main(task: Path = DEFAULT_TASK, outdir: Path = SOLUTIONS, authors: str = "ajts",
         timeout: float = 35) -> None:
    print_table(make_table(run_challenge(task, outdir, authors, timeout)))


if __name__ == "__main__":
    main()
