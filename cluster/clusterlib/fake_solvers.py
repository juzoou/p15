"""Stand-in solvers for testing the cluster without the real subprojects (3x3 boards only).

As a plugin (--plugin cluster.fake_solvers) it registers fake solvers as author "t" and a fake
booster as author "b" in lib.solvers. As a script it is the solver / booster itself:

    python fake_solvers.py solve MODE <task> <out>
    python fake_solvers.py boost -t SECONDS <solution> <out>
"""
from __future__ import annotations

import heapq
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
MODES = ["bfs", "sloppy", "slow", "crash", "partial"]   # no "exact": the booster has to find the improvements


def _moves(board: tuple, rows: int, cols: int, costs):
    """Yield (tile, direction, cost, new_board)."""
    b = board.index(0)
    br, bc = divmod(b, cols)
    for src, d, ok, ci in ((b + cols, "U", br + 1 < rows, 0), (b - cols, "D", br > 0, 1),
                           (b + 1, "L", bc + 1 < cols, 2), (b - 1, "R", bc > 0, 3)):
        if ok:
            nb = list(board)
            nb[b], nb[src] = nb[src], nb[b]
            yield board[src], d, costs[ci], tuple(nb)


def search(board: tuple, rows: int, cols: int, costs, weighted: bool):
    """A* with the Manhattan heuristic; `weighted` = minimise move cost, else minimise move count."""
    goal = tuple(list(range(1, rows * cols)) + [0])
    unit = min(costs) if weighted else 1
    step = (lambda c: c) if weighted else (lambda c: 1)

    def h(b):
        return unit * sum(abs(i // cols - (v - 1) // cols) + abs(i % cols - (v - 1) % cols)
                          for i, v in enumerate(b) if v)

    heap, seen = [(h(board), 0, 0, board, [])], {}
    while heap:
        _, g, n, cur, path = heapq.heappop(heap)
        if cur == goal:
            return path
        if cur in seen and seen[cur] <= g:
            continue
        seen[cur] = g
        for tile, d, c, nb in _moves(cur, rows, cols, costs):
            ng = g + step(c)
            if nb not in seen or seen[nb] > ng:
                heapq.heappush(heap, (ng + h(nb), ng, n + 1, nb, path + [(tile, d)]))
    raise SystemExit("unsolvable")


def write_solution(out, puzzle, order) -> int:
    rows, cols = puzzle.rows, puzzle.cols
    cells = " ".join("=" if v == 0 else str(v) for v in puzzle.board)
    Path(out).write_text(
        f"DATA\nSIZE {rows} {cols}\n{cells}\n/\nCOST\n{' '.join(map(str, puzzle.costs))}\n/\n"
        f"ORDER\n{' '.join(f'{t} {d}' for t, d in order)}\n/\n", encoding="utf-8")
    cost = dict(zip("UDLR", puzzle.costs))
    return 100 * (rows * cols - 1) - sum(cost[d] for _, d in order)


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(HERE.parents[2] / "quick_start"))
    from lib.puzzle import _parse_input
    if argv[0] == "solve":
        mode, task, out = argv[1], argv[2], argv[3]
        if mode == "crash":
            print("boom")
            return 1
        puzzle = _parse_input(Path(task).read_text(encoding="utf-8"))
        time.sleep(3 if mode == "slow" else 1.0)         # pretend to work
        # "sloppy" wastes 6 moves on every task; the others do it (12 moves) on hard* tasks only,
        # so that the booster has something to improve there.
        detour_len = 6 if mode == "sloppy" else (12 if "hard" in Path(task).name else 0)
        rnd, board, detour = random.Random(1), puzzle.board, []
        for _ in range(detour_len):
            t, d, _, board = rnd.choice(list(_moves(board, puzzle.rows, puzzle.cols, puzzle.costs)))
            detour.append((t, d))
        order = detour + search(board, puzzle.rows, puzzle.cols, puzzle.costs, weighted=(mode == "sloppy"))
        if mode == "partial":                            # legal moves, but the puzzle is left unsolved
            order = order[: len(order) // 2]
        print(write_solution(out, puzzle, order))
    else:  # boost -t SECONDS in out
        seconds, src, out = float(argv[2]), argv[3], argv[4]
        puzzle = _parse_input(Path(src).read_text(encoding="utf-8"))
        time.sleep(min(seconds, 2.0))
        print(write_solution(out, puzzle, search(puzzle.board, puzzle.rows, puzzle.cols, puzzle.costs, True)))
    return 0


def _register() -> None:
    from lib.run_process import Command
    from lib import solvers
    py = sys.executable
    solvers._AUTHORS["t"] = (lambda: True, lambda: [
        Command.of(f"fake_{m}", py, HERE, "solve", m) for m in MODES])
    solvers._AUTHORS["b"] = (lambda: True, lambda: [Command.of("tboost", py, HERE, "boost")])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
else:
    _register()
