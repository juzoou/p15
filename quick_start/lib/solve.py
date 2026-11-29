"""Running a solver on a task, and the booster on a solution.

Public: solve, boost. Both return a RunResult; neither checks the produced
file: pass it to verify() for that.
"""
from pathlib import Path

from .paths import ROOT
from .run_process import Command, RunResult, run
from .solvers import locate

__all__ = ["solve", "boost"]


def _prepare(in_path, out_path) -> tuple[Path, Path]:
    """Absolute paths, existing output folder, and no stale output file."""
    in_path, out_path = Path(in_path).resolve(), Path(out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path != in_path:
        out_path.unlink(missing_ok=True)
    return in_path, out_path


def solve(solver: Command, in_path, out_path, timeout: float = 35) -> RunResult:
    """Run one solver on one task: `<solver> <in_path> <out_path>`.

    Any old file at `out_path` is removed first, so a failed run can never be
    mistaken for a solution.
    """
    in_path, out_path = _prepare(in_path, out_path)
    command = solver.with_args(in_path, out_path)
    return run(command.command, solver.label, cwd=ROOT, timeout=timeout)


def boost(in_path, out_path, seconds: int = 20) -> RunResult:
    """Improve an existing solution with the booster, giving it `seconds` seconds.

    The booster is killed if it takes more than `seconds` + 10.
    """
    booster = locate("b")[0]
    in_path, out_path = _prepare(in_path, out_path)
    command = booster.with_args("-t", seconds, in_path, out_path)
    return run(command.command, booster.label, cwd=ROOT, timeout=seconds + 10)
