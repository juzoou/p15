"""Pipeline (work in progress): all solvers in parallel -> pick the best solved
solution -> boost it -> verify the boosted solution.

    python quick_start/run_pipeline.py [task file]

The task defaults to tests/task89x98.txt. Solutions go to test_solutions/.
"""
import argparse
from pathlib import Path

from lib.paths import DEFAULT_TASK, ROOT, SOLUTIONS
from lib.run_parallel import run_parallel
from lib.run_process import RunResult
from lib.solve import boost
from lib.solvers import locate
from lib.verify import CheckResult, verify


def solve_all(task: Path, outdir: Path, authors: str = "tjas",
              timeout: float = 60) -> list[tuple[Path, RunResult]]:
    """Stage 1: run every solver on the task in the process pool.

    Returns (solution path, result) for every solver, in the order of locate().
    """
    solvers = locate(authors)
    outputs = [outdir / f"{s.label}.txt" for s in solvers]
    for output in outputs:
        output.unlink(missing_ok=True)  # never verify a file left by an earlier run
    commands = [
        s.with_args(task.resolve(), out.resolve()) for s, out in zip(solvers, outputs)
    ]
    results = run_parallel(commands, timeout=timeout, cwd=ROOT)

    print()
    for result in results:
        if result.status in ("ok", "fail"):
            print(f"[{result.label}] code={result.code} | out={result.output.strip()}")
    for result in results:
        if result.status not in ("ok", "fail"):
            print(f"[KILLED] {result.label}: {result.status}")
    return list(zip(outputs, results))


def verify_all(solutions: list[Path]) -> list[tuple[Path, CheckResult]]:
    """Stage 2: verify the solutions; returns them sorted by score, best last."""
    checked = [(path, verify(path)) for path in solutions]
    checked.sort(key=lambda item: item[1].score)
    print()
    print("And the winner iiiiis...")
    for path, check in checked:
        print(f"{path.name:30} {str(check.solved):5} {check.score}")
    return checked


def pick_best(checked: list[tuple[Path, CheckResult]]) -> tuple[Path, CheckResult] | None:
    """Stage 3: the highest-scoring solution among the solved ones (None if there is none)."""
    solved = [item for item in checked if item[1].solved]
    return max(solved, key=lambda item: item[1].score, default=None)


def boost_best(best: Path, best_score, outdir: Path, seconds: int = 40) -> CheckResult:
    """Stage 4: boost the best solution and verify the boosted one."""
    boosted_path = outdir / "best_boosted.txt"
    boost(best, boosted_path, seconds)

    print()
    print("Verify best boosted")
    boosted = verify(boosted_path)
    print(boosted.solved, boosted.score)
    print(f"Boost delta: {boosted.score - best_score}")
    print(f"Time budget was {seconds} seconds")
    # boosted_path.unlink(missing_ok=True)
    return boosted


def main(task: Path = DEFAULT_TASK, outdir: Path = SOLUTIONS, authors: str = "jtas",
         solve_timeout: float = 600, boost_seconds: int = 40) -> int:
    if not task.is_file():
        print(f"Task file not found: {task}")
        return 2
    outdir.mkdir(parents=True, exist_ok=True)

    solutions = solve_all(task, outdir, authors, solve_timeout)
    print()

    # checked = verify_all([path for path, _ in solutions])
    # best = pick_best(checked)
    # if best is None:
    #     print("No solver produced a solved solution; nothing to boost.")
    #     return 1
    # best_path, best_check = best
    # print(f"{best_path.name} {best_check.solved} {best_check.score}")

    best_score, best_path = None, None
    for path, sol in solutions:
        try:
            score = int(sol.output.strip().split("\n")[-1])
        except Exception as e:
            print(e)
            continue
        if (best_score is None) or (score > best_score):
            best_score, best_path = score, path
    if best_path is None:
        print("No slution ahhh")
    print(f"{best_path.name} {best_score}")

    boost_best(best_path, best_score, outdir, boost_seconds)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run all solvers in parallel, then boost the best solution.")
    parser.add_argument("task", nargs="?", type=Path, default=DEFAULT_TASK,
                        help=f"task file (default: {DEFAULT_TASK.relative_to(ROOT)})")
    raise SystemExit(main(parser.parse_args().task))
