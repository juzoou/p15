"""Small helpers for the scripts that print result tables (internal to the harness)."""
from .run_process import RunResult
from .verify import CheckResult


def print_table(table: list[list[str]], sep: str = "  ") -> None:
    """Print rows of cells as left-aligned columns."""
    if not table or not table[0]:
        return
    num_cols = len(table[0])
    rows = [[str(cell) for cell in row] for row in table]
    widths = [max(len(row[i]) for row in rows) for i in range(num_cols)]
    for row in rows:
        print(sep.join(row[i].ljust(widths[i]) for i in range(num_cols)))


def verdict(run_result: RunResult, check: CheckResult) -> str:
    """One word about a solver's attempt: ok / fail (part) / fail (exit)."""
    if not run_result.ok:
        return "fail (exit)"
    return "ok" if check.solved else "fail (part)"
