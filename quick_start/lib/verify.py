"""Checking solution files and task files.

Public: CheckResult, verify, TaskCheck, check_task.
Nothing here prints and nothing raises on a bad file: problems come back in
the result's `error` field.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence, Tuple

from .puzzle import DIRECTIONS, Board, InputError, PuzzleInput, _parse_input

__all__ = ["CheckResult", "verify", "TaskCheck", "check_task"]


@dataclass(frozen=True)
class CheckResult:
    """Result of checking one solution file.

    valid:  the file parses and every move in ORDER is legal
    solved: valid and every tile ends on its own place
    score:  100 * placed tiles - total move cost (0 if the file is not valid)
    error:  why the file is not valid ('' if it is)
    """
    valid: bool
    solved: bool
    score: int
    moves: int
    placed_tiles: int
    total_cost: int
    rows: int
    cols: int
    final_board: Board
    error: str

    @property
    def tile_count(self) -> int:
        return self.rows * self.cols - 1


@dataclass(frozen=True)
class TaskCheck:
    """Result of checking one task file.

    valid_format: the file parses as a task (DATA block, optional COST block)
    solvable:     the tiles can be brought to 1, 2, ..., N*M-1 with the blank last
    error:        why the format is not valid ('' if it is)
    """
    valid_format: bool
    solvable: bool
    error: str


def _read(path: str | Path) -> PuzzleInput:
    return _parse_input(Path(path).read_text(encoding="utf-8"))


def _invalid(error: str) -> CheckResult:
    return CheckResult(False, False, 0, 0, 0, 0, 0, 0, (), error)


def _check_order(puzzle: PuzzleInput) -> CheckResult:
    if puzzle.order is None:
        raise InputError("для проверки должен быть задан блок ORDER")
    board = list(puzzle.board)
    rows, cols = puzzle.rows, puzzle.cols
    costs_by_direction = dict(zip(DIRECTIONS, puzzle.costs))
    total_cost = 0
    blank = board.index(0)

    for move_number, (tile, direction) in enumerate(puzzle.order, 1):
        if not 1 <= tile <= puzzle.tile_count:
            raise InputError(
                f"ход {move_number}: номер фишки {tile} вне диапазона "
                f"1..{puzzle.tile_count}"
            )
        # Проверяем, что источник фишки и пустая клетка расположены рядом,
        # а указанное направление движения фишки ведёт ровно в пустую клетку.
        blank_row, blank_col = divmod(blank, cols)
        if direction == "U":
            source = blank + cols
            legal = blank_row + 1 < rows
        elif direction == "D":
            source = blank - cols
            legal = blank_row > 0
        elif direction == "L":
            source = blank + 1
            legal = blank_col + 1 < cols
        else:  # R
            source = blank - 1
            legal = blank_col > 0
        if not legal or not (0 <= source < len(board)) or board[source] != tile:
            raise InputError(
                f"ход {move_number} ({tile} {direction}) недопустим: "
                "указанная фишка не соседствует с пустой клеткой в этом направлении"
            )
        board[blank], board[source] = board[source], board[blank]
        blank = source
        total_cost += costs_by_direction[direction]

    placed = sum(1 for index, tile in enumerate(board) if tile != 0 and tile == index + 1)
    return CheckResult(
        valid=True,
        solved=placed == puzzle.tile_count,
        score=100 * placed - total_cost,
        moves=len(puzzle.order),
        placed_tiles=placed,
        total_cost=total_cost,
        rows=rows,
        cols=cols,
        final_board=tuple(board),
        error="",
    )


def verify(path: str | Path) -> CheckResult:
    """Check a solution file: the puzzle (DATA, optional COST) plus its ORDER block."""
    try:
        return _check_order(_read(path))
    except InputError as exc:
        return _invalid(str(exc))
    except (OSError, UnicodeDecodeError) as exc:
        return _invalid(f"cannot read {path}: {exc}")


def _inversion_count(board: Sequence[int]) -> int:
    """Число инверсий за O(n log n) через дерево Фенвика."""
    values = [value for value in board if value != 0]
    tree = [0] * (len(values) + 1)

    def prefix_sum(index: int) -> int:
        total = 0
        while index > 0:
            total += tree[index]
            index -= index & -index
        return total

    inversions = 0
    seen = 0
    for value in values:
        # Номера фишек лежат в диапазоне 1..len(values), индексация дерева с 1.
        not_greater = prefix_sum(value)
        inversions += seen - not_greater
        index = value
        while index < len(tree):
            tree[index] += 1
            index += index & -index
        seen += 1
    return inversions


def _is_solvable(puzzle: PuzzleInput) -> bool:
    if puzzle.rows == 1 or puzzle.cols == 1:
        # On a single line tiles cannot pass each other: only the blank moves.
        tiles = [value for value in puzzle.board if value != 0]
        return tiles == sorted(tiles)
    inversions = _inversion_count(puzzle.board)
    if puzzle.cols % 2 == 1:
        return inversions % 2 == 0
    blank_row_from_bottom = puzzle.rows - (puzzle.board.index(0) // puzzle.cols)
    return (inversions + blank_row_from_bottom) % 2 == 1


def check_task(path: str | Path) -> TaskCheck:
    """Check a task file: is the format correct, and can the puzzle be solved?

    A file that also has an ORDER block is accepted; only its board is judged.
    """
    try:
        puzzle = _read(path)
    except InputError as exc:
        return TaskCheck(False, False, str(exc))
    except (OSError, UnicodeDecodeError) as exc:
        return TaskCheck(False, False, f"cannot read {path}: {exc}")
    return TaskCheck(True, _is_solvable(puzzle), "")
