"""Upper bound on the best possible score F of a task.

    python quick_start/f_bound.py [task file or folder ...]

F = 100 * (placed tiles) - (total move cost). No solution can beat the bound
printed here, so it shows how much room a solver's score still has.

Two bounds are printed. Both are valid (never below the true best F); the
second is never larger than the first.

Manhattan bound. Every move moves exactly one tile, and a tile that ends on
its own place must have made at least its weighted Manhattan distance in moves
(each direction costs what the COST block says: U D L R). A tile can also be
left unplaced, so it adds at most max(0, 100 - distance cost) to F.

F upper bound (adds linear conflicts). Two tiles that already stand in their
goal row (or column), but in swapped order, cannot pass each other inside that
line: one of them has to leave the line and come back, which costs at least
U + D (row) or L + R (column) more than the Manhattan distance. Per line, the
cheapest way to pay for this is a weighted longest-increasing-subsequence
problem (a tile can also simply stay unplaced); it is solved exactly.

Still ignored: tiles blocking each other outside their own line, and the
blank's position. So the bound is valid but not always reachable.
"""
import argparse
from pathlib import Path

from lib.paths import DEFAULT_TASK
from lib.puzzle import InputError, PuzzleInput, _parse_input
from lib.report import print_table
from lib.verify import check_task

TILE_REWARD = 100  # points per placed tile; must match lib.verify


def tile_cost_bound(puzzle: PuzzleInput, index: int) -> int:
    """Least move cost needed to bring the tile at `index` to its own place."""
    cost_up, cost_down, cost_left, cost_right = puzzle.costs
    row, col = divmod(index, puzzle.cols)
    goal_row, goal_col = divmod(puzzle.board[index] - 1, puzzle.cols)
    d_row, d_col = goal_row - row, goal_col - col
    vertical = d_row * cost_down if d_row > 0 else -d_row * cost_up
    horizontal = d_col * cost_right if d_col > 0 else -d_col * cost_left
    return vertical + horizontal


def manhattan_bound(puzzle: PuzzleInput, tile_reward: int = TILE_REWARD) -> int:
    """Upper bound on F from weighted Manhattan distances alone."""
    return sum(
        max(0, tile_reward - tile_cost_bound(puzzle, index))
        for index, tile in enumerate(puzzle.board)
        if tile != 0
    )


def _line_value(sequence: list[tuple[int, int]], removal_cost: int) -> int:
    """Best total value of one line (row or column) of conflicting tiles.

    `sequence` lists (goal position along the line, weight) in the order the
    tiles stand now. A tile left in order keeps its weight; a tile that has to
    leave the line and come back keeps at most `weight - removal_cost`; a tile
    may also stay unplaced (0). The tiles left in order must have increasing
    goal positions, so this is a weighted longest increasing subsequence.
    """
    base = 0
    best: list[int] = []
    for i, (key, weight) in enumerate(sequence):
        base += max(0, weight - removal_cost)
        gain = min(weight, removal_cost)  # what staying in order is worth
        best.append(gain + max(
            (best[j] for j in range(i) if sequence[j][0] < key), default=0
        ))
    return base + max(best, default=0)


def upper_bound(puzzle: PuzzleInput, tile_reward: int = TILE_REWARD) -> int:
    """Upper bound on F: the Manhattan bound refined with linear conflicts.

    Works in doubled units, so that a tile standing on its own place (which
    belongs to both a row and a column) can split its reward evenly between
    the two lines without losing validity. The result is rounded down, since
    F is an integer.
    """
    rows, cols = puzzle.rows, puzzle.cols
    cost_up, cost_down, cost_left, cost_right = puzzle.costs
    row_lines: list[list[tuple[int, int]]] = [[] for _ in range(rows)]
    col_lines: list[list[tuple[int, int]]] = [[] for _ in range(cols)]
    free = 0  # doubled reward of tiles that are in no conflict line

    for index, tile in enumerate(puzzle.board):
        if tile == 0:
            continue
        reward = tile_reward - tile_cost_bound(puzzle, index)
        if reward <= 0:
            continue  # never worth placing, and it cannot conflict with anything
        row, col = divmod(index, cols)
        goal_row, goal_col = divmod(tile - 1, cols)
        in_row, in_col = row == goal_row, col == goal_col
        if in_row and in_col:      # already on its place: split reward over both lines
            row_lines[row].append((goal_col, reward))
            col_lines[col].append((goal_row, reward))
        elif in_row:
            row_lines[row].append((goal_col, 2 * reward))
        elif in_col:
            col_lines[col].append((goal_row, 2 * reward))
        else:
            free += 2 * reward

    total = free
    total += sum(_line_value(line, 2 * (cost_up + cost_down)) for line in row_lines)
    total += sum(_line_value(line, 2 * (cost_left + cost_right)) for line in col_lines)
    return total // 2


def collect_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files += sorted(p for p in path.iterdir() if p.is_file())
        else:
            files.append(path)
    return files


def main(paths: list[Path]) -> int:
    table = [["Task", "Size", "Costs (U D L R)", "Solvable", "Manhattan bound", "F upper bound"]]
    failed = False
    for path in collect_files(paths):
        try:
            puzzle = _parse_input(path.read_text(encoding="utf-8"))
        except (InputError, OSError, UnicodeDecodeError) as exc:
            table.append([path.name, "-", "-", "-", "-", f"invalid: {exc}"])
            failed = True
            continue
        table.append([
            path.name,
            f"{puzzle.rows}x{puzzle.cols}",
            " ".join(map(str, puzzle.costs)),
            "yes" if check_task(path).solvable else "no",
            str(manhattan_bound(puzzle)),
            str(upper_bound(puzzle)),
        ])
    print_table(table)
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Upper bound on the score F of a task.")
    parser.add_argument("paths", nargs="*", type=Path, default=[DEFAULT_TASK],
                        help="task files or folders of task files (default: the default task)")
    raise SystemExit(main(parser.parse_args().paths))