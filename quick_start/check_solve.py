"""Check solutions.

    python quick_start/check_solve.py <solution file>
    python quick_start/check_solve.py <folder> [report file]

A file gets the full report (summary line and the final board). A folder gets
one summary line per file. If a report file is given, the same text is also
written there.
"""
import argparse
from pathlib import Path

from lib.verify import CheckResult, verify


def summary_line(result: CheckResult) -> str:
    if not result.valid:
        return f"CHECK: INVALID; {result.error}"
    verdict = "SOLVED (пятнашки сошлись)" if result.solved else "NOT SOLVED (пятнашки не сошлись)"
    return (
        f"CHECK: VALID; {verdict}; moves={result.moves}; "
        f"placed={result.placed_tiles}/{result.tile_count}; "
        f"cost={result.total_cost}; F={result.score}"
    )


def board_text(result: CheckResult) -> str:
    board, cols = result.final_board, result.cols
    return "\n".join(
        " ".join("=" if value == 0 else str(value) for value in board[r * cols:(r + 1) * cols])
        for r in range(result.rows)
    )


def report_file(path: Path) -> tuple[str, bool]:
    """The full report and whether the file is valid."""
    result = verify(path)
    lines = [summary_line(result)]
    # if result.valid:
    #     lines += ["Итоговое поле:", board_text(result)]
    return "\n".join(lines), result.valid


def report_folder(folder: Path) -> str:
    files = sorted(p for p in folder.iterdir() if p.is_file())
    return "\n".join(f"# {p.name}\n{summary_line(verify(p))}\n" for p in files)


def main(path: str, outfile: str | None = None) -> int:
    target = Path(path)
    if not target.exists():
        print(f"No such file or folder: {path}")
        return 2
    valid = True
    if target.is_dir():
        text = report_folder(target)
    else:
        text, valid = report_file(target)
    if outfile is not None:
        Path(outfile).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if valid else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check a solution file or a folder of solutions.")
    parser.add_argument("path", help="a solution file, or a folder of solution files")
    parser.add_argument("outfile", nargs="?", help="also write the report to this file")
    args = parser.parse_args()
    raise SystemExit(main(args.path, args.outfile))
